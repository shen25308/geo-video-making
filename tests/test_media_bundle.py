import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

spec = importlib.util.spec_from_file_location("media_bundle", Path(__file__).parents[1] / "scripts/publish_media_bundle.py")
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)


class MediaBundleTests(unittest.TestCase):
    def fixture(self):
        stream = io.BytesIO()
        assets = []
        with ZipFile(stream, "w") as archive:
            for i in range(4):
                data = f"finished-video-{i}".encode()
                member = f"视频/{i}/video.mp4"
                archive.writestr(member, data)
                assets.append(dict(name=f"{i}.mp4", member=member, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
            archive.writestr("图文/01.png", b"page")
        package = stream.getvalue()
        manifest = dict(package="batch.zip", bytes=len(package), sha256=hashlib.sha256(package).hexdigest(), assets=assets,
                        repository="owner/repo", release=dict(publish=True, tag="batch-25", title="25", notes="Finished assets"))
        return manifest, package

    def test_final_videos_and_full_package_are_byte_identical(self):
        manifest, package = self.fixture()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "out"
            delivery.stage_bundle(manifest, package, folder)
            self.assertEqual((folder / "batch.zip").read_bytes(), package)
            self.assertEqual((folder / "3.mp4").read_bytes(), b"finished-video-3")

    def test_corrupt_package_or_member_writes_nothing(self):
        for mode in ["package", "member"]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                manifest, package = self.fixture()
                if mode == "package":
                    package += b"corrupt"
                else:
                    manifest["assets"][1]["sha256"] = "0" * 64
                folder = Path(temp) / "out"
                with self.assertRaises(ValueError):
                    delivery.stage_bundle(manifest, package, folder)
                self.assertFalse(folder.exists())

    def test_asset_path_cannot_escape_staging_folder(self):
        manifest, package = self.fixture()
        manifest["assets"][0]["name"] = "../outside.mp4"
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                delivery.stage_bundle(manifest, package, Path(temp) / "out")

    def test_failed_download_verification_never_publishes(self):
        manifest, package = self.fixture()
        calls = []
        def fake_gh(*args, **kwargs):
            calls.append(args)
            if args[:2] == ("release", "view"):
                return subprocess.CompletedProcess(args, 0, json.dumps({"isDraft": True}), "")
            if args[:2] == ("release", "download"):
                (Path(args[args.index("--dir") + 1]) / "batch.zip").write_bytes(b"corrupt")
            return subprocess.CompletedProcess(args, 0, "", "")
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "out"
            delivery.stage_bundle(manifest, package, folder)
            with mock.patch.object(delivery, "gh", side_effect=fake_gh), mock.patch.dict("os.environ", {"RELEASE_TARGET": "a" * 40}):
                with self.assertRaisesRegex(RuntimeError, "will not be published"):
                    delivery.publish(manifest, folder)
            self.assertFalse(any(call[:2] == ("release", "edit") for call in calls))


if __name__ == "__main__":
    unittest.main()
