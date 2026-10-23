import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location("publish_delivery", Path(__file__).parents[1] / "scripts/publish_delivery.py")
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)


class ReleaseVerificationTests(unittest.TestCase):
    def run_release(self, corrupt_download=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "delivery"
            folder.mkdir()
            versions = []
            for index in range(4):
                name = f"version-{index}"
                version = folder / name
                version.mkdir()
                video = version / "video.mp4"
                video.write_bytes(f"finished export {index}".encode())
                versions.append(dict(id=name, sha256=delivery.digest(video)))
            package = folder.with_suffix(".zip")
            package.write_bytes(b"the original verified delivery package")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps(dict(repository="owner/repo", versions=versions,
                bytes=package.stat().st_size, sha256=delivery.digest(package),
                release=dict(publish=True, tag="batch-v2", title="Finished videos", notes="Official screenshots"))))
            published, uploaded = [], []

            def fake_gh(*args, **kwargs):
                if args[:2] == ("release", "view"):
                    if not published:
                        return subprocess.CompletedProcess(args, 1, "", "release not found")
                    return subprocess.CompletedProcess(args, 0, json.dumps(dict(url="https://example.com/release", isDraft=False, assets=[])), "")
                if args[:2] == ("release", "upload"):
                    uploaded.extend(Path(value) for value in args[3:args.index("--repo")])
                if args[:2] == ("release", "download"):
                    destination = Path(args[args.index("--dir") + 1])
                    for file in uploaded:
                        shutil.copyfile(file, destination / file.name)
                    if corrupt_download:
                        (destination / "version-0.mp4").write_bytes(b"truncated")
                if args[:2] == ("release", "edit"):
                    published.append(args)
                return subprocess.CompletedProcess(args, 0, "", "")

            with mock.patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo", "RELEASE_TARGET": "1" * 40}), \
                    mock.patch("sys.argv", ["publish_delivery.py", str(manifest), str(folder)]), \
                    mock.patch.object(delivery, "gh", side_effect=fake_gh):
                if corrupt_download:
                    with self.assertRaisesRegex(RuntimeError, "下载后校验失败"):
                        delivery.main()
                    self.assertFalse(published)
                    self.assertFalse((folder / "release-receipt.json").exists())
                else:
                    delivery.main()
                    self.assertEqual(len(published), 1)
                    receipt = json.loads((folder / "release-receipt.json").read_text())
                    self.assertEqual(receipt["verified_sha256"]["four-videos.zip"], delivery.digest(package))
                    self.assertFalse(receipt["raw_sources_included"])

    def test_publishes_only_after_all_downloaded_assets_match(self):
        self.run_release()

    def test_corrupt_remote_asset_leaves_release_unpublished(self):
        self.run_release(corrupt_download=True)
