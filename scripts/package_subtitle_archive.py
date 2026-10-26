#!/usr/bin/env python3
"""Rebuild and verify the approved subtitle-only ZIP from repository text files."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / 'deliveries/subtitles-20261025.json').read_text())
source = root / 'subtitles/20261025'
dist = root / 'dist'
dist.mkdir(exist_ok=True)
target = dist / 'subtitles-25-groups.zip'
expected = {entry['path'] for entry in manifest['files']}
actual = {str(p.relative_to(source)) for p in source.rglob('*') if p.is_file()}
if actual != expected:
    raise ValueError('Subtitle inventory differs from the approved archive')
with ZipFile(target, 'w') as archive:
    for entry in manifest['files']:
        path = source / entry['path']
        if not path.resolve().is_relative_to(source.resolve()):
            raise ValueError('Invalid archive member path')
        data = path.read_bytes()
        if len(data) != entry['bytes'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('Subtitle content mismatch: ' + entry['path'])
        info = ZipInfo(manifest['archive_root'] + '/' + entry['path'], tuple(entry['date_time']))
        for field in ('compress_type', 'create_system', 'create_version', 'extract_version', 'external_attr', 'internal_attr'):
            setattr(info, field, entry[field])
        archive.writestr(info, data, compresslevel=9)
digest = hashlib.sha256(target.read_bytes()).hexdigest()
if digest != manifest['archive_sha256']:
    raise ValueError('Rebuilt ZIP differs from the approved ZIP')
with ZipFile(target) as archive:
    if archive.testzip() is not None:
        raise ValueError('ZIP CRC verification failed')
(dist / 'SHA256SUMS.txt').write_text(digest + '  ' + target.name + '\n', encoding='utf-8')
print(json.dumps({'groups': 25, 'srt_files': 128, 'files': len(expected), 'bytes': target.stat().st_size, 'sha256': digest}))
