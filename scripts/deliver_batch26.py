#!/usr/bin/env python3
"""Recover verified, uncommitted Git blobs and publish the authorized private release."""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED

REPOSITORY = "shen25308/geo-video-making"
DELIVERY = "batch26-citations-delivery-20261022"
BRANCH = "codex/" + DELIVERY
TAG = "batch26-carousel-20261022"
TITLE = "第26组 · 图文与引用资料"
GROUPS = (26,)
ARCHIVES = {"26.zip": 26, "26-graphics.zip": None}
MAX_PART = 4 * 1024**2
MAX_ARCHIVE = 2 * 1024**3 - 1
API = f"https://api.github.com/repos/{REPOSITORY}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024**2), b""):
            h.update(block)
    return h.hexdigest()


def safe_path(name: str) -> str:
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError("Invalid relative path")
    p = PurePosixPath(name)
    if (p.is_absolute() or str(p) != name or any(x.startswith(".") for x in p.parts)
            or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        raise ValueError(f"Unsafe relative path: {name!r}")
    return name


def record_valid(record: dict, maximum=MAX_ARCHIVE) -> None:
    if (not isinstance(record, dict) or type(record.get("bytes")) is not int
            or not 0 < record["bytes"] <= maximum
            or not re.fullmatch("[0-9a-f]{64}", record.get("sha256", ""))):
        raise ValueError("Invalid size/SHA-256 record")


def validate_manifest(manifest: dict) -> list[dict]:
    if (manifest.get("schema_version") != 1 or manifest.get("repository") != REPOSITORY
            or manifest.get("delivery_id") != DELIVERY or manifest.get("groups") != list(GROUPS)
            or manifest.get("raw_sources_included") is not False):
        raise ValueError("Wrong delivery identity")
    archives = manifest.get("archives")
    if not isinstance(archives, list) or len(archives) != len(ARCHIVES):
        raise ValueError("Exactly one four-video ZIP and one graphic ZIP are required")
    if {r.get("archive_name") for r in archives} != set(ARCHIVES):
        raise ValueError("Unexpected archive names")
    for r in archives:
        record_valid(r)
        parts = r.get("parts")
        if not isinstance(parts, list) or not 1 <= len(parts) <= 2048:
            raise ValueError("Invalid part count")
        for p in parts:
            record_valid(p, MAX_PART)
            if not re.fullmatch("[0-9a-f]{40}", p.get("blob_sha", "")):
                raise ValueError("Missing uploaded Git blob SHA")
        if sum(p["bytes"] for p in parts) != r["bytes"]:
            raise ValueError("Part sizes do not match archive size")
        inventory = r.get("files")
        if not isinstance(inventory, list) or not 1 <= len(inventory) <= 3000:
            raise ValueError("Invalid member inventory")
        paths = []
        group = ARCHIVES[r["archive_name"]]
        for f in inventory:
            record_valid(f)
            paths.append(safe_path(f["path"]))
            if group is not None:
                v = f.get("video", {})
                if (v.get("width") not in (720, 1080) or v.get("height") != v["width"] * 16 // 9
                        or not isinstance(v.get("duration"), (int, float))
                        or not math.isfinite(v["duration"]) or v["duration"] <= 0
                        or v.get("mirror") != (f["path"] != f"{group}.1.mp4")):
                    raise ValueError("Invalid expected video metadata or mirror policy")
            elif PurePosixPath(f["path"]).suffix.lower() not in {
                ".json", ".txt", ".md", ".srt", ".ass", ".csv", ".png", ".jpg", ".jpeg", ".webp", ".html", ".pdf"
            }:
                raise ValueError("Unexpected supporting file")
        if len(paths) != len(set(paths)) or sum(f["bytes"] for f in inventory) > MAX_ARCHIVE:
            raise ValueError("Duplicate members or oversized extracted archive")
        if group is not None and set(paths) != {f"{group}.{v}.mp4" for v in range(1, 5)}:
            raise ValueError("Each video ZIP must contain only its four named MP4 files")
    return archives


def check_file(path: Path, record: dict) -> None:
    if (path.is_symlink() or not path.is_file() or path.stat().st_size != record["bytes"]
            or sha256(path) != record["sha256"]):
        raise ValueError(f"Integrity mismatch: {path.name}")


def api(path: str, *, method="GET", payload=None, missing_ok=False):
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GitHub token missing")
    request = urllib.request.Request(
        API + path, method=method,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": DELIVERY})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read(16 * 1024**2))
    except urllib.error.HTTPError as e:
        if missing_ok and e.code == 404:
            return None
        raise RuntimeError(f"GitHub HTTP {e.code} for {path}") from e


def fetch_part(part: dict) -> bytes:
    r = api("/git/blobs/" + part["blob_sha"])
    if r.get("sha") != part["blob_sha"] or r.get("encoding") != "base64":
        raise ValueError("Unexpected blob response")
    b = base64.b64decode("".join(r["content"].split()), validate=True)
    if (len(b) != part["bytes"] or hashlib.sha256(b).hexdigest() != part["sha256"]
            or hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest() != part["blob_sha"]):
        raise ValueError("Git blob integrity check failed")
    return b


def verify_archive(path: Path, record: dict, extracted: Path) -> list[dict]:
    check_file(path, record)
    inventory = {f["path"]: f for f in record["files"]}
    checks = []
    with ZipFile(path) as z:
        members = z.infolist()
        if len(members) != len(inventory):
            raise ValueError("ZIP must contain exactly the listed files, without directory entries")
        seen = set()
        for info in members:
            name = safe_path(info.filename)
            mode = info.external_attr >> 16
            if (name in seen or name not in inventory or info.is_dir() or info.flag_bits & 1
                    or stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                    or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or info.file_size != inventory[name]["bytes"]):
                raise ValueError("ZIP member does not match inventory")
            seen.add(name)
        extracted.mkdir(parents=True, exist_ok=False)
        for info in members:
            target = extracted / info.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            record = inventory[info.filename]
            check_file(target, record)
            if "video" in record:
                p = json.loads(subprocess.check_output([
                    "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(target)
                ], text=True))
                video = [s for s in p["streams"] if s["codec_type"] == "video"]
                audio = [s for s in p["streams"] if s["codec_type"] == "audio"]
                v = record["video"]
                duration = float(p["format"]["duration"])
                if (len(video) != 1 or len(audio) != 1 or audio[0]["codec_name"] != "aac"
                        or (video[0]["width"], video[0]["height"]) != (v["width"], v["height"])
                        or not math.isfinite(duration) or abs(duration - v["duration"]) > 0.1):
                    raise ValueError(f"Video metadata mismatch: {info.filename}")
                subprocess.run([
                    "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(target),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"
                ], check=True)
                checks.append({"file": info.filename, "duration": duration, "decode_passed": True})
    return checks


def recover(manifest: dict, output: Path, local_dir: Path | None) -> list[dict]:
    archives = validate_manifest(manifest)
    if output.exists():
        raise ValueError("Verification output directory must be new")
    output.parent.mkdir(parents=True, exist_ok=True)
    all_checks = []
    with tempfile.TemporaryDirectory(prefix=DELIVERY + "-", dir=output.parent) as tmp:
        staged = Path(tmp)
        for r in archives:
            target = staged / r["archive_name"]
            if local_dir:
                shutil.copyfile(local_dir / r["archive_name"], target)
            else:
                # map retains input order; only four parts are in flight.
                with target.open("xb") as f, ThreadPoolExecutor(max_workers=4) as pool:
                    for b in pool.map(fetch_part, r["parts"]):
                        f.write(b)
            checks = verify_archive(target, r, staged / "files" / target.stem)
            all_checks.extend(checks)
            print(f"Verified {r['archive_name']}: {len(r['files'])} files", flush=True)
        if len(all_checks) != 4:
            raise ValueError("Four complete video decodes are required")
        (staged / "verification.json").write_text(json.dumps(all_checks, indent=2) + "\n")
        staged.rename(output)
    return all_checks


def asset_ready(asset: dict, record: dict) -> dict:
    for attempt in range(6):
        a = api(f"/releases/assets/{asset['id']}")
        if (a.get("name") != record["archive_name"] or a.get("size") != record["bytes"]
                or a.get("state") != "uploaded"):
            raise ValueError("Remote asset differs from local delivery")
        if a.get("digest") == "sha256:" + record["sha256"]:
            return a
        if a.get("digest") is not None:
            raise ValueError("Remote asset digest mismatch")
        if attempt < 5:
            time.sleep(2)
    raise RuntimeError("Remote asset digest still unavailable; keep draft")


def publish(manifest: dict, directory: Path) -> str:
    archives = [r for r in validate_manifest(manifest) if r["archive_name"] == "26-graphics.zip"]
    target = os.environ.get("GITHUB_SHA", "")
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REF") != "refs/heads/" + BRANCH
            or os.environ.get("GITHUB_EVENT_NAME") != "push"
            or not re.fullmatch("[0-9a-f]{40}", target)):
        raise ValueError("Publication requires the dedicated repository, push branch, and commit")
    if api("").get("private") is not True:
        raise ValueError("Publication is authorized only for the existing private repository")
    mh = hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                                   separators=(",", ":")).encode()).hexdigest()
    marker = f"<!-- {DELIVERY} manifest-sha256={mh} target={target} -->"
    release = api(f"/releases/tags/{TAG}", missing_ok=True)
    if release is None:
        found = []
        for page in range(1, 21):
            items = api(f"/releases?per_page=100&page={page}")
            found.extend(x for x in items if x.get("tag_name") == TAG)
            if len(items) < 100:
                break
        if len(found) > 1:
            raise ValueError("Multiple releases use this tag")
        release = found[0] if found else None
    if release is None:
        if api(f"/git/ref/tags/{TAG}", missing_ok=True):
            raise ValueError("Existing tag will not be overwritten")
        body = manifest.get("release_notes", "").strip()
        if not body:
            raise ValueError("Release notes missing")
        release = api("/releases", method="POST", payload={
            "tag_name": TAG, "target_commitish": target, "name": TITLE,
            "body": body + "\n\n" + marker, "draft": True, "prerelease": False, "make_latest": "false"
        })

    def check_release(r):
        if (r.get("tag_name") != TAG or r.get("name") != TITLE
                or r.get("target_commitish") != target or marker not in r.get("body", "")
                or r.get("prerelease") is not False):
            raise ValueError("Release does not belong to this exact delivery; nothing overwritten")

    check_release(release)
    expected = {r["archive_name"]: r for r in archives}
    names = [x["name"] for x in release.get("assets", [])]
    if len(names) != len(set(names)) or not set(names) <= set(expected):
        raise ValueError("Unexpected or duplicate assets in release")
    for a in release.get("assets", []):
        asset_ready(a, expected[a["name"]])
    if release.get("draft") is True:
        for record in archives:
            check_file(directory / record["archive_name"], record)
            if record["archive_name"] not in names:
                subprocess.run([
                    "gh", "release", "upload", TAG, str(directory / record["archive_name"]),
                    "--repo", REPOSITORY
                ], check=True)
        release = api(f"/releases/{release['id']}")
        check_release(release)
        if release.get("draft") is not True or {x["name"] for x in release["assets"]} != set(expected):
            raise ValueError("Draft asset set is incomplete")
        for a in release["assets"]:
            asset_ready(a, expected[a["name"]])
        release = api(f"/releases/{release['id']}", method="PATCH",
                      payload={"draft": False, "make_latest": "false"})
    if release.get("draft") is not False or {x["name"] for x in release["assets"]} != set(expected):
        raise ValueError("Release not published with exact asset set")
    return f"https://github.com/{REPOSITORY}/releases/tag/{TAG}"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--local-dir", type=Path, help="Verify local ZIPs rather than fetching blobs")
    p.add_argument("--verify-only", action="store_true")
    a = p.parse_args()
    m = json.loads(a.manifest.read_text())
    checks = recover(m, a.output_dir.resolve(), a.local_dir)
    print(json.dumps({"complete_video_decodes": len(checks), "archives_verified": 2}))
    if not a.verify_only:
        target = os.environ.get("GITHUB_SHA", "")
        if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
                or os.environ.get("GITHUB_REF") != "refs/heads/" + BRANCH
                or os.environ.get("GITHUB_EVENT_NAME") != "push"
                or not re.fullmatch("[0-9a-f]{40}", target)
                or api("").get("private") is not True):
            raise ValueError("Requires this private repository, dedicated push branch, and commit")
        from publish_release import publish as publish_videos
        video_url = publish_videos(
            a.output_dir.resolve() / "files" / "26", REPOSITORY,
            int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
            target, 26)
        video_tag = video_url.rsplit('/', 1)[-1]
        video_release = api('/releases/tags/' + video_tag)
        video_record = next(r for r in validate_manifest(m) if r['archive_name'] == '26.zip')
        if (video_release.get('target_commitish') != target
                or video_release.get('draft') is not False
                or len(video_release.get('assets', [])) != 1):
            raise ValueError('Unexpected newly created video release')
        asset_ready(video_release['assets'][0], video_record)
        video_notes = (
            '第26组四版完整视频。原素材50.7秒，原速版紧剪至40秒，删去重复表达和多余停顿。'
            '其余三版按固定workflow使用办公室0.88倍、书房0.93倍、绿植0.96倍，并镜像人物。\n\n'
            '唯一附件26.zip内仅含26.1.mp4、26.2.mp4、26.3.mp4、26.4.mp4。'
            '查询意图段使用用户提供的Peec原图，人物与字幕移至上方，截图保持正向；'
            '词数数据使用已核对的重绘卡片。2词64.6%的口播已由用户确认。\n\n'
            '完整解码、尺寸、时长和SHA-256检查通过；最终音轨与对应剪辑版一致。'
            '已抽帧目检，不代表连续人工播放验收。\n\n'
            '原研究：\nhttps://peec.ai/blog/ai-overviews-is-the-most-undertracked-ai-search-500-000-prompts-show-why\n\n'
            '研究样本偏商业查询；AI Overview出现比例不等于品牌引用率。\n\n'
            f'[11页图文、文案与引用资料](https://github.com/{REPOSITORY}/releases/tag/{TAG})\n'
        )
        api(f"/releases/{video_release['id']}", method='PATCH', payload={
            'name': '第26组 · 四版紧剪视频与引用截图', 'body': video_notes})
        print(video_url, flush=True)
        print(publish(m, a.output_dir.resolve()), flush=True)


if __name__ == "__main__":
    main()
