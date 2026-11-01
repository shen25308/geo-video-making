"""Behavior checks for source preservation and the four-video production gate."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

MODULE = Path(__file__).parents[1] / "scripts/render_four.py"
spec = importlib.util.spec_from_file_location("render_four", MODULE)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class FourVideoProduction(unittest.TestCase):
    def test_full_requires_both_recorded_and_explicit_approval(self):
        for approval in (False, "true", 1, None):
            with self.subTest(approval=approval), self.assertRaises(ValueError):
                runner.resolve_mode("full", {"schema": 1, "preview_approved": approval}, True)
        with self.assertRaises(ValueError):
            runner.resolve_mode("full", {"schema": 1, "preview_approved": True}, False)
        self.assertEqual(runner.resolve_mode(None, {"schema": 1, "mode": "preview"}, False), "preview")
        self.assertEqual(runner.resolve_mode("full", {"schema": 1, "preview_approved": True}, True), "full")

    def test_approval_is_bound_to_the_current_source_and_backgrounds(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.mp4"
            source.write_bytes(b"source")
            backgrounds = {name: root / f"{name}.png" for name in ("office", "study", "plants")}
            for name, path in backgrounds.items():
                path.write_bytes(name.encode())
            config = {"preview_review": {"note": "User confirmed all three shown previews",
                      "source_sha256": runner.digest(source),
                      "background_sha256": {n: runner.digest(p) for n, p in backgrounds.items()}}}
            with patch.object(runner, "BACKGROUNDS", backgrounds):
                runner.validate_review(config, source)
                backgrounds["study"].write_bytes(b"changed background")
                with self.assertRaises(ValueError):
                    runner.validate_review(config, source)

    def test_bundle_has_one_unchanged_source_and_three_distinct_render_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / "source.mp4", root / "01-original.mp4"
            payload = b"unaltered source video bytes"
            source.write_bytes(payload)
            with patch.object(runner, "probe", return_value={"duration": 53.9}):
                original = runner.copy_original(source, target)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(original["speed"], 1)
            self.assertFalse(original["mirror"])
            self.assertFalse(original["subtitles_burned"])
            self.assertTrue(original["copy_sha256_verified"])
            commands = [runner.command(root, root / v[0], v, "full") for v in runner.VARIANTS]
            self.assertEqual(len(commands) + 1, 4)
            self.assertEqual([c[c.index("--background") + 1] for c in commands], ["office", "study", "plants"])
            self.assertEqual([c[c.index("--style") + 1] for c in commands], ["comic", "bubble", "electric"])
            self.assertEqual([c[c.index("--speed") + 1] for c in commands], ["0.97", "0.93", "0.88"])
            for command in commands:
                self.assertIn("--approve-preview", command)
                self.assertIn("--mirror", command)
                self.assertEqual(command[0], runner.sys.executable)
            preview = runner.command(root, root / "preview", runner.VARIANTS[0], "preview")
            self.assertNotIn("--approve-preview", preview)
            self.assertEqual(preview[preview.index("--seconds") + 1], "8")

    def test_unclear_phrase_times_follow_each_output_and_preview_scope(self):
        source = {"unclear_phrases": [{"source_start": 27.193, "source_end": 28.093,
                                      "rendered_start": 29.2398, "rendered_end": 30.2075}]}
        retimed = runner.retime_review(source, .88, 53.9)
        phrase = retimed["unclear_phrases"][0]
        self.assertAlmostEqual(phrase["rendered_start"], 27.193 / .88)
        self.assertTrue(phrase["included_in_output"])
        preview = runner.retime_review(source, .97, 8)["unclear_phrases"][0]
        self.assertFalse(preview["included_in_output"])
        self.assertIsNone(preview["rendered_start"])
        self.assertEqual(source["unclear_phrases"][0]["rendered_start"], 29.2398)

    def test_preview_bundle_contains_exactly_four_videos_and_keeps_original_intact(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, output = root / "input", root / "output"
            (source / "styles").mkdir(parents=True)
            payload = b"test source bytes kept unchanged"
            (source / "source.mp4").write_bytes(payload)
            (source / "source.srt").write_text("1\n00:00:00,100 --> 00:00:01,000\n示例字幕\n")
            for variant in runner.VARIANTS:
                (source / "styles" / f"{variant[0]}.json").write_text("{}")
            real_run = subprocess.run

            def fake_render(args, **kwargs):
                if Path(args[1]).name != "make_video.py":
                    return real_run(args, **kwargs, capture_output=True, text=True)
                job = Path(args[args.index("--output-dir") + 1])
                job.mkdir()
                (job / "video.mp4").write_bytes(b"rendered " + job.name.encode())
                (job / "video.srt").write_text("1\n00:00:00,103 --> 00:00:01,031\n示例字幕\n")
                (job / "report.json").write_text(json.dumps({
                    "status": "completed", "preview": True, "decode_passed": True,
                }))
                return subprocess.CompletedProcess(args, 0)

            def fake_probe(path):
                variant = next((v for v in runner.VARIANTS if v[0] == path.parent.name), None)
                duration = 8 / variant[4] if variant else 53.9
                return {"width": 544, "height": 960, "duration": duration,
                        "video_codec": "h264", "audio_codec": "aac", "audio_duration": duration}

            with patch.object(runner.subprocess, "run", side_effect=fake_render), patch.object(runner, "probe", side_effect=fake_probe):
                archive = runner.render(source, output, "preview", {"schema": 1, "mode": "preview"})
                with self.assertRaises(FileExistsError):
                    runner.render(source, output, "preview", {"schema": 1, "mode": "preview"})
            self.assertEqual((source / "source.mp4").read_bytes(), payload)
            with ZipFile(archive) as packed:
                names = packed.namelist()
                self.assertEqual(len([n for n in names if n.endswith(".mp4")]), 4)
                self.assertEqual(packed.read("delivery/01-original.mp4"), payload)
                report = json.loads(packed.read("delivery/report.json"))
                self.assertEqual(report["video_count"], 4)
                self.assertTrue(report["preview"])
                self.assertIn("尚不是三套完整成片", report["description"])


if __name__ == "__main__":
    unittest.main()
