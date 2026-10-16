"""Exercise subtitle encoding, persistent failure logs and bounded metadata probes."""
import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
import render_cards


class ProbeTimeout(unittest.TestCase):
    def test_probe_timeout_reports_stage(self):
        with patch.object(render_cards.subprocess, "run", side_effect=subprocess.TimeoutExpired("ffprobe", 30)):
            with self.assertRaisesRegex(RuntimeError, "读取视频信息超时"):
                render_cards._probe(Path("source.mp4"), "ffprobe")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class SubtitleRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            render_cards._font({})
        except ValueError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        cls.scratch = tempfile.TemporaryDirectory(prefix="subtitle-runtime-")
        cls.addClassCleanup(cls.scratch.cleanup)
        cls.source = Path(cls.scratch.name) / "source.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-n", "-filter_threads", "1",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=30:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(cls.source),
        ], check=True, capture_output=True, timeout=30)

    def test_encoding_reports_progress_and_preserves_duration_and_audio(self):
        with tempfile.TemporaryDirectory(dir=self.scratch.name) as directory:
            output = Path(directory) / "video.mp4"
            progress = io.StringIO()
            with contextlib.redirect_stdout(progress):
                render_cards.render_video(
                    self.source, [{"start": 0.1, "end": 0.8, "text": "字幕测试"}],
                    output, {}, "ffmpeg", "ffprobe", mirror=True, speed=0.5,
                )
            info, width, height, duration = render_cards._probe(output, "ffprobe")
            self.assertEqual((width, height), (320, 240))
            self.assertAlmostEqual(duration, 2, delta=0.25)
            self.assertTrue(any(stream["codec_type"] == "audio" for stream in info["streams"]))
            self.assertIn("生成字幕卡片：1/1", progress.getvalue())
            self.assertIn("字幕合成：", progress.getvalue())
            log = (output.parent / ".work" / "subtitles.log").read_text()
            self.assertIn("progress=end", log)
            self.assertFalse(list(output.parent.glob(".subtitle-cards-*")))

    def test_encoder_failure_keeps_log_without_publishing_partial_video(self):
        with tempfile.TemporaryDirectory(dir=self.scratch.name) as directory:
            output = Path(directory) / "video.mp4"
            # A real FFmpeg invocation fails after card creation and emits an
            # error; its temporary movie must never become the final output.
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(RuntimeError):
                    render_cards.render_video(
                        self.source, [{"start": 0.1, "end": 0.8, "text": "测试"}],
                        output, {"preset": "invalid-preset-for-test"}, "ffmpeg", "ffprobe",
                    )
            self.assertFalse(output.exists())
            log = (output.parent / ".work" / "subtitles.log").read_text()
            self.assertIn("invalid-preset-for-test", log)
            self.assertFalse(list(output.parent.glob(".subtitle-cards-*")))


if __name__ == "__main__":
    unittest.main()
