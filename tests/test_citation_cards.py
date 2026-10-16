import json
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parents[1] / "studio"))
from citation_cards import overlay
from render_cards import _probe


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class CitationTimingTests(unittest.TestCase):
    def test_screenshot_follows_rendered_speed_and_has_exclusive_end(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=blue:s=720x1280:r=30:d=2",
                            "-threads", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True, timeout=30)
            manifest = root / "citations.json"
            picture = root / "fixture.png"
            Image.new("RGB", (400, 200), "white").save(picture)
            manifest.write_text(json.dumps([dict(start=.2, end=.6, image="fixture.png", y=.72, width=.9,
                sha256=hashlib.sha256(picture.read_bytes()).hexdigest(), url="https://example.com/source")]))
            output = root / "output.mp4"
            overlay(source, manifest, output, 2, speed=.5)
            self.assertAlmostEqual(_probe(output, "ffprobe")[3], 2, delta=.05)
            colors = []
            for second in (.2, .7, 1.2, 1.5):
                data = subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(second), "-i", str(output),
                    "-frames:v", "1", "-vf", "crop=2:2:660:1170", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], timeout=20)
                colors.append(tuple(data[:3]))
            self.assertLess(colors[0][0], 30)
            self.assertGreater(colors[1][0], 180)
            self.assertLess(colors[2][0], 30)
            self.assertLess(colors[3][0], 30)

    def test_wrong_screenshot_digest_fails_before_rendering(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            picture = root / "fixture.png"
            Image.new("RGB", (400, 200), "white").save(picture)
            manifest = root / "citations.json"
            manifest.write_text(json.dumps([dict(start=0, end=1, image="fixture.png",
                sha256="0" * 64, url="https://example.com/source")]))
            with patch("citation_cards._probe", return_value=({}, 720, 1280, 2)), patch("citation_cards.run_logged") as render:
                with self.assertRaisesRegex(ValueError, "校验失败"):
                    overlay(root / "source.mp4", manifest, root / "output.mp4", 2)
                render.assert_not_called()
