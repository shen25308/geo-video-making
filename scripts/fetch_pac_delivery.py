#!/usr/bin/env python3
"""Recover the exact reviewed PAC delivery ZIP from private repository blobs."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import urllib.request
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_ROOT = "four-videos-delivery-20261016"
EXPECTED_VIDEOS = {"01-original.mp4", "02-office-1.06x.mp4",
                   "03-study-0.96x.mp4", "04-plants-1.12x.mp4"}
MAX_ARCHIVE_BYTES = 150 * 1024 * 1024
MAX_EXTRACTED_BYTES = 200 * 1024 * 1024


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_size_hash(data: bytes, expected: dict, label: str) -> None:
    if len(data) != expected["bytes"] or sha256(data) != expected["sha256"]:
        raise ValueError(f"Size or SHA-256 mismatch: {label}")


def archive_root_name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value):
        raise ValueError("Archive root must be a single safe directory name")
    return value


def safe_members(archive: ZipFile, archive_root: str = ARCHIVE_ROOT) -> list:
    archive_root_name(archive_root)
    members = archive.infolist()
    names = set()
    total = 0
    for member in members:
        path = PurePosixPath(member.filename)
        mode = member.external_attr >> 16
        if ("\\" in member.filename or path.is_absolute() or ".." in path.parts
                or member.filename in names or member.flag_bits & 1
                or stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR))):
            raise ValueError(f"Unsafe ZIP entry: {member.filename}")
        names.add(member.filename)
        if member.is_dir():
            if path.parts != (archive_root,):
                raise ValueError(f"Unexpected ZIP directory: {member.filename}")
            continue
        if (len(path.parts) != 2 or path.parts[0] != archive_root
                or path.suffix not in {".mp4", ".srt", ".json", ".txt"}):
            raise ValueError(f"Unexpected ZIP entry: {member.filename}")
        total += member.file_size
        if total > MAX_EXTRACTED_BYTES:
            raise ValueError("ZIP exceeds the delivery extraction size limit")
    actual = {PurePosixPath(name).name for name in names if name.endswith(".mp4")}
    if actual != EXPECTED_VIDEOS:
        raise ValueError("ZIP does not contain exactly the four expected MP4s")
    required = {f"{archive_root}/{name}" for name in ("report.json", "technical-checks.json", "source.srt")}
    required.update(f"{archive_root}/{Path(name).stem}.srt" for name in EXPECTED_VIDEOS)
    if not required <= names:
        raise ValueError("ZIP is missing its delivery reports or subtitles")
    return members


def fetch_blob(repository: str, part: dict, token: str) -> bytes:
    blob_sha = part["blob_sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", blob_sha):
        raise ValueError("Invalid Git blob SHA")
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repository}/git/blobs/{blob_sha}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "pac-video-delivery"})
    with urllib.request.urlopen(request, timeout=90) as response:
        payload = json.loads(response.read(10 * 1024 * 1024))
    if payload.get("encoding") != "base64" or payload.get("sha") != blob_sha:
        raise ValueError("Unexpected GitHub blob response")
    data = base64.b64decode("".join(payload["content"].split()), validate=True)
    check_size_hash(data, part, blob_sha)
    git_sha = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    if git_sha != blob_sha:
        raise ValueError("Git blob object hash mismatch")
    return data


def validate_reports(folder: Path) -> None:
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    checks = json.loads((folder / "technical-checks.json").read_text(encoding="utf-8"))
    if report.get("status") != "completed" or checks.get("status") != "passed":
        raise ValueError("Delivery reports do not indicate successful completion")
    versions = checks["versions"]
    if len(versions) != 4 or {v["version"] + ".mp4" for v in versions} != EXPECTED_VIDEOS:
        raise ValueError("Technical report does not match the four expected versions")
    for version in versions:
        file = folder / (version["version"] + ".mp4")
        if file.stat().st_size != version["bytes"] or not version.get("full_decode_passed"):
            raise ValueError(f"Technical report mismatch: {file.name}")
        if version.get("sha256") and sha256(file.read_bytes()) != version["sha256"]:
            raise ValueError(f"Video SHA-256 mismatch: {file.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "deliveries/pac-four-versions-20261016.json")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs/pac-delivery")
    parser.add_argument("--archive-root", type=archive_root_name, default=ARCHIVE_ROOT,
                        help="Expected single top-level ZIP directory; defaults to the original delivery")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("GITHUB_TOKEN and GITHUB_REPOSITORY are required")
    if manifest["repository"] != repository or manifest.get("raw_sources_included") is not False:
        raise ValueError("Manifest repository or source inclusion policy mismatch")
    if not 0 < manifest["bytes"] <= MAX_ARCHIVE_BYTES or not manifest["parts"]:
        raise ValueError("Invalid archive size or empty parts list")
    if sum(part["bytes"] for part in manifest["parts"]) != manifest["bytes"]:
        raise ValueError("Manifest part sizes do not sum to the archive size")
    output = args.output_dir.resolve()
    if output.exists():
        raise ValueError("Output directory must be new")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish the output directory only after every byte and archive member passes.
    with tempfile.TemporaryDirectory(prefix="pac-delivery-", dir=output.parent) as temporary:
        staged = Path(temporary)
        archive_path = staged / f"{args.archive_root}.zip"
        digest = hashlib.sha256()
        with archive_path.open("xb") as archive_file:
            for index, part in enumerate(manifest["parts"], 1):
                data = fetch_blob(repository, part, token)
                archive_file.write(data)
                digest.update(data)
                print(f"Verified delivery part {index}/{len(manifest['parts'])}", flush=True)
        if archive_path.stat().st_size != manifest["bytes"] or digest.hexdigest() != manifest["sha256"]:
            raise ValueError("Combined ZIP size or SHA-256 mismatch")
        with ZipFile(archive_path) as archive:
            members = safe_members(archive, args.archive_root)
            for member in members:
                target = staged.joinpath(*PurePosixPath(member.filename).parts)
                if member.is_dir():
                    target.mkdir(exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, target.open("xb") as destination:
                    shutil.copyfileobj(source, destination)
        validate_reports(staged / args.archive_root)
        staged.rename(output)
    print(f"Recovered and verified all four existing videos: {output}", flush=True)


if __name__ == "__main__":
    main()
