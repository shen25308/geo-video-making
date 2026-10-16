"""The delivery bridge accepts finished packages, never paths or raw footage."""
import copy
import hashlib
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import publish_group16_delivery as delivery


class Group16DeliveryTests(unittest.TestCase):
    def test_sanitized_draft_asset_is_renamed_only_after_downloading_exact_bytes(self):
        payload = b"finished graphic ZIP bytes"
        package = {"name": delivery.ARCHIVE_NAMES["graphics"], "bytes": len(payload),
                   "sha256": hashlib.sha256(payload).hexdigest()}
        asset = {"id": delivery.LEGACY_GRAPHIC_ASSET_ID, "name": "16-.zip", "size": len(payload),
                 "state": "uploaded", "digest": "sha256:" + package["sha256"]}
        release = {"id": delivery.LEGACY_GRAPHIC_DRAFT_ID, "draft": True,
                   "tag_name": "group-16-graphics-" + package["sha256"], "assets": [asset]}
        downloaded = copy.deepcopy(release)
        downloaded["assets"][0]["download_count"] = 1
        renamed = copy.deepcopy(downloaded)
        renamed["assets"][0].update(name=delivery.GRAPHIC_ASSET_NAME, label=delivery.GRAPHIC_ASSET_LABEL)
        commands = []

        def command(args, **kwargs):
            commands.append(args)
            if "--header" in args:
                kwargs["stdout"].write(payload)
            return subprocess.CompletedProcess(args, 0)

        with patch.object(delivery.subprocess, "run", side_effect=command), \
                patch.object(delivery, "read_release", side_effect=[downloaded, renamed]):
            self.assertEqual(delivery.recover_sanitized_graphic_name(release, package), renamed)
        self.assertEqual(len(commands), 2)
        self.assertIn("Accept: application/octet-stream", commands[0])
        self.assertEqual(commands[1][2:4], ["--method", "PATCH"])
        self.assertIn("name=" + delivery.GRAPHIC_ASSET_NAME, commands[1])
        self.assertIn("label=" + delivery.GRAPHIC_ASSET_LABEL, commands[1])

        for change in ("published", "wrong_id", "wrong_bytes"):
            suspect = copy.deepcopy(release)
            if change == "published":
                suspect["draft"] = False
            elif change == "wrong_id":
                suspect["assets"][0]["id"] += 1

            def corrupt_download(args, **kwargs):
                self.assertNotIn("PATCH", args)
                kwargs["stdout"].write(b"different bytes")
                return subprocess.CompletedProcess(args, 0)

            with self.subTest(change=change), patch.object(delivery.subprocess, "run", side_effect=corrupt_download), \
                    patch.object(delivery, "read_release") as reread, self.assertRaises(ValueError):
                delivery.recover_sanitized_graphic_name(suspect, package)
            reread.assert_not_called()

    def test_finds_draft_before_git_tag_exists_across_release_pages(self):
        tag = "group-16-graphics-" + "a" * 64
        draft = {"id": 123, "tag_name": tag, "draft": True, "assets": []}
        pages = [[{"id": 122, "tag_name": "old-release", "draft": False}], [draft]]
        with patch.object(delivery, "gh_json", return_value=pages) as api:
            self.assertEqual(delivery.read_release(tag), draft)
            api.assert_called_once_with("api", "--paginate", "--slurp",
                                        f"repos/{delivery.REPOSITORY}/releases?per_page=100")
        with patch.object(delivery, "gh_json", return_value=pages):
            with self.assertRaisesRegex(ValueError, "not visible"):
                delivery.read_release("missing-release")

    def test_manifest_rejects_injected_paths_bad_digests_and_inconsistent_parts(self):
        package = {"name": "16.zip", "bytes": 3, "sha256": "a" * 64,
                   "parts": [{"blob_sha": "b" * 40, "bytes": 3, "sha256": "c" * 64}]}
        manifest = {"schema_version": 1, "batch": 16, "repository": delivery.REPOSITORY,
                    "raw_sources_included": False, "video": package,
                    "graphics": {**copy.deepcopy(package), "name": "16-小红书四账号.zip"}}
        self.assertEqual(delivery.validate_manifest(manifest), manifest)
        cases = [
            ("video", "name", "../16.zip"),
            ("video", "sha256", "z" * 64),
            ("video", "bytes", 4),
            ("graphics", "parts", [{"blob_sha": "../raw", "bytes": 3, "sha256": "c" * 64}]),
        ]
        for kind, key, value in cases:
            altered = copy.deepcopy(manifest)
            altered[kind][key] = value
            with self.subTest(kind=kind, key=key), self.assertRaises(ValueError):
                delivery.validate_manifest(altered)
        with self.assertRaises(ValueError):
            delivery.read_manifest(Path("/tmp/unrelated-group-16.json"))

    def test_archive_validation_preserves_flat_video_contract_and_four_safe_accounts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = []
            for version in range(1, 5):
                path = root / f"16.{version}.mp4"
                path.write_bytes(f"test movie {version}".encode())
                files.append(path)
            video = root / "16.zip"
            delivery.publish_release.create_archive(files, video, 16)
            package = {"bytes": video.stat().st_size, "sha256": hashlib.sha256(video.read_bytes()).hexdigest(),
                       "name": "16.zip"}
            canonical = delivery.prepare_video(video, root / "extracted", package)
            self.assertEqual(canonical.read_bytes(), video.read_bytes())
            for bad_entry in ("../escape.txt", "A/raw.mp4", "inputs/source.txt", "A/../../bad.txt", "A/link.txt"):
                graphics = root / "graphics.zip"
                with zipfile.ZipFile(graphics, "w") as packed:
                    for account in "ABCD":
                        packed.writestr(f"video-16/{account}/正文.txt", "可发布正文")
                    if bad_entry.endswith("link.txt"):
                        entry = zipfile.ZipInfo(bad_entry)
                        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                        packed.writestr(entry, "target")
                    else:
                        packed.writestr(bad_entry, "bad")
                with self.subTest(entry=bad_entry), self.assertRaises(ValueError):
                    delivery.validate_graphics(graphics)
            with zipfile.ZipFile(graphics, "w") as packed:
                for account in "ABCD":
                    packed.writestr(f"video-16/{account}/正文.txt", "可发布正文")
            delivery.validate_graphics(graphics)


if __name__ == "__main__":
    unittest.main()
