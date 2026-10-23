#!/usr/bin/env python3
"""Publish verified finished exports as a GitHub Release; never upload source clips."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def gh(*args, check=True):
    return subprocess.run(["gh", *args], text=True, capture_output=True, check=check, timeout=300)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    release = manifest["release"]
    if release.get("publish") is not True:
        raise ValueError("交付清单尚未指定发布 Release")
    repo, target, tag = os.environ["GITHUB_REPOSITORY"], os.environ["RELEASE_TARGET"], release["tag"]
    if repo != manifest["repository"] or not re.fullmatch(r"[0-9a-f]{40}", target):
        raise ValueError("仓库或 Release 提交无效")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", tag):
        raise ValueError("Release 标签无效")
    versions = manifest["versions"]
    if len(versions) != 4 or len({v["id"] for v in versions}) != 4:
        raise ValueError("交付清单必须包含四个不同版本")
    with tempfile.TemporaryDirectory(prefix="video-release-") as temporary:
        stage = Path(temporary)
        files = []
        for version in versions:
            name = version["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                raise ValueError("版本名称无效")
            source = args.folder / name / "video.mp4"
            if digest(source) != version["sha256"]:
                raise ValueError(f"{name} 的成片摘要不符")
            destination = stage / f"{name}.mp4"
            shutil.copyfile(source, destination)
            files.append(destination)
        for asset in manifest.get('extra_assets', []):
            name = asset['path']
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', name):
                raise ValueError('额外附件名称无效')
            source = args.folder / name
            if source.stat().st_size != asset['bytes'] or digest(source) != asset['sha256']:
                raise ValueError('额外附件摘要不符')
            destination = stage / name
            if destination.exists():
                raise ValueError('附件名称冲突')
            shutil.copyfile(source,destination)
            files.append(destination)
        package_name = release.get('package_name','four-videos.zip')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.zip', package_name):
            raise ValueError('完整交付包名称无效')
        package = stage / package_name
        if package.exists():
            raise ValueError('完整交付包名称冲突')
        approved_package = args.folder.with_suffix(".zip")
        if digest(approved_package) != manifest["sha256"] or approved_package.stat().st_size != manifest["bytes"]:
            raise ValueError("Release 必须使用已校验的完整成片 ZIP")
        shutil.copyfile(approved_package, package)
        files.append(package)
        provenance = args.folder / "source-provenance.json"
        if provenance.is_file():
            shutil.copyfile(provenance, stage / provenance.name)
            files.append(stage / provenance.name)
        sums = stage / "SHA256SUMS.txt"
        sums.write_text("".join(f"{digest(path)}  {path.name}\n" for path in files))
        files.append(sums)
        notes = stage / "release-notes.md"
        notes.write_text(release["notes"], encoding="utf-8")

        result = gh("release", "view", tag, "--repo", repo, "--json", "url,isDraft,assets", check=False)
        if result.returncode:
            if "not found" not in result.stderr.lower():
                raise RuntimeError(result.stderr)
            gh("release", "create", tag, "--repo", repo, "--target", target, "--draft",
               "--title", release["title"], "--notes-file", str(notes))
            is_draft = True
        else:
            is_draft = json.loads(result.stdout)["isDraft"]
        if is_draft:
            gh("release", "upload", tag, *[str(path) for path in files], "--repo", repo, "--clobber")

        # Verify what GitHub actually serves before making a draft public.
        downloads = stage / "downloaded"
        downloads.mkdir()
        gh("release", "download", tag, "--repo", repo, "--dir", str(downloads))
        expected = {path.name: digest(path) for path in files}
        actual = {path.name: digest(path) for path in downloads.iterdir() if path.is_file()}
        if actual != expected:
            raise RuntimeError("Release 附件下载后校验失败；不会发布或替换已发布内容")
        if is_draft:
            gh("release", "edit", tag, "--repo", repo, "--draft=false")
        receipt = json.loads(gh("release", "view", tag, "--repo", repo, "--json", "url,isDraft,assets").stdout)
        receipt["verified_sha256"] = expected
        receipt["raw_sources_included"] = False
        (args.folder / "release-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
        print("RELEASE_RESULT=" + json.dumps(receipt, ensure_ascii=False))


if __name__ == "__main__":
    main()
