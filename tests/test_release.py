"""Ensure failed or contaminated renders cannot become published deliverables."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import download_results, publish_release


class ReleaseBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.outputs = self.root / "outputs"
        self.outputs.mkdir()
        for name in publish_release.EXPECTED_FILES:
            (self.outputs / name).write_bytes(b"test video content " + name.encode())
        self.commands = []
        self.archive_size = None
        self.remote_extra = False
        self.remote_bad_size = False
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
            assets = [{"name": "videos.zip", "size": self.archive_size + int(self.remote_bad_size),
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
            self.assertEqual(archive.name, "videos.zip")
            publish_release.validate_archive(archive)
            self.archive_size = archive.stat().st_size
            with zipfile.ZipFile(archive) as packed:
                self.assertEqual(packed.namelist(), list(publish_release.EXPECTED_FILES))
                for name in packed.namelist():
                    self.assertEqual(packed.read(name), (self.outputs / name).read_bytes())
        return subprocess.CompletedProcess(command, 0)

    def publish(self):
        return publish_release.publish(self.outputs, "owner/repo", 123, 2, "a" * 40)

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
        self.assertEqual({p.name for p in self.outputs.iterdir()}, set(publish_release.EXPECTED_FILES))

    def test_extra_report_refuses_all_remote_operations(self):
        (self.outputs / "report.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "多出"):
            self.publish()
        self.assertEqual(self.commands, [])

    def test_missing_video_refuses_all_remote_operations(self):
        (self.outputs / publish_release.EXPECTED_FILES[-1]).unlink()
        with self.assertRaisesRegex(ValueError, "缺少"):
            self.publish()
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
        for kind in ("remote_extra", "remote_bad_size", "remote_state"):
            with self.subTest(kind=kind):
                self.commands.clear()
                old = getattr(self, kind)
                setattr(self, kind, "new" if kind == "remote_state" else True)
                with self.assertRaises(ValueError):
                    self.publish()
                self.assertEqual([c[2] for c in self.writes()], ["create", "upload"])
                setattr(self, kind, old)

    def test_symlink_is_not_a_deliverable(self):
        video = self.outputs / publish_release.EXPECTED_FILES[0]
        video.unlink()
        video.symlink_to(self.outputs / publish_release.EXPECTED_FILES[1])
        with self.assertRaisesRegex(ValueError, "普通文件"):
            self.publish()
        self.assertEqual(self.commands, [])


class ArchiveAndDownloadBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.files = []
        for name in publish_release.EXPECTED_FILES:
            path = self.root / name
            path.write_bytes(name.encode())
            self.files.append(path)

    def test_renderer_and_publisher_agree_on_the_only_deliverables(self):
        import make_four_videos
        self.assertEqual(make_four_videos.EXPECTED_FILES, publish_release.EXPECTED_FILES)

    def test_archive_metadata_and_content_are_repeatable(self):
        first, second = self.root / "first.zip", self.root / "second.zip"
        publish_release.create_archive(self.files, first)
        publish_release.create_archive(self.files, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_zip_with_extra_file_or_nested_name_is_rejected(self):
        for extra in ("report.json", "nested/01-original.mp4", "../01-original.mp4"):
            with self.subTest(extra=extra):
                archive = self.root / "invalid.zip"
                with zipfile.ZipFile(archive, "w") as packed:
                    for path in self.files:
                        packed.write(path, path.name)
                    packed.writestr(extra, b"extra")
                with self.assertRaisesRegex(ValueError, "四个 MP4"):
                    publish_release.validate_archive(archive)

    def test_download_fetches_only_verified_zip_and_keeps_it_packaged(self):
        archive = self.root / "fixture.zip"
        publish_release.create_archive(self.files, archive)
        responses = [
            [{"databaseId": 123}],
            {"status": "completed", "conclusion": "success", "run_attempt": 2,
             "path": ".github/workflows/cloud-video.yml"},
            {"isDraft": False, "assets": [{"name": "videos.zip", "size": archive.stat().st_size,
                                            "state": "uploaded"}]},
        ]

        def download(command, **kwargs):
            self.assertEqual(command[:4], ["gh", "release", "download", "geo-video-123-2"])
            self.assertEqual(command[command.index("--pattern") + 1], "videos.zip")
            destination = Path(command[command.index("--dir") + 1])
            shutil.copyfile(archive, destination / "videos.zip")

        with patch.object(download_results, "ROOT", self.root), \
                patch.object(download_results, "command_json", side_effect=responses), \
                patch.object(download_results.subprocess, "run", side_effect=download):
            result = download_results.download()
        self.assertEqual(result.name, "videos.zip")
        self.assertEqual([p.name for p in result.parent.iterdir()], ["videos.zip"])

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
