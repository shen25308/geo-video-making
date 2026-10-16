"""Delivery is all-or-nothing and every rendition uses the edited timeline."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import make_four_videos as pipeline


class FourVideoContract(unittest.TestCase):
    def run_pipeline(self, fail_on=None, start_number=8):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        source = root / "input.mp4"
        source.write_bytes(b"source")
        source.with_suffix(".srt").write_text("reviewed captions")
        master = root / "master.mp4"
        master.write_bytes(b"master")
        cues = [{"start": 0.2, "end": 2.0, "text": "拼接后的字幕"}]
        renders = []
        def render(video, visible, output, style, *args, **kwargs):
            renders.append((video, visible, output.name, kwargs))
            if output.name == fail_on:
                raise RuntimeError("injected render failure")
            output.write_bytes(b"rendered")
        def replace(video, output, config):
            self.assertEqual(video, master)
            output.write_bytes(b"composited master")
            return {}
        patches = [
            patch.object(pipeline.backgrounds, "runtime"),
            patch.object(pipeline.backgrounds, "options"),
            patch.object(pipeline.backgrounds, "replace", side_effect=replace),
            patch.object(pipeline.render_cards, "_font"),
            patch.object(pipeline.render_cards, "_probe", return_value=({}, 720, 1280, 3)),
            patch.object(pipeline.render_cards, "render_video", side_effect=render),
            patch.object(pipeline, "prepare_master", return_value=(master, cues, {})),
            patch.object(pipeline, "infer_caption_position", return_value=({"center_y": .62}, {})),
            patch.object(pipeline, "check_video", return_value={"decode_passed": True}),
        ]
        from contextlib import ExitStack
        output = root / "delivery"
        with ExitStack() as stack:
            for mocked in patches:
                stack.enter_context(mocked)
            if fail_on:
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    pipeline.build_four([source], output, start_number=start_number)
            else:
                pipeline.build_four([source], output, start_number=start_number)
        return root, output, master, cues, renders

    def test_exact_four_outputs_shared_master_and_synchronized_speeds(self):
        root, output, master, cues, renders = self.run_pipeline()
        self.assertEqual({p.name for p in output.iterdir()}, {"8.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.mp4"})
        self.assertEqual([r[2] for r in renders], ["8.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.mp4"])
        self.assertEqual([r[3]["speed"] for r in renders], [1., .88, .93, .96])
        self.assertEqual([r[3]["mirror"] for r in renders], [False, True, True, True])
        self.assertEqual(renders[0][0], master)
        self.assertTrue(all(r[1] == cues for r in renders))
        from captions import read_srt
        for number, variant in enumerate(pipeline.VARIANTS, 1):
            rendered_cues = read_srt(root / ".delivery.work" / f"8.{number}.srt")
            self.assertAlmostEqual(rendered_cues[0]["start"], cues[0]["start"] / variant.speed, delta=.001)
            self.assertAlmostEqual(rendered_cues[0]["end"], cues[0]["end"] / variant.speed, delta=.001)

    def test_failed_fourth_render_never_exposes_partial_delivery(self):
        import json
        root, output, _, _, _ = self.run_pipeline(fail_on="8.4.mp4")
        self.assertFalse(output.exists())
        report = json.loads((root / ".delivery.work/report.json").read_text())
        self.assertEqual(report["status"], "failed")

    def test_existing_output_is_never_overwritten(self):
        _, output, master, _, _ = self.run_pipeline()
        master.with_suffix(".srt").write_text("captions")
        with self.assertRaises(FileExistsError):
            pipeline.build_four([master], output, start_number=8)

    def test_numbering_needs_explicit_input_before_work_starts(self):
        with patch.object(pipeline, "build_four") as build:
            with self.assertRaises(SystemExit):
                pipeline.main(["input.mp4", "--output-dir", "outputs/new"])
            build.assert_not_called()
        for value in (None, True, 0, -1, 8.5, "", "8.5", "../8", "08"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                pipeline.build_four([], Path("unused"), start_number=value)

    def test_three_digit_batch_keeps_same_prefix_for_every_variant(self):
        _, output, _, _, renders = self.run_pipeline(start_number=100)
        self.assertEqual([r[2] for r in renders], ["100.1.mp4", "100.2.mp4", "100.3.mp4", "100.4.mp4"])
        self.assertEqual({p.name for p in output.iterdir()}, {"100.1.mp4", "100.2.mp4", "100.3.mp4", "100.4.mp4"})


if __name__ == "__main__":
    unittest.main()
