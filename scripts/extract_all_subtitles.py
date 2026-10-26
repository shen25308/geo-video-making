#!/usr/bin/env python3
"""Read five historical GitHub Release ZIPs and export only subtitle files.

All GitHub requests are GET. Downloads are temporary and sequential. Original
archive paths, subtitle bytes, and historical version directories are retained.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

REPOSITORY = "shen25308/geo-video-making"
TAG = "folder-backup-20261006"
API = "https://api.github.com/repos/" + REPOSITORY
EXPECTED = {
    "01-original-workflow.zip": (447608295, "319e5604bd333592a9dd38d5104485a5fb2d30c637e76a9150f6277ed63a9f86"),
    "02-video-two.zip": (142625255, "fe04ae810dc88665e7821f8f83e158ca68cee1916af9de245568cbb51ca91f8b"),
    "03-video-three.zip": (263975213, "3ac415384c8d9bf439d88200700231c0ed76bc40ee2abe04a3a3100c75b9a59a"),
    "04-video-four.zip": (195433653, "19ac1e1ca362c124fe18ce671997a13cc46da43466318a767b67cff9f2e9cc56"),
    "05-video-five.zip": (232985181, "77f88ca47973f5613b67fa6ae7771015c85f53cb64faab9ad46e7731aff13506"),
}
MAX_DOWNLOAD = 2 * 1024**3
MAX_SUBTITLE = 32 * 1024**2
MAX_OUTPUT = 256 * 1024**2
MAX_NESTED = 1024**3
MAX_DEPTH = 5
MAX_MEMBERS = 100000
MAX_NESTED_TOTAL = 4 * 1024**3
SUBTITLE_EXTENSIONS = {".srt", ".vtt", ".ass", ".ssa"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not (
            host in {"api.github.com", "github.com"}
            or host.endswith(".githubusercontent.com")
            or host.endswith(".blob.core.windows.net")
        ):
            raise RuntimeError("Unexpected download redirect destination")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if host != urllib.parse.urlsplit(req.full_url).hostname:
            redirected.remove_header("Authorization")
        return redirected


OPENER = urllib.request.build_opener(SafeRedirect())


def request(path: str, binary=False):
    if not path.startswith("/") or ".." in path:
        raise ValueError("Invalid API path")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GitHub token is unavailable")
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/octet-stream" if binary else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "subtitle-archive-read-only",
    }, method="GET")
    return OPENER.open(req, timeout=120)


def api(path):
    with request(path) as response:
        body = response.read(16 * 1024**2 + 1)
    if len(body) > 16 * 1024**2:
        raise RuntimeError("Metadata response too large")
    return json.loads(body)


def download(asset, target):
    expected_size, expected_sha = EXPECTED[asset["name"]]
    if asset["size"] != expected_size:
        raise ValueError("Release asset size changed since verified inventory")
    for attempt in range(3):
        try:
            digest = hashlib.sha256()
            size = 0
            with request(f"/releases/assets/{int(asset['id'])}", binary=True) as source, target.open("wb") as dest:
                while block := source.read(1024**2):
                    size += len(block)
                    if size > expected_size or size > MAX_DOWNLOAD:
                        raise ValueError("Download exceeded expected size")
                    digest.update(block)
                    dest.write(block)
            if size != expected_size or digest.hexdigest() != expected_sha:
                raise ValueError("Downloaded archive failed inventory SHA-256 or size check")
            return {"bytes": size, "sha256": digest.hexdigest()}
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def safe_member(name):
    if not name or "\\" in name or "\x00" in name or any(ord(c) < 32 for c in name):
        raise ValueError("Unsafe ZIP member name")
    path = PurePosixPath(name)
    parts = name.rstrip("/").split("/")
    if path.is_absolute() or any(p in {"", ".", ".."} or ":" in p for p in parts):
        raise ValueError("Unsafe ZIP member path")
    return PurePosixPath(*parts)


def candidate_kind(path):
    suffix = path.suffix.lower()
    stem = path.stem.lower()
    if suffix in SUBTITLE_EXTENSIONS:
        return "subtitle"
    # Deliberately exclude publishing copy, instructions, titles, and comments.
    if any(word in stem for word in ("说明", "readme", "发布", "置顶", "标题", "正文")):
        return None
    if suffix in {".txt", ".md"} and (
        stem in {"文稿", "完整识别原稿", "识别原稿", "字幕", "转写", "transcript", "captions", "subtitles"}
        or re.search(r"(?:^|[-_. ])(?:transcript|captions|subtitles)(?:$|[-_. ])", stem)
    ):
        return "transcript"
    if suffix == ".json" and (
        stem in {"识别原始结果", "字幕", "转写", "asr", "transcript", "captions", "subtitles", "segments"}
        or stem.endswith(".timing")
    ):
        return "subtitle_metadata"
    return None


def encoding_hint(data):
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            data.decode(encoding)
            return encoding
        except UnicodeError:
            pass
    return "undetected; original bytes retained"


def counterpart(path, videos):
    exact = [v for v in videos if PurePosixPath(v).parent == path.parent and PurePosixPath(v).stem == path.stem]
    if exact:
        return {"basis": "same_directory_and_stem", "paths": exact}
    nearby = [v for v in videos if PurePosixPath(v).parent == path.parent]
    return {"basis": "same_directory_candidates_only" if nearby else "no_video_in_same_directory", "paths": nearby}


def extract_archive(archive, output, origin, chain, report, temp_root, budget, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("Nested archive depth limit reached")
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        while chunk := source.read(1024**2):
            digest.update(chunk)
    archive_record = {"origin": origin, "archive_chain": chain, "status": "inspecting", "bytes": archive.stat().st_size,
                      "sha256": digest.hexdigest(), "subtitles": [], "nested_archives": [], "errors": []}
    report["archives"].append(archive_record)
    before = len(report["files"])
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        if len(members) > MAX_MEMBERS:
            raise ValueError("Too many ZIP members")
        names = [m.filename for m in members]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP member names")
        valid = []
        for info in members:
            try:
                path = safe_member(info.filename)
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                    raise ValueError("ZIP member is a link or special file")
                if not info.is_dir():
                    valid.append((info, path))
            except ValueError as e:
                archive_record["errors"].append({"path": info.filename, "error": str(e)})
        videos = [str(p) for _, p in valid if p.suffix.lower() in VIDEO_EXTENSIONS]
        archive_record.update({"member_count": len(members), "video_members": videos, "video_members_not_extracted": len(videos)})
        for info, path in valid:
            kind = candidate_kind(path)
            nested = path.suffix.lower() == ".zip"
            if kind is None and not nested:
                continue
            try:
                if info.flag_bits & 1:
                    raise ValueError("Encrypted ZIP member")
                limit = MAX_NESTED if nested else MAX_SUBTITLE
                if info.file_size > limit:
                    raise ValueError("Selected member exceeds size limit")
                if nested:
                    budget["nested"] += info.file_size
                    if budget["nested"] > MAX_NESTED_TOTAL:
                        raise ValueError("Nested archive total limit reached")
                    with tempfile.TemporaryDirectory(prefix="nested-", dir=temp_root) as td:
                        nested_file = Path(td) / "archive.zip"
                        with z.open(info) as src, nested_file.open("wb") as dst:
                            copied = 0
                            while block := src.read(1024**2):
                                copied += len(block)
                                if copied > info.file_size or copied > MAX_NESTED:
                                    raise ValueError("Nested ZIP exceeded declared size")
                                dst.write(block)
                        if nested_file.stat().st_size != info.file_size:
                            raise ValueError("Nested ZIP size mismatch")
                        archive_record["nested_archives"].append(str(path))
                        extract_archive(nested_file, output / path / "__zip_contents__", origin,
                                        chain + [str(path)], report, temp_root, budget, depth + 1)
                else:
                    budget["output"] += info.file_size
                    if budget["output"] > MAX_OUTPUT:
                        raise ValueError("Subtitle output size limit reached")
                    with z.open(info) as src:
                        data = src.read(MAX_SUBTITLE + 1)
                    if len(data) != info.file_size or len(data) > MAX_SUBTITLE:
                        raise ValueError("Subtitle size mismatch")
                    target = output / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as destination:
                        destination.write(data)
                    record = {"origin": origin, "archive_chain": chain, "original_path": str(path),
                              "output_path": str(target.relative_to(report["output_root"])), "kind": kind,
                              "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                              "encoding": encoding_hint(data), "video_counterpart": counterpart(path, videos)}
                    report["files"].append(record)
                    archive_record["subtitles"].append(record["output_path"])
            except Exception as e:
                archive_record["errors"].append({"path": str(path), "error": type(e).__name__ + ": " + str(e)})
    archive_record["extracted_including_nested"] = len(report["files"]) - before
    archive_record["status"] = "partial_error" if archive_record["errors"] else ("extracted" if len(report["files"]) > before else "no_subtitles")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--temp-root", type=Path, default=Path(tempfile.gettempdir()))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "repository": REPOSITORY, "release_tag": TAG,
              "output_root": str(output), "scope": "Five original folder backup ZIPs only",
              "originals_modified": False, "video_files_extracted": False,
              "historical_paths_preserved": True, "assets": [], "archives": [], "files": [], "errors": []}
    try:
        release = api("/releases/tags/" + TAG)
        report["release_url"] = release["html_url"]
        assets = []
        page = 1
        while True:
            batch = api(f"/releases/{int(release['id'])}/assets?per_page=100&page={page}")
            assets.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        matches = {name: [a for a in assets if a["name"] == name] for name in EXPECTED}
        if any(len(v) != 1 for v in matches.values()):
            raise ValueError("Missing or duplicate expected archive assets")
        for name in EXPECTED:
            asset = matches[name][0]
            origin = {"kind": "release_asset", "release_id": release["id"], "release_tag": TAG,
                      "asset_id": asset["id"], "asset_name": name, "url": asset["browser_download_url"]}
            status = {**origin, "status": "downloading"}
            report["assets"].append(status)
            before = len(report["files"])
            try:
                with tempfile.TemporaryDirectory(prefix="subtitle-archive-", dir=args.temp_root) as td:
                    archive = Path(td) / "source.zip"
                    status.update(download(asset, archive))
                    extract_archive(archive, output / "releases" / TAG / name, origin, [name], report,
                                    Path(td), {"nested": 0, "output": sum(f["bytes"] for f in report["files"])})
                status["status"] = "processed"
                status["extracted_files"] = len(report["files"]) - before
                print(f"Processed {name}: {status['extracted_files']} subtitle/transcript files", flush=True)
            except Exception as e:
                status["status"] = "error"
                status["error"] = type(e).__name__ + ": " + str(e)
                report["errors"].append({"asset_name": name, "error": status["error"]})
    except Exception as e:
        report["errors"].append({"error": type(e).__name__ + ": " + str(e)})
    report["summary"] = {"assets": len(report["assets"]), "archives": len(report["archives"]),
                         "files": len(report["files"]), "bytes": sum(f["bytes"] for f in report["files"]),
                         "archive_errors": sum(len(a["errors"]) for a in report["archives"]),
                         "errors": len(report["errors"])}
    report.pop("output_root")
    (output / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "README.txt").write_text(
        "Historical subtitles extracted from five folder-backup-20261006 archives.\n"
        "Original archive paths and bytes are preserved. No video files were extracted.\n"
        "Use manifest.json for provenance, SHA-256 and video-name matches.\n"
        "Same-directory candidates do not prove timeline alignment. Preview and full versions retain their original folders.\n",
        encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False), flush=True)
    return 1 if report["errors"] or report["summary"]["archive_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
