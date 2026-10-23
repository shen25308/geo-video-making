"""Reject damaged or misdirected delivery manifests before any publication."""
import copy
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('batch26', Path(__file__).parents[1] / 'scripts/deliver_batch26.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def manifest():
    record = {'bytes': 4, 'sha256': 'a' * 64}
    video_files = [dict(path=f'26.{i}.mp4', bytes=1, sha256='b' * 64,
                        video=dict(width=720, height=1280, duration=40, mirror=i != 1))
                   for i in range(1, 5)]
    return dict(schema_version=1, repository=m.REPOSITORY, delivery_id=m.DELIVERY,
                groups=[26], raw_sources_included=False, archives=[
                    dict(archive_name=name, **record,
                         parts=[dict(**record, blob_sha='c' * 40)], files=files)
                    for name, files in [('26.zip', video_files), ('26-graphics.zip', [
                        dict(path='01-封面.png', bytes=1, sha256='d' * 64)])]])


class DeliveryValidation(unittest.TestCase):
    def test_expected_delivery(self):
        self.assertEqual(len(m.validate_manifest(manifest())), 2)

    def test_wrong_repository(self):
        data = manifest(); data['repository'] = 'someone/else'
        with self.assertRaises(ValueError): m.validate_manifest(data)

    def test_wrong_batch_or_mirror(self):
        for field, value in [('path', '27.1.mp4'), ('video', dict(width=720, height=1280, duration=40, mirror=True))]:
            data = manifest(); data['archives'][0]['files'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError): m.validate_manifest(data)

    def test_duplicate_archive_rejected(self):
        data = manifest(); data['archives'][1] = copy.deepcopy(data['archives'][0])
        with self.assertRaises(ValueError): m.validate_manifest(data)

    def test_invalid_paths(self):
        for path in ['../escape.png', '/absolute.png', 'a/../escape.png', 'a\\b.png', '.git/config', 'a\nb.png']:
            with self.subTest(path=path), self.assertRaises(ValueError): m.safe_path(path)

    def test_chunk_sizes_must_add_up(self):
        data = manifest(); data['archives'][0]['parts'][0]['bytes'] = 3
        with self.assertRaises(ValueError): m.validate_manifest(data)

    def test_same_size_corruption_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'asset.zip'; path.write_bytes(b'good')
            record = dict(bytes=4, sha256=hashlib.sha256(b'good').hexdigest())
            m.check_file(path, record)
            path.write_bytes(b'evil')
            with self.assertRaises(ValueError): m.check_file(path, record)


if __name__ == '__main__': unittest.main()
