#!/usr/bin/env python3
"""Fetch approved final exports from GitHub blobs for Release delivery.

The Git tree stores only the delivery manifest. Source clips are never read or
uploaded by this utility. Completed exports are uploaded separately as blobs.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import urllib.request
from zipfile import ZipFile


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("--output-dir", type=Path, required=True)
    a = p.parse_args()
    m = json.loads(a.manifest.read_text(encoding="utf-8"))
    repo = os.environ["GITHUB_REPOSITORY"]
    if m["repository"] != repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        p.error("交付清单不属于当前仓库")
    parts = m.get("parts") or [m]
    package = bytearray()
    for part in parts:
        blob = part["blob_sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", blob):
            p.error("无效的 blob SHA")
        request = urllib.request.Request(f"https://api.github.com/repos/{repo}/git/blobs/{blob}", headers={
            "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        with urllib.request.urlopen(request, timeout=90) as response:
            data = json.load(response)
        if data.get("encoding") != "base64":
            raise ValueError("GitHub 返回了非 base64 内容")
        block = base64.b64decode(data["content"])
        if len(block) != part["bytes"] or hashlib.sha256(block).hexdigest() != part["sha256"]:
            raise ValueError("成片分块校验失败")
        package.extend(block)
    if len(package) != m["bytes"] or hashlib.sha256(package).hexdigest() != m["sha256"]:
        raise ValueError("成片包校验失败")
    archive_path = a.output_dir.with_suffix(".zip")
    if archive_path.exists():
        raise FileExistsError(archive_path)
    a.output_dir.mkdir(parents=True, exist_ok=False)
    with ZipFile(io.BytesIO(package)) as archive:
        extras = {x['path']: x for x in m.get('extra_assets', [])}
        if len(extras) != len(m.get('extra_assets', [])):
            raise ValueError('重复的额外交付附件')
        for name in extras:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', name):
                raise ValueError('额外附件必须是顶层安全文件名')
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in item.filename or item.is_dir():
                raise ValueError("交付包中存在异常路径")
            if item.file_size > 100_000_000 or (path.suffix not in {".mp4", ".srt", ".json", ".txt"} and item.filename not in extras):
                raise ValueError("交付包中存在非成片内容")
            if item.filename in extras:
                content = archive.read(item)
                expected = extras[item.filename]
                if len(content) != expected['bytes'] or hashlib.sha256(content).hexdigest() != expected['sha256']:
                    raise ValueError('额外交付附件校验失败')
        if not extras.keys() <= set(archive.namelist()):
            raise ValueError('缺少额外交付附件')
        if len([x for x in archive.namelist() if x.endswith("/video.mp4")]) != 4:
            raise ValueError("交付包必须包含四个视频")
        archive.extractall(a.output_dir)
    # Keep the exact approved bytes for a reproducible, retryable Release upload.
    with archive_path.open("xb") as stream:
        stream.write(package)
    (a.output_dir / "delivery.json").write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("四版成片包校验通过；原始素材未包含在交付中。")


if __name__ == "__main__":
    main()
