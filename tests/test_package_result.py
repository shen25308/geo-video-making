"""Exercise the deliverable archive through its command-line interface."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


SCRIPT = Path(__file__).parents[1] / "scripts/package_result.py"


class PackageResult(unittest.TestCase):
    def run_package(self, folder, *args):
        return subprocess.run([sys.executable, str(SCRIPT), str(folder), *map(str, args)],
                              capture_output=True, text=True)

    def test_default_archive_keeps_existing_layout_and_sidecars(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch) / "result"
            folder.mkdir()
            (folder / "report.json").write_text(json.dumps({"status": "completed"}))
            (folder / "video.mp4").write_bytes(b"video bytes")
            (folder / "video.srt").write_text("subtitle")
            (folder / "transcript.txt").write_text("text")
            (folder / "contact.jpg").write_bytes(b"excluded")
            result = self.run_package(folder)
            self.assertEqual(result.returncode, 0, result.stderr)
            with ZipFile(folder.with_suffix(".zip")) as archive:
                self.assertEqual(set(archive.namelist()), {
                    "result/report.json", "result/video.mp4",
                    "result/video.srt", "result/transcript.txt",
                })
                self.assertEqual(archive.read("result/video.mp4"), b"video bytes")

    def test_videos_only_is_flat_and_uses_external_success_report(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            folder = root / "delivery"
            folder.mkdir()
            report = root / "report.json"
            report.write_text(json.dumps({"status": "completed"}))
            for index in range(1, 5):
                (folder / f"{index:02}.mp4").write_bytes(f"video {index}".encode())
            (folder / "source.srt").write_text("not delivered")
            (folder / "report.json").write_text(json.dumps({"status": "failed"}))
            nested = folder / "work"
            nested.mkdir()
            (nested / "intermediate.mp4").write_bytes(b"not delivered")
            result = self.run_package(folder, "--videos-only", "--report", report)
            self.assertEqual(result.returncode, 0, result.stderr)
            with ZipFile(folder.with_suffix(".zip")) as archive:
                self.assertEqual(archive.namelist(), [f"{index:02}.mp4" for index in range(1, 5)])
                self.assertIsNone(archive.testzip())

    def test_failed_report_and_empty_video_set_do_not_create_archive(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            folder = root / "delivery"
            folder.mkdir()
            report = root / "report.json"
            report.write_text(json.dumps({"status": "failed"}))
            (folder / "video.mp4").write_bytes(b"video bytes")
            failed = self.run_package(folder, "--videos-only", "--report", report)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse(folder.with_suffix(".zip").exists())
            report.write_text(json.dumps({"status": "completed"}))
            (folder / "video.mp4").unlink()
            empty = self.run_package(folder, "--videos-only", "--report", report)
            self.assertNotEqual(empty.returncode, 0)
            self.assertFalse(folder.with_suffix(".zip").exists())

    def test_existing_zip_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch) / "result"
            folder.mkdir()
            (folder / "report.json").write_text(json.dumps({"status": "completed"}))
            (folder / "video.mp4").write_bytes(b"video bytes")
            archive = folder.with_suffix(".zip")
            archive.write_bytes(b"existing archive")
            result = self.run_package(folder, "--videos-only")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(archive.read_bytes(), b"existing archive")


if __name__ == "__main__":
    unittest.main()
