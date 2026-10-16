import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

spec = importlib.util.spec_from_file_location("fetch_delivery", Path(__file__).parents[1] / "scripts/fetch_delivery.py")
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)


class DeliveryIntegrityTests(unittest.TestCase):
    def run_delivery(self, corrupt=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stream = io.BytesIO()
            with ZipFile(stream, "w") as archive:
                for i in range(4):
                    archive.writestr(f"{i}/video.mp4", f"finished export {i}")
            package = stream.getvalue()
            blocks = [package[:103], package[103:]]
            m = dict(repository="owner/repo", bytes=len(package), sha256=hashlib.sha256(package).hexdigest(),
                     parts=[dict(blob_sha=str(i + 1) * 40, bytes=len(block), sha256=hashlib.sha256(block).hexdigest())
                            for i, block in enumerate(blocks)])
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps(m))
            if corrupt:
                blocks[1] += b"unexpected"
            responses = [io.BytesIO(json.dumps(dict(encoding="base64", content=base64.b64encode(block).decode())).encode()) for block in blocks]
            output = root / "delivery"
            with mock.patch.dict("os.environ", {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_TOKEN": "test-token"}), \
                    mock.patch("sys.argv", ["fetch_delivery.py", str(manifest), "--output-dir", str(output)]), \
                    mock.patch.object(delivery.urllib.request, "urlopen", side_effect=responses):
                if corrupt:
                    with self.assertRaisesRegex(ValueError, "分块校验失败"):
                        delivery.main()
                    self.assertFalse(output.exists())
                else:
                    delivery.main()
                    self.assertEqual(len(list(output.glob("*/video.mp4"))), 4)
                    self.assertEqual((output / "3/video.mp4").read_text(), "finished export 3")

    def test_reassembles_final_zip_in_part_order(self):
        self.run_delivery()

    def test_corrupt_part_does_not_publish_any_files(self):
        self.run_delivery(corrupt=True)
