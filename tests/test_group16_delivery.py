"""The delivery bridge accepts finished packages, never paths or raw footage."""
import copy
import hashlib
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile

from scripts import publish_group16_delivery as delivery


class Group16DeliveryTests(unittest.TestCase):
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
