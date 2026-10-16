import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "studio"))
from assembly import remap_cues


class EditTimelineTests(unittest.TestCase):
    def test_trim_and_shift_preserve_only_audible_intersections(self):
        cues = [dict(start=0, end=.2, text="before"), dict(start=.2, end=1.0, text="edge"),
                dict(start=1.2, end=1.8, text="inside"), dict(start=2.0, end=2.5, text="after")]
        actual = remap_cues(cues, .5, 1.5, 8)
        self.assertEqual([x["text"] for x in actual], ["edge", "inside"])
        self.assertEqual(actual[0], dict(start=8, end=8.5, text="edge"))
        self.assertAlmostEqual(actual[1]["start"], 8.7)
        self.assertEqual(actual[1]["end"], 9)
        self.assertEqual(cues[1]["start"], .2)

    def test_split_silence_does_not_duplicate_boundary_cues(self):
        cues = [dict(start=0, end=1, text="left"), dict(start=1.5, end=2, text="right")]
        actual = remap_cues(cues, 0, 1, 0) + remap_cues(cues, 1.5, 2, 1)
        self.assertEqual(actual, [dict(start=0, end=1, text="left"), dict(start=1, end=1.5, text="right")])
