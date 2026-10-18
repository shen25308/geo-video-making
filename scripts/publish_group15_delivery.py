#!/usr/bin/env python3
"""Verify the exact four videos and graphics, then publish two private ZIP assets."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.request

from fetch_group15_delivery import ARCHIVE_NAMES, REPOSITORY, check_file, validate_manifest

BRANCH = "codex/group-15-delivery-20261018"
TAG = "group-15-four-20261018"
TITLE = "第15组 · 1条原版+3条风格版与四账号图文"
SPEEDS = {"15.1.mp4": 1.0, "15.2.mp4": 0.97, "15.3.mp4": 0.93, "15.4.mp4": 0.88}
SOURCE_SECONDS = 29.966667
API_ROOT = f"https://api.github.com/repos/{REPOSITORY}"


def validate_verified(directory: Path, manifest: dict) -> dict:
    archives = validate_manifest(manifest)
    reports = []
    for kind, (record, inventory) in archives.items():
        check_file(directory / record["archive_name"], record)
        root = directory / "files" / kind
        actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
        if actual != set(inventory) or any(path.is_symlink() for path in root.rglob("*")):
            raise ValueError("Verified files no longer match the exact manifest inventory")
        for name, file_record in inventory.items():
            check_file(root / name, file_record)
        if kind != "video":
            continue
        for name, speed in SPEEDS.items():
            path = root / name
            probe = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
            ], text=True))
            streams = probe.get("streams", [])
            videos = [stream for stream in streams if stream.get("codec_type") == "video"]
            audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
            duration = float(probe.get("format", {}).get("duration", 0))
            if (len(videos) != 1 or len(audio) != 1
                    or (videos[0].get("width"), videos[0].get("height")) != (1080, 1920)
                    or audio[0].get("codec_name") != "aac" or not math.isfinite(duration)
                    or abs(duration - SOURCE_SECONDS / speed) > 0.3):
                raise ValueError(f"Unexpected full-video dimensions, audio, or duration: {name}")
            subprocess.run([
                "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(path),
                "-map", "0:v:0", "-map", "0:a:0", "-fps_mode", "passthrough",
                "-enc_time_base", "-1", "-f", "null", "-",
            ], check=True)
            reports.append({"video": name, "duration": duration, "speed": speed,
                            "mirror": name != "15.1.mp4", "decode_passed": True})
    return {"archives": 2, "video_checks": reports, "graphics_files": len(archives["graphics"][1])}


def api(path: str, *, payload: dict | None = None, method: str = "GET", allow_missing: bool = False):
    request = urllib.request.Request(
        API_ROOT + path, method=method,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}",
                 "Accept": "application/vnd.github+json", "Content-Type": "application/json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "group-15-delivery"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.loads(response.read(16 * 1024**2))
    except urllib.error.HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        raise RuntimeError(f"GitHub API failed with HTTP {error.code}: {path}") from error


def check_asset(asset: dict, record: dict, *, allow_pending_digest: bool = False) -> bool:
    if (asset.get("name") != record["archive_name"] or asset.get("size") != record["bytes"]
            or asset.get("state") != "uploaded"):
        raise ValueError("Remote asset name, size, or upload state differs from the verified archive")
    remote_digest = asset.get("digest")
    if remote_digest is None and allow_pending_digest:
        return False
    if remote_digest != "sha256:" + record["sha256"]:
        raise ValueError("Remote asset SHA-256 is missing or differs; the release stays unchanged")
    return True


def remote_asset_ready(asset: dict, record: dict) -> dict:
    if type(asset.get("id")) is not int or asset["id"] <= 0:
        raise ValueError("Unexpected remote asset ID")
    for attempt in range(5):
        current = api(f"/releases/assets/{asset['id']}")
        if check_asset(current, record, allow_pending_digest=True):
            return current
        if attempt < 4:
            time.sleep(2)
    raise ValueError("GitHub has not provided the asset SHA-256; keep the draft and retry this workflow")


def check_release(release: dict, marker: str, target: str) -> None:
    if (type(release.get("id")) is not int or release["id"] <= 0
            or release.get("tag_name") != TAG or release.get("name") != TITLE
            or release.get("target_commitish") != target or release.get("prerelease") is not False
            or type(release.get("draft")) is not bool or marker not in release.get("body", "")):
        raise ValueError("Existing release does not belong to this exact delivery; nothing is overwritten")


def check_remote_assets(release: dict, archives: dict, *, require_all: bool = True) -> dict:
    expected = {record["archive_name"]: record for record, _ in archives.values()}
    assets = release.get("assets", [])
    names = [asset.get("name") for asset in assets]
    if (len(set(names)) != len(names) or not set(names) <= set(expected)
            or (require_all and set(names) != set(expected))):
        raise ValueError("Release must contain exactly the two authorized ZIP assets")
    return {asset["name"]: remote_asset_ready(asset, expected[asset["name"]]) for asset in assets}


def release_body(marker: str) -> str:
    return f"""第15组完整交付：三段按第3→第1→第2段合并，原速母版约29.97秒。

