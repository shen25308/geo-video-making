#!/usr/bin/env python3
"""Recover the exact group 20 delivery from private, uncommitted Git blobs."""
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
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

REPOSITORY = "shen25308/geo-video-making"
MAX_BYTES = 2 * 1024**3 - 1
MAX_PART = 4 * 1024**2
VIDEO_NAMES = {f"20.{index}.mp4" for index in range(1, 5)}
GRAPHIC_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".txt", ".md", ".json", ".csv", ".pdf", ".html", ".srt"}


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024**2), b""):
            result.update(chunk)
    return result.hexdigest()


def safe_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("Invalid relative file name")
    path = PurePosixPath(value)
    if (path.is_absolute() or str(path) != value
            or any(part.startswith(".") for part in path.parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError(f"Unsafe relative file name: {value!r}")
    return path


def check_record(record: dict, maximum: int) -> None:
    if (type(record.get("bytes")) is not int or not 0 < record["bytes"] <= maximum
            or not re.fullmatch(r"[0-9a-f]{64}", record.get("sha256", ""))):
        raise ValueError("Invalid size or SHA-256 in manifest")


def validate_manifest(manifest: dict) -> dict:
    if (manifest.get("schema_version") != 1 or manifest.get("repository") != REPOSITORY
            or manifest.get("batch_number") != 20 or manifest.get("raw_sources_included") is not False
            or manifest.get("kind") not in {"video", "graphics"}):
        raise ValueError("Manifest does not identify the authorized group 20 delivery")
    archive_name = safe_path(manifest["archive_name"])
    if len(archive_name.parts) != 1 or archive_name.suffix != ".zip":
        raise ValueError("Archive name must be one ZIP filename")
    if manifest["kind"] == "video" and str(archive_name) != "20.zip":
        raise ValueError("The video archive must be 20.zip")
    if manifest["kind"] == "graphics" and str(archive_name) != "20-xiaohongshu.zip":
        raise ValueError("The graphics archive must be 20-xiaohongshu.zip")
    check_record(manifest, MAX_BYTES)
    parts = manifest.get("parts", [])
    if not isinstance(parts, list) or not 0 < len(parts) <= 512:
        raise ValueError("Invalid archive parts")
    for part in parts:
        check_record(part, MAX_PART)
        if not re.fullmatch(r"[0-9a-f]{40}", part.get("blob_sha", "")):
            raise ValueError("Invalid Git blob SHA")
    if sum(part["bytes"] for part in parts) != manifest["bytes"]:
        raise ValueError("Archive parts have an incorrect total size")
    files = manifest.get("files", [])
    if not isinstance(files, list) or not 0 < len(files) <= 1500:
        raise ValueError("Invalid file inventory")
    inventory = {}
    for record in files:
        path = safe_path(record["path"])
        check_record(record, MAX_BYTES)
        if str(path) in inventory:
            raise ValueError("Duplicate inventory path")
        if manifest["kind"] == "video":
            if str(path) not in VIDEO_NAMES:
                raise ValueError("The video ZIP may contain only 20.1.mp4 through 20.4.mp4")
        elif path.suffix.lower() not in GRAPHIC_SUFFIXES:
            raise ValueError("Unsupported graphics delivery file")
        inventory[str(path)] = record
    if manifest["kind"] == "video" and set(inventory) != VIDEO_NAMES:
        raise ValueError("All four numbered videos are required")
    if sum(record["bytes"] for record in files) > MAX_BYTES:
        raise ValueError("Extracted files exceed the size limit")
    for name in inventory:
        if any(str(parent) in inventory for parent in PurePosixPath(name).parents):
            raise ValueError("A file is also used as a parent directory")
    return inventory


def check_file(path: Path, record: dict) -> None:
    if path.stat().st_size != record["bytes"] or digest(path) != record["sha256"]:
        raise ValueError(f"Size or SHA-256 mismatch: {path.name}")


def fetch_blob(part: dict, token: str) -> bytes:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPOSITORY}/git/blobs/{part['blob_sha']}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "group-20-delivery"})
    with urllib.request.urlopen(request, timeout=90) as response:
        payload = json.loads(response.read(8 * 1024**2))
    if payload.get("sha") != part["blob_sha"] or payload.get("encoding") != "base64":
        raise ValueError("Unexpected GitHub blob response")
    data = base64.b64decode("".join(payload["content"].split()), validate=True)
    if (len(data) != part["bytes"] or hashlib.sha256(data).hexdigest() != part["sha256"]
            or hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != part["blob_sha"]):
        raise ValueError("Downloaded blob failed size, SHA-256 or Git object hash verification")
    return data


def extract_verified(archive_path: Path, output: Path, inventory: dict) -> None:
    with ZipFile(archive_path) as archive:
        members = archive.infolist()
        if len(members) > 4500:
            raise ValueError("Too many archive entries")
        actual, seen = set(), set()
        directories = {str(parent) for name in inventory for parent in PurePosixPath(name).parents if str(parent) != "."}
        for member in members:
            name = member.filename[:-1] if member.is_dir() else member.filename
            safe_path(name)
            mode = member.external_attr >> 16
            if (name in seen or member.flag_bits & 1 or stat.S_ISLNK(mode)
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                raise ValueError(f"Unsafe archive member: {name}")
            seen.add(name)
            if member.is_dir():
                if name not in directories or member.file_size != 0:
                    raise ValueError("Unlisted archive directory")
                continue
            if name not in inventory or stat.S_ISDIR(mode) or member.file_size != inventory[name]["bytes"]:
                raise ValueError(f"Unlisted archive member or incorrect size: {name}")
            actual.add(name)
        if actual != set(inventory):
            raise ValueError("Archive inventory does not match the manifest exactly")
        output.mkdir()
        for member in members:
            if member.is_dir():
                continue
            target = output.joinpath(*PurePosixPath(member.filename).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("xb") as destination:
                shutil.copyfileobj(source, destination)
            check_file(target, inventory[member.filename])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--local-archive", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    inventory = validate_manifest(manifest)
    output = args.output_dir.resolve()
    if output.exists():
        raise ValueError("The verification output directory must be new")
    if not args.local_archive:
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY:
            raise ValueError("Matching GITHUB_REPOSITORY and GITHUB_TOKEN are required")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="group-20-delivery-", dir=output.parent) as temporary:
        staged = Path(temporary)
        archive_path = staged / manifest["archive_name"]
        if args.local_archive:
            check_file(args.local_archive, manifest)
            shutil.copyfile(args.local_archive, archive_path)
        else:
            with archive_path.open("xb") as destination:
                for index, part in enumerate(manifest["parts"], 1):
                    destination.write(fetch_blob(part, token))
                    print(f"Verified private delivery blob {index}/{len(manifest['parts'])}", flush=True)
        check_file(archive_path, manifest)
        extract_verified(archive_path, staged / "files", inventory)
        staged.rename(output)
    print(f"Verified {len(inventory)} exact delivery files and archive SHA-256 {manifest['sha256']}")


if __name__ == "__main__":
    main()

