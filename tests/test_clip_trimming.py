"""Check that reviewed frame ranges trim picture and sound together."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ClipTrimming(unittest.TestCase):
    def test_kept_second_half_has_its_own_picture_and_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                "color=c=red:s=720x1280:r=30:d=1,drawbox=color=blue:t=fill:enable='gte(t,0.5)'",
                "-f", "lavfi", "-i",
                "aevalsrc='if(lt(t,0.5),0.2*sin(2*PI*400*t),0.2*sin(2*PI*880*t))':s=48000:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", str(source),
            ], check=True)
            manifest = root / "clips.json"
            manifest.write_text(json.dumps([{"file": source.name,
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "keep_frames": [[15, 30]]}]))
            output = root / "edited.mp4"
            script = Path(__file__).resolve().parents[1] / "scripts/concat_clips.py"
            subprocess.run([sys.executable, str(script), str(manifest), "--output", str(output)],
                           check=True, capture_output=True)
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output)]))
            video = next(s for s in info["streams"] if s["codec_type"] == "video")
            self.assertEqual(video["nb_frames"], "15")
            self.assertEqual(video["avg_frame_rate"], "30/1")
            self.assertAlmostEqual(float(info["format"]["duration"]), .5, delta=.025)
            png = subprocess.check_output([
                "ffmpeg", "-v", "error", "-ss", "0.2", "-i", str(output),
                "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-",
            ])
            red, _, blue = Image.open(io.BytesIO(png)).convert("RGB").getpixel((300, 300))
            self.assertGreater(blue, 200)
            self.assertLess(red, 30)
            audio = np.frombuffer(subprocess.check_output([
                "ffmpeg", "-v", "error", "-ss", "0.1", "-i", str(output), "-t", "0.3",
                "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-",
            ]), dtype=np.float32)
            spectrum = np.abs(np.fft.rfft(audio * np.hanning(len(audio))))
            frequency = np.fft.rfftfreq(len(audio), 1/48000)[spectrum.argmax()]
            self.assertAlmostEqual(frequency, 880, delta=10)


if __name__ == "__main__":
    unittest.main()
