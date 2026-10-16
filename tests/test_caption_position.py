"""Behavioral tests for face-derived positions and real subtitle bounds."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "studio"))
import caption_position
import render_cards


class CaptionPositionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.video = Path(self.temp.name) / "source.mp4"
        self.video.touch()
        self.cues = [{"start": 0, "end": 1, "text": "第一行字幕"},
                     {"start": 1, "end": 2, "text": "第一行字幕\n第二行字幕"}]
        self.faces = [{"time": index, "x": 160, "y": 300 + index * 5,
                       "width": 390, "height": 390} for index in range(4)]

    def test_both_ends_of_stitched_cues_are_sampled(self):
        cues = [{"start": index * 3, "end": index * 3 + 2, "text": "口播"} for index in range(100)]
        times = caption_position._sample_times(cues, 300)
        self.assertLessEqual(len(times), 32)
        self.assertIn(1, times)
        self.assertIn(298, times)
        self.assertEqual(times, sorted(set(times)))

    def test_all_caption_bounds_clear_lowest_detected_face(self):
        style = {"font_size": 42, "radius": 0, "text_color": "#000000", "background_color": "#FFFFFF"}
        with patch.object(caption_position, "_sample_faces", return_value=(self.faces, 4)):
            updates, report = caption_position.infer_caption_position(self.video, 720, 1280, self.cues, style)
        options = {**render_cards.DEFAULTS, **style, **updates}
        font, index = render_cards._font(options)
        for cue in self.cues:
            bounds = render_cards._card(cue["text"], 720, 1280, options, font, index).getchannel("A").getbbox()
            self.assertGreaterEqual(bounds[1], report["caption_top_min_px"])
            self.assertLess(bounds[3], 1280)
        self.assertGreater(report["caption_top_min_px"], 705)
        self.assertEqual(report["method"], "sampled_face_lower_edge")

    def test_large_two_line_card_moves_center_down_not_over_face(self):
        with patch.object(caption_position, "_sample_faces", return_value=(self.faces, 4)):
            single, _ = caption_position.infer_caption_position(self.video, 720, 1280, self.cues[:1], {})
            double, _ = caption_position.infer_caption_position(self.video, 720, 1280, self.cues, {})
        self.assertGreater(double["center_y"], single["center_y"])

    def test_unreliable_detection_fails_without_default_position(self):
        with patch.object(caption_position, "_sample_faces", return_value=(self.faces[:1], 8)):
            with self.assertRaisesRegex(ValueError, "1/8"):
                caption_position.infer_caption_position(self.video, 720, 1280, self.cues, {})

    def test_no_room_below_face_fails_instead_of_clamping_over_lips(self):
        faces = [{**sample, "y": 850} for sample in self.faces]
        with patch.object(caption_position, "_sample_faces", return_value=(faces, 4)):
            with self.assertRaisesRegex(ValueError, "没有足够空间"):
                caption_position.infer_caption_position(self.video, 720, 1280, self.cues, {})

    def test_explicit_recovery_is_labelled_and_never_runs_detector(self):
        with patch.object(caption_position, "_sample_faces", side_effect=AssertionError("must not detect")):
            updates, report = caption_position.infer_caption_position(
                self.video, 720, 1280, self.cues, {"caption_y_override": 0.62})
        self.assertEqual(updates, {"center_y": 0.62})
        self.assertEqual(report["method"], "explicit_center_override")

    def test_override_cannot_crop_caption(self):
        for value in (0.99, 0.01, True, float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                caption_position.infer_caption_position(self.video, 720, 1280, self.cues,
                                                        {"caption_y_override": value})


if __name__ == "__main__":
    unittest.main(verbosity=2)
