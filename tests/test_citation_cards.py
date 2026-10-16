import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "studio"))
from citation_cards import overlay
from render_cards import _probe


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class CitationTimingTests(unittest.TestCase):
    def test_card_follows_rendered_speed_and_has_exclusive_end(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=blue:s=720x1280:r=30:d=2",
                            "-threads", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True, timeout=30)
            manifest = root / "citations.json"
            manifest.write_text(json.dumps([dict(start=.2, end=.6, publisher="Source", title="Verified fact",
                lines=["First condition", "Second condition"], url="https://example.com/source", display_url="example.com/source")]))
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