`15.zip` 内仅包含四个完整视频，均为1080×1920、保留原声、烧录完整13条中文字幕：

| 文件 | 版本 | 速度 | 镜像 |
| --- | --- | --- | --- |
| 15.1.mp4 | 原背景、白底字幕 | 1.00倍 | 否 |
| 15.2.mp4 | 办公室、漫画字幕 | 0.97倍 | 是 |
| 15.3.mp4 | 书房、气泡字幕 | 0.93倍 | 是 |
| 15.4.mp4 | 绿植、青色字幕 | 0.88倍 | 是 |

后三版保持音调变速，字幕阅读方向正常。字幕沿用本组已校对文字；Terra按用户名称保留，Name Hijack按口述暂记。

`15-xiaohongshu.zip` 是既有四账号图文包，包含GEO科普、品牌运营、AI实测、营销观察的图片和发布文案；尚未向小红书发布。

两份ZIP及每个成员已核对SHA-256，四个视频通过完整解码。仓库保持私有，本次发布不设为全库latest。

{marker}
"""


def publish(directory: Path, manifest: dict) -> str:
    archives = validate_manifest(manifest)
    target = os.environ.get("GITHUB_SHA", "")
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REF") != f"refs/heads/{BRANCH}"
            or os.environ.get("GITHUB_EVENT_NAME") != "push"
            or not re.fullmatch(r"[0-9a-f]{40}", target) or not os.environ.get("GH_TOKEN")):
        raise ValueError("Publication requires the dedicated repository, push branch, SHA, and GH_TOKEN")
    if api("").get("private") is not True:
        raise ValueError("This delivery is authorized only for the existing private repository")
    manifest_hash = hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                                             separators=(",", ":")).encode()).hexdigest()
    marker = f"<!-- group-15-delivery manifest-sha256={manifest_hash} target={target} -->"
    release = api(f"/releases/tags/{TAG}", allow_missing=True)
    if release is None:
        # A draft has no tag until publication; include drafts when recovering an interrupted upload.
        matches = []
        page = 1
        while True:
            drafts = api(f"/releases?per_page=100&page={page}")
            if not isinstance(drafts, list):
                raise ValueError("Unexpected GitHub release listing")
            matches.extend(item for item in drafts if item.get("tag_name") == TAG)
            if len(drafts) < 100:
                break
            page += 1
        if len(matches) > 1:
            raise ValueError("Multiple releases use this tag; refusing to select one")
        release = matches[0] if matches else None
    if release is None:
        if api(f"/git/ref/tags/{TAG}", allow_missing=True) is not None:
            raise ValueError("The tag already exists without this delivery; it will not be changed")
        release = api("/releases", method="POST", payload={
            "tag_name": TAG, "target_commitish": target, "name": TITLE,
            "body": release_body(marker), "draft": True, "prerelease": False, "make_latest": "false"})
    check_release(release, marker, target)
    existing = check_remote_assets(release, archives, require_all=not release["draft"])
    if release["draft"]:
        for record, _ in archives.values():
            if record["archive_name"] not in existing:
                subprocess.run(["gh", "release", "upload", TAG,
                                str(directory / record["archive_name"]), "--repo", REPOSITORY], check=True)
        release = api(f"/releases/{release['id']}")
        check_release(release, marker, target)
        if release["draft"] is not True:
            raise ValueError("Release left draft state unexpectedly; publication stopped")
        check_remote_assets(release, archives)
        release = api(f"/releases/{release['id']}", method="PATCH",
                      payload={"draft": False, "make_latest": "false"})
    release = api(f"/releases/{release['id']}")
    check_release(release, marker, target)
    check_remote_assets(release, archives)
    if release["draft"] is not False:
        raise ValueError("The release was not published successfully")
    return f"https://github.com/{REPOSITORY}/releases/tag/{TAG}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--verified-dir", required=True, type=Path)
    parser.add_argument("--verify-only", action="store_true", help="Decode and verify locally; no GitHub requests")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    print(json.dumps(validate_verified(args.verified_dir, manifest), ensure_ascii=False), flush=True)
    if not args.verify_only:
        print(publish(args.verified_dir, manifest), flush=True)


if __name__ == "__main__":
    main()
