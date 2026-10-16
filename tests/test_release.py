"""Ensure failed or contaminated renders cannot become published deliverables."""
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from scripts import download_results, publish_release
from scripts.video_names import LEGACY_FILES, expected_files


class ReleaseBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.outputs = self.root / "outputs"
        self.outputs.mkdir()
        self.start_number = 8
        self.names = expected_files(self.start_number)
        for name in self.names:
            (self.outputs / name).write_bytes(b"test video content " + name.encode())
        self.commands = []
        self.archive_size = None
        self.remote_extra = False
        self.remote_bad_size = False
        self.remote_bad_name = False
        self.remote_state = "uploaded"
        self.refs = []
        self.no_audio = False
        self.invalid_duration = False
        self.fail_decode = False
        self.fail_upload = False
        self.addCleanup(patch.stopall)
        patch.object(publish_release, "command_json", side_effect=self.read_command).start()
        patch.object(publish_release.subprocess, "run", side_effect=self.run_command).start()

    def read_command(self, command):
        self.commands.append(command)
        if command[0] == "ffprobe":
            streams = [{"codec_type": "video"}]
            if not self.no_audio:
                streams.append({"codec_type": "audio"})
            return {"streams": streams, "format": {"duration": "nan" if self.invalid_duration else "10"}}
        if command[:2] == ["gh", "api"]:
            return self.refs
        if command[:3] == ["gh", "release", "view"]:
            assets = [{"name": "9.zip" if self.remote_bad_name else "8.zip", "size": self.archive_size + int(self.remote_bad_size),
                       "state": self.remote_state}]
            if self.remote_extra:
                assets.append({"name": "report.json", "size": 10, "state": "uploaded"})
            return {"isDraft": True, "assets": assets, "url": "draft-url"}
        self.fail(f"Unexpected command: {command}")

    def run_command(self, command, **kwargs):
        self.commands.append(command)
        self.assertTrue(kwargs.get("check"))
        if command[0] == "ffmpeg" and self.fail_decode:
            raise subprocess.CalledProcessError(1, command)
        if command[:3] == ["gh", "release", "upload"]:
            if self.fail_upload:
                raise subprocess.CalledProcessError(1, command)
            archive = Path(command[4])
            self.assertEqual(archive.name, "8.zip")
            publish_release.validate_archive(archive, self.start_number)
            self.archive_size = archive.stat().st_size
            with zipfile.ZipFile(archive) as packed:
                self.assertEqual(packed.namelist(), ["8.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.mp4"])
                for name in packed.namelist():
                    self.assertEqual(packed.read(name), (self.outputs / name).read_bytes())
        return subprocess.CompletedProcess(command, 0)

    def publish(self, start_number=8):
        return publish_release.publish(self.outputs, "owner/repo", 123, 2, "a" * 40, start_number)

    def writes(self):
        return [command for command in self.commands
                if command[:2] == ["gh", "release"] and command[2] != "view"]

    def test_valid_render_uploads_one_flat_zip_and_publishes_after_verification(self):
        url = self.publish()
        self.assertEqual(url, "https://github.com/owner/repo/releases/tag/geo-video-123-2")
        writes = self.writes()
        self.assertEqual([command[2] for command in writes], ["create", "upload", "edit"])
        self.assertIn("--draft", writes[0])
        self.assertIn("--draft=false", writes[-1])
        self.assertNotIn("--clobber", writes[1])
        self.assertEqual(len([c for c in self.commands if c[0] == "ffmpeg"]), 4)
        self.assertLess(max(i for i, c in enumerate(self.commands) if c[0] == "ffmpeg"),
                        next(i for i, c in enumerate(self.commands) if c[0] == "gh"))
        self.assertEqual({p.name for p in self.outputs.iterdir()}, set(self.names))

    def test_extra_report_refuses_all_remote_operations(self):
        (self.outputs / "report.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.commands, [])

    def test_missing_video_refuses_all_remote_operations(self):
        (self.outputs / self.names[-1]).unlink()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.commands, [])

    def test_wrong_start_number_refuses_all_remote_operations(self):
        with self.assertRaises(ValueError):
            self.publish(start_number=9)
        self.assertEqual(self.commands, [])

    def test_numbering_gap_refuses_all_remote_operations(self):
        (self.outputs / "8.3.mp4").rename(self.outputs / "8.5.mp4")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.commands, [])

    def test_legacy_names_cannot_be_published_as_a_new_batch(self):
        for numbered, legacy in zip(self.names, LEGACY_FILES):
            (self.outputs / numbered).rename(self.outputs / legacy)
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.commands, [])

    def test_invalid_start_number_refuses_all_remote_operations(self):
        for start in (None, 0, -1, "08", "8.0", True):
            with self.subTest(start=start), self.assertRaises(ValueError):
                self.publish(start_number=start)
        self.assertEqual(self.commands, [])

    def test_publisher_cli_requires_user_supplied_start_number(self):
        args = ["publish_release.py", str(self.outputs), "--repo", "owner/repo",
                "--run-id", "123", "--run-attempt", "2", "--target", "a" * 40]
        stderr = io.StringIO()
        with patch("sys.argv", args), patch("sys.stderr", stderr), self.assertRaises(SystemExit) as error:
            publish_release.main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn("--start-number", stderr.getvalue())
        self.assertEqual(self.commands, [])

    def test_no_audio_refuses_release(self):
        self.no_audio = True
        with self.assertRaisesRegex(ValueError, "音轨"):
            self.publish()
        self.assertEqual(self.writes(), [])
        self.assertFalse(any(c[0] == "gh" for c in self.commands))

    def test_invalid_duration_refuses_release(self):
        self.invalid_duration = True
        with self.assertRaisesRegex(ValueError, "时长"):
            self.publish()
        self.assertEqual(self.writes(), [])

    def test_decode_failure_refuses_release(self):
        self.fail_decode = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.publish()
        self.assertFalse(any(c[0] == "gh" for c in self.commands))

    def test_existing_tag_is_never_overwritten(self):
        self.refs = [{"ref": "refs/tags/geo-video-123-2"}]
        with self.assertRaisesRegex(ValueError, "标签已存在"):
            self.publish()
        self.assertEqual(self.writes(), [])

    def test_upload_failure_leaves_new_release_draft(self):
        self.fail_upload = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.publish()
        self.assertEqual([c[2] for c in self.writes()], ["create", "upload"])

    def test_wrong_remote_assets_never_publish_or_delete(self):
        for kind in ("remote_extra", "remote_bad_size", "remote_bad_name", "remote_state"):
            with self.subTest(kind=kind):
                self.commands.clear()
                old = getattr(self, kind)
                setattr(self, kind, "new" if kind == "remote_state" else True)
                with self.assertRaises(ValueError):
                    self.publish()
                self.assertEqual([c[2] for c in self.writes()], ["create", "upload"])
                setattr(self, kind, old)

    def test_symlink_is_not_a_deliverable(self):
        video = self.outputs / self.names[0]
        video.unlink()
        video.symlink_to(self.outputs / self.names[1])
        with self.assertRaisesRegex(ValueError, "普通文件"):
            self.publish()
        self.assertEqual(self.commands, [])


class ArchiveAndDownloadBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.files = []
        self.start_number = 8
        for name in expected_files(self.start_number):
            path = self.root / name
            path.write_bytes(name.encode())
            self.files.append(path)

    def test_archive_metadata_and_content_are_repeatable(self):
        (self.root / "first").mkdir()
        (self.root / "second").mkdir()
        first, second = self.root / "first/8.zip", self.root / "second/8.zip"
        publish_release.create_archive(self.files, first, self.start_number)
        publish_release.create_archive(reversed(self.files), second, self.start_number)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with zipfile.ZipFile(first) as packed:
            self.assertEqual(packed.namelist(), ["8.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.mp4"])

    def test_archive_creation_refuses_wrong_start_or_duplicates_before_writing(self):
        archive = self.root / "8.zip"
        for files, start in ((self.files, None), (self.files, 9), (self.files + [self.files[0]], 8),
                             (self.files[:-1] + [self.files[0]], 8)):
            with self.subTest(start=start, files=files), self.assertRaises(ValueError):
                publish_release.create_archive(files, archive, start)
            self.assertFalse(archive.exists())

    def test_archive_creation_refuses_wrong_zip_batch_number(self):
        archive = self.root / "9.zip"
        with self.assertRaises(ValueError):
            publish_release.create_archive(self.files, archive, 8)
        self.assertFalse(archive.exists())

    def test_zip_with_extra_file_or_nested_name_is_rejected(self):
        for extra in ("report.json", "nested/8.1.mp4", "../8.1.mp4"):
            with self.subTest(extra=extra):
                archive = self.root / "invalid.zip"
                with zipfile.ZipFile(archive, "w") as packed:
                    for path in self.files:
                        packed.write(path, path.name)
                    packed.writestr(extra, b"extra")
                with self.assertRaises(ValueError):
                    publish_release.validate_archive(archive)

    def test_auto_numbered_archive_validation_rejects_gaps_duplicates_and_padded_names(self):
        invalid_names = (
            ["8.1.mp4", "8.2.mp4", "8.4.mp4", "8.5.mp4"],
            ["8.1.mp4", "8.2.mp4", "8.3.mp4", "8.3.mp4"],
            ["08.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.mp4"],
            ["8.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.txt"],
            ["8.1.mp4", "8.2.mp4", "8.3.mp4", "9.4.mp4"],
            ["8.mp4", "9.mp4", "10.mp4", "11.mp4"],
        )
        for names in invalid_names:
            with self.subTest(names=names):
                archive = self.root / "invalid.zip"
                with warnings.catch_warnings(), zipfile.ZipFile(archive, "w") as packed:
                    warnings.simplefilter("ignore", UserWarning)
                    for name in names:
                        packed.writestr(name, b"video fixture")
                with self.assertRaises(ValueError):
                    publish_release.validate_archive(archive)

    def test_explicit_batch_must_match_all_four_video_names(self):
        archive = self.root / "8.zip"
        publish_release.create_archive(self.files, archive, 8)
        self.assertEqual(publish_release.validate_archive(archive), ("8.1.mp4", "8.2.mp4", "8.3.mp4", "8.4.mp4"))
        with self.assertRaises(ValueError):
            publish_release.validate_archive(archive, 9)

    def test_legacy_archive_is_readable_but_cannot_match_an_explicit_new_start(self):
        archive = self.root / "legacy.zip"
        with zipfile.ZipFile(archive, "w") as packed:
            for name in LEGACY_FILES:
                packed.writestr(name, b"old video fixture")
        original_bytes = archive.read_bytes()
        self.assertEqual(publish_release.validate_archive(archive), LEGACY_FILES)
        with self.assertRaises(ValueError):
            publish_release.validate_archive(archive, 8)
        self.assertEqual(archive.read_bytes(), original_bytes)

    def test_download_fetches_only_verified_zip_and_keeps_it_packaged(self):
        archive = self.root / "8.zip"
        publish_release.create_archive(self.files, archive, self.start_number)
        self.assert_download_preserves_archive(archive)

    def test_download_preserves_legacy_release_filenames_and_bytes(self):
        archive = self.root / "videos.zip"
        with zipfile.ZipFile(archive, "w") as packed:
            for name in LEGACY_FILES:
                packed.writestr(name, b"old video fixture")
        self.assert_download_preserves_archive(archive)

    def test_download_rejects_zip_batch_number_that_differs_from_inner_videos(self):
        archive = self.root / "8.zip"
        publish_release.create_archive(self.files, archive, 8)
        with self.assertRaises(ValueError):
            self.assert_download_preserves_archive(archive, remote_name="9.zip")

    def test_new_numbered_videos_cannot_use_legacy_zip_name(self):
        archive = self.root / "8.zip"
        publish_release.create_archive(self.files, archive, 8)
        with self.assertRaisesRegex(ValueError, "旧 videos.zip"):
            self.assert_download_preserves_archive(archive, remote_name="videos.zip")

    def assert_download_preserves_archive(self, archive, remote_name=None):
        name = remote_name or archive.name
        responses = [
            [{"databaseId": 123}],
            {"status": "completed", "conclusion": "success", "run_attempt": 2,
             "path": ".github/workflows/cloud-video.yml"},
            {"isDraft": False, "assets": [{"name": name, "size": archive.stat().st_size,
                                            "state": "uploaded"}]},
        ]

        def download(command, **kwargs):
            self.assertEqual(command[:4], ["gh", "release", "download", "geo-video-123-2"])
            self.assertEqual(command[command.index("--pattern") + 1], name)
            destination = Path(command[command.index("--dir") + 1])
            shutil.copyfile(archive, destination / name)

        with patch.object(download_results, "ROOT", self.root), \
                patch.object(download_results, "command_json", side_effect=responses), \
                patch.object(download_results.subprocess, "run", side_effect=download):
            result = download_results.download()
        self.assertEqual(result.name, name)
        self.assertEqual([p.name for p in result.parent.iterdir()], [name])
        self.assertEqual(result.read_bytes(), archive.read_bytes())

    def test_draft_release_is_not_downloaded(self):
        responses = [
            {"status": "completed", "conclusion": "success", "run_attempt": 2,
             "path": ".github/workflows/cloud-video.yml"},
            {"isDraft": True, "assets": []},
        ]
        with patch.object(download_results, "command_json", side_effect=responses), \
                patch.object(download_results.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "正式发布"):
                download_results.download(123)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
