"""Speech protection and A/V timeline regression checks for the fixed pipeline."""

from array import array
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from studio import stitching
from studio.captions import write_srt


class SafeCuts(unittest.TestCase):
    def test_silence_cannot_remove_subtitled_speech(self):
        cues = [{"start": 1.0, "end": 2.0, "text": "Quiet speech"},
                {"start": 5.0, "end": 6.0, "text": "Last phrase"}]
        kept, removed = stitching._keep_intervals(7.0, cues, [(0.0, 7.0)])
        self.assertEqual(removed, [(0.0, 0.85), (2.15, 4.85), (6.15, 7.0)])
        self.assertEqual(kept, [(0.85, 2.15), (4.85, 6.15)])
        for cue, span in zip(cues, kept):
            self.assertLessEqual(span[0], cue["start"] - 0.149)
            self.assertGreaterEqual(span[1], cue["end"] + 0.149)

    def test_unconfirmed_gaps_and_short_breaths_are_kept(self):
        cues = [{"start": 0.0, "end": 0.5, "text": "First"},
                {"start": 3.0, "end": 4.0, "text": "Second"}]
        self.assertEqual(stitching._keep_intervals(4.0, cues, []), ([(0.0, 4.0)], []))
        self.assertEqual(stitching._keep_intervals(4.0, cues, [(1.0, 1.7)]), ([(0.0, 4.0)], []))

    def test_only_silent_intersection_is_removed(self):
        cues = [{"start": 0.0, "end": 0.8, "text": "First"},
                {"start": 3.5, "end": 4.0, "text": "Second"}]
        kept, removed = stitching._keep_intervals(4.0, cues, [(1.0, 3.0)])
        self.assertEqual(removed, [(1.15, 2.85)])
        self.assertEqual(kept, [(0.0, 1.15), (2.85, 4.0)])

    def test_unclosed_silence_is_bounded_by_duration(self):
        log = "silence_start: -0.00002\nsilence_end: 0.9 | silence_duration: 0.9\nsilence_start: 4.2"
        self.assertEqual(stitching._parse_silence(log, 5.0), [(0.0, 0.9), (4.2, 5.0)])

    def test_mapping_uses_encoded_offset_and_preserves_wording(self):
        cues = [{"start": 2.2, "end": 2.8, "text": "保留\n繁體与 punctuation!"}]
        actual_encoded_offset = 1.366667
        result = stitching._segment_cues(cues, 2.0, 3.0, actual_encoded_offset)
        self.assertAlmostEqual(result[0]["start"], actual_encoded_offset + 0.2)
        self.assertAlmostEqual(result[0]["end"], actual_encoded_offset + 0.8)
        self.assertEqual(result[0]["text"], cues[0]["text"])
        with self.assertRaisesRegex(RuntimeError, "跨越裁切"):
            stitching._segment_cues(cues, 2.5, 3.0, 0.0)

    def test_fades_cannot_touch_speech_or_unconfirmed_audio(self):
        cues = [{"start": 1.0, "end": 2.0, "text": "First"}]
        self.assertEqual(stitching._silent_fade(1.0, 1, [(0.0, 3.0)], cues), 0.0)
        self.assertEqual(stitching._silent_fade(2.1, 1, [], cues), 0.0)
        self.assertEqual(stitching._silent_fade(2.1, 1, [(2.0, 3.0)], cues), stitching.FADE)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class EncodedTimeline(unittest.TestCase):
    def run_media(self, *args):
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode:
            self.fail(result.stderr.decode(errors="replace"))
        return result.stdout

    def make_source(self, folder, name, color, size, fps, rate, duration, phrases, frequency):
        source = folder / f"{name}.mov"
        # Uncompressed input audio makes the known silence boundaries exact.
        speaking = "+".join(f"between(t,{start},{end})" for start, end in phrases)
        audio = f"aevalsrc='0.25*sin(2*PI*{frequency}*t)*({speaking})':s={rate}:d={duration}"
        self.run_media(
            "ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
            f"color=c={color}:s={size}:r={fps}:d={duration}", "-f", "lavfi", "-i", audio,
            "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(source),
        )
        subtitles = folder / f"{name}.srt"
        cues = [{"start": start, "end": end, "text": f"{name} phrase {index}"}
                for index, (start, end) in enumerate(phrases)]
        write_srt(cues, subtitles)
        return source, subtitles, cues

    def audio_energy(self, source, start, length=0.1):
        samples = array("f", self.run_media(
            "ffmpeg", "-v", "error", "-ss", str(start), "-i", str(source),
            "-t", str(length), "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-",
        ))
        self.assertTrue(samples)
        return sum(sample * sample for sample in samples) / len(samples)

    def test_delayed_audio_keeps_common_origin_before_and_after_a_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "delayed-audio.mp4"
            self.run_media(
                "ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                "color=c=red:s=160x120:r=30:d=5.5", "-itsoffset", "0.8", "-f", "lavfi", "-i",
                "aevalsrc='0.25*sin(2*PI*440*t)*(between(t,0,1)+between(t,3.1,4.1))':s=48000:d=4.7",
                "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
            )
            source_info = stitching._probe(source)
            audio_stream = next(s for s in source_info["streams"] if s["codec_type"] == "audio")
            self.assertGreater(float(audio_stream["start_time"]), 0.7)
            subtitles = folder / "delayed-audio.srt"
            original = [{"start": 0.8, "end": 1.8, "text": "First delayed phrase"},
                        {"start": 3.9, "end": 4.9, "text": "Phrase after the silence"}]
            write_srt(original, subtitles)
            work = folder / ".work"
            work.mkdir()
            master, cues, report = stitching.prepare_master([source], [subtitles], work)
            self.assertEqual(len(report["segments"]), 2)
            self.assertGreater(report["removed_seconds"], 1.7)
            self.assertAlmostEqual(cues[0]["start"], 0.8)
            self.assertLess(self.audio_energy(master, 0.2), 0.00001)
            for cue in cues:
                with self.subTest(cue=cue):
                    # Silence still precedes the cue, and the complete phrase
                    # is audible at both ends, including after input seeking.
                    self.assertLess(self.audio_energy(master, cue["start"] - 0.12, 0.06), 0.00001)
                    self.assertGreater(self.audio_energy(master, cue["start"] + 0.03), 0.01)
                    self.assertGreater(self.audio_energy(master, cue["end"] - 0.13), 0.01)
                    self.assertLess(self.audio_energy(master, cue["end"] + 0.04, 0.06), 0.00001)
            for before, after in zip(original, cues):
                self.assertAlmostEqual(after["end"] - after["start"], before["end"] - before["start"])

    def test_order_silence_removal_normalization_and_spoken_audio_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first = self.make_source(folder, "red", "red", "160x120", 25, 44100, 5,
                                     [(0.4, 1.2), (3.3, 4.4)], 440)
            second = self.make_source(folder, "blue", "blue", "120x160", 24, 32000, 3,
                                      [(0.2, 0.9), (2.0, 2.8)], 880)
            work = folder / ".work"
            work.mkdir()
            master, cues, report = stitching.prepare_master(
                [first[0], second[0]], [first[1], second[1]], work,
            )
            self.assertEqual([cue["text"] for cue in cues], [cue["text"] for cue in first[2] + second[2]])
            self.assertGreater(report["removed_seconds"], 2.5)
            self.assertLess(report["removed_seconds"], 2.7)
            self.assertTrue(report["technical_decode_check"])
            self.assertEqual(len(report["segments"]), 4)
            self.assertLess(report["master_duration"], 5.6)
            info = json.loads(self.run_media("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(master)))
            video = next(s for s in info["streams"] if s["codec_type"] == "video")
            audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
            self.assertEqual((video["width"], video["height"], video["r_frame_rate"]), (160, 120, "30/1"))
            self.assertEqual((audio["sample_rate"], audio["channels"]), ("48000", 2))
            for index, cue in enumerate(cues):
                with self.subTest(cue=cue):
                    midpoint = (cue["start"] + cue["end"]) / 2
                    frame = self.run_media(
                        "ffmpeg", "-v", "error", "-ss", str(midpoint), "-i", str(master),
                        "-frames:v", "1", "-vf", "crop=2:2:79:59", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                    )
                    red, green, blue = frame[:3]
                    self.assertGreater(red if index < 2 else blue, 200)
                    self.assertLess(blue if index < 2 else red, 50)
                    samples = array("f", self.run_media(
                        "ffmpeg", "-v", "error", "-ss", str(midpoint - 0.1), "-i", str(master),
                        "-t", "0.2", "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-",
                    ))
                    self.assertGreater(sum(sample * sample for sample in samples) / len(samples), 0.01)
                    crossings = sum(a <= 0 < b for a, b in zip(samples, samples[1:]))
                    expected = 440 if index < 2 else 880
                    self.assertAlmostEqual(crossings / (len(samples) / 48000), expected, delta=15)
            # No captions are silently shortened by frame rounding.
            for before, after in zip(first[2] + second[2], cues):
                self.assertAlmostEqual(before["end"] - before["start"], after["end"] - after["start"])
            # A repeated call cannot overwrite the prior intermediate master.
            with self.assertRaises(FileExistsError):
                stitching.prepare_master([first[0]], [first[1]], work)


if __name__ == "__main__":
    unittest.main(verbosity=2)
