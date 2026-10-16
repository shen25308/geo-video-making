"""A disconnected console or interrupted renderer must leave useful job state."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "studio"))
import make_video
from job_state import JobInterrupted, JobState


class ClosedConsole(io.StringIO):
    def write(self, text):
        raise BrokenPipeError("UI connection closed")

    def flush(self):
        raise BrokenPipeError("UI connection closed")


class JobStateBehavior(unittest.TestCase):
    def test_closed_stdout_pipe_still_exits_successfully(self):
        script = '''
import pathlib, sys, time
sys.path.insert(0, str(pathlib.Path.cwd() / "studio"))
from job_state import JobState
job = pathlib.Path(sys.argv[1])
with JobState(job, {}) as state:
    (job / "ready").touch()
    deadline = time.monotonic() + 5
    while not (job / "release").exists():
        if time.monotonic() > deadline:
            raise RuntimeError("parent did not release the test")
        time.sleep(0.01)
    state.stage("validate", "检查完整成片")
    print("video saved after disconnect", flush=True)
'''
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            # Deliberately keep normal buffered stdout: unbuffered Python
            # would miss the failing flush that used to change exit 0 to 120.
            process = subprocess.Popen([sys.executable, "-c", script, tmp], cwd=ROOT,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 5
                while not (job / "ready").exists():
                    if process.poll() is not None or time.monotonic() > deadline:
                        self.fail("child did not become ready")
                    time.sleep(0.01)
                process.stdout.close()
                process.stdout = None
                (job / "release").touch()
                _, error = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, error)
                self.assertNotIn("BrokenPipeError", error)
                self.assertEqual(json.loads((job / "report.json").read_text())["status"], "completed")
                self.assertIn("video saved after disconnect", (job / "run.log").read_text())
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=2)

    def test_closed_console_does_not_abort_job_or_lose_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            with redirect_stdout(ClosedConsole()), redirect_stderr(ClosedConsole()):
                with JobState(job, {}) as state:
                    state.stage("validate", "检查完整成片")
                    print("video saved", flush=True)
            self.assertEqual(json.loads((job / "report.json").read_text())["status"], "completed")
            self.assertIn("video saved", (job / "run.log").read_text())

    def test_interruption_records_last_stage_and_keeps_report_readable(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            job = Path(tmp)
            with self.assertRaises(JobInterrupted):
                with JobState(job, {}, heartbeat_seconds=0.01) as state:
                    state.stage("render", "合成字幕")
                    for _ in range(20):
                        report = json.loads((job / "report.json").read_text())
                        self.assertEqual(report["status"], "running")
                        self.assertEqual(report["stage"], "render")
                        time.sleep(0.002)
                    raise JobInterrupted(signal.SIGTERM)
            report = json.loads((job / "report.json").read_text())
            self.assertEqual(report["status"], "interrupted")
            self.assertEqual(report["stage"], "render")
            self.assertIn("JobInterrupted", (job / "run.log").read_text())

    def test_background_failure_retains_original_error_and_current_phase(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            job = Path(tmp) / "failed-render"

            def fail_background(*args, **kwargs):
                live = json.loads((job / "report.json").read_text())
                self.assertEqual((live["status"], live["stage"]), ("running", "background"))
                raise RuntimeError("mask encoder failed: test injected fault")

            with patch.object(make_video.render_cards, "_probe", return_value=({}, 720, 1280, 63.4)), \
                 patch.object(make_video.backgrounds, "runtime"), \
                 patch.object(make_video.backgrounds, "replace", side_effect=fail_background):
                with self.assertRaisesRegex(RuntimeError, "mask encoder failed"):
                    make_video.main([str(ROOT / "examples/video-05/source.mp4"),
                                     "--srt", str(ROOT / "examples/video-05/source.srt"),
                                     "--background", "office", "--output-dir", str(job)])
            report = json.loads((job / "report.json").read_text())
            self.assertEqual((report["status"], report["stage"]), ("failed", "background"))
            self.assertIn("mask encoder failed", report["error"])
            self.assertIn("test injected fault", (job / "run.log").read_text())
            self.assertFalse((job / "video.mp4").exists())


if __name__ == "__main__":
    unittest.main()
