"""Exercise reference timing/orientation in an actual short encoded video."""
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
import render_cards
import reference_cards


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ReferenceVideo(unittest.TestCase):
    def test_lower_reference_layer_keeps_face_area_transparent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            screenshot = Image.new("RGB", (1280, 445), (240, 0, 0))
            screenshot.paste((0, 0, 240), (640, 0, 1280, 445))
            screenshot.save(root / "reference.png")
            spec = root / "inserts.json"
            spec.write_text(json.dumps([{"start": 1, "end": 2, "image": "reference.png",
                                         "title": "资料", "layout": "lower_overlay"}]))
            result = reference_cards.prepare(spec, root, 720, 1280, 3)[0]
            layer = Image.open(result["path"]).convert("RGBA")
            self.assertIsNone(layer.getchannel("A").crop((0, 0, 720, 920)).getbbox())
            left, top, right, bottom = result["overlay_box"]
            self.assertGreater(top, 920)
            self.assertLessEqual(bottom, 1256)
            # The screenshot remains readable left-to-right beneath the title.
            self.assertGreater(layer.getpixel((left+40, bottom-30))[0], 200)
            self.assertGreater(layer.getpixel((right-40, bottom-30))[2], 200)

    def test_reference_stays_readable_and_follows_speed_with_captions_above(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = Image.new("RGB", (320, 240), (245, 225, 0))
            original.paste((0, 180, 0), (160, 0, 320, 240))
            original.save(root / "source.png")
            reference = Image.new("RGB", (320, 240), (240, 0, 0))
            reference.paste((0, 0, 240), (160, 0, 320, 240))
            reference.save(root / "reference.png")
            subprocess.run([
                "ffmpeg", "-v", "error", "-loop", "1", "-framerate", "30",
                "-i", str(root / "source.png"), "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(root / "source.mp4"),
            ], check=True)
            output = root / "output.mp4"
            render_cards.render_video(
                root / "source.mp4", [{"start": .5, "end": 1.0, "text": "字幕"}], output,
                {"center_y": .8}, "ffmpeg", "ffprobe", mirror=True, speed=.5,
                references=[{"path": root / "reference.png", "start": .5, "end": 1.0}],
            )
            def frame(second):
                raw = subprocess.check_output([
                    "ffmpeg", "-v", "error", "-ss", str(second), "-i", str(output),
                    "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-",
                ])
                return Image.open(io.BytesIO(raw)).convert("RGB")
            for second in (.3, 2.5):
                picture = frame(second)
                left, right = picture.getpixel((20, 20)), picture.getpixel((300, 20))
                self.assertGreater(left[1], left[0] + 100)  # Mirrored original.
                self.assertGreater(right[0], 180)
                self.assertGreater(right[1], 180)
            inserted = frame(1.5)  # Original .5–1.0 interval becomes 1.0–2.0.
            left, right = inserted.getpixel((20, 20)), inserted.getpixel((300, 20))
            self.assertGreater(left[0], 180)
            self.assertLess(left[2], 50)
            self.assertGreater(right[2], 180)
            self.assertLess(right[0], 50)
            # The white caption card must remain visible above the screenshot.
            white = sum(all(c > 220 for c in pixel) for pixel in inserted.crop((80, 160, 240, 220)).getdata())
            self.assertGreater(white, 100)
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output)]))
            self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))
            self.assertAlmostEqual(float(info["format"]["duration"]), 4.0, delta=.15)


if __name__ == "__main__":
    unittest.main()
