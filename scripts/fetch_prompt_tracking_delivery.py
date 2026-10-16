#!/usr/bin/env python3
"""Verify and recover the reviewed prompt-tracking delivery from GitHub blobs.

The tracked manifest contains hashes only. Media blobs are not added to a Git
tree; Actions recovers them into a fresh outputs directory and checks every file
before publishing a Release. --local-archive runs the same checks without GitHub.
"""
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
import subprocess
import tempfile
import urllib.request
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "shen25308/geo-video-making"
BATCH = "prompt-tracking-four-20261016-web-citations"
SUPPORTED_BATCHES = {"prompt-tracking-four-20261016", BATCH}
MAX_ARCHIVE_BYTES = 150 * 1024 * 1024
MAX_EXTRACTED_BYTES = 300 * 1024 * 1024
MAX_PART_BYTES = 4 * 1024 * 1024
MAX_FILES = 1500
SUFFIXES = {".png", ".jpg", ".jpeg", ".pdf", ".md", ".txt", ".json",
            ".mp4", ".srt", ".csv", ".html"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError(f"Invalid relative path: {value!r}")
    path = PurePosixPath(value)
    if (path.is_absolute() or str(path) != value
            or any(part in {".", ".."} or part.startswith(".") for part in path.parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError(f"Unsafe relative path: {value!r}")
    return path


def check_hash_record(record: dict, maximum: int, label: str) -> None:
    if (type(record.get("bytes")) is not int or not 0 < record["bytes"] <= maximum
            or not isinstance(record.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])):
        raise ValueError(f"Invalid byte count or SHA-256: {label}")


def validate_manifest(manifest: dict, require_blobs: bool = True) -> dict:
    if (manifest.get("schema_version") != 1 or manifest.get("repository") != REPOSITORY
            or manifest.get("batch") not in SUPPORTED_BATCHES or manifest.get("raw_sources_included") is not False):
        raise ValueError("Unexpected manifest version, repository, batch, or source policy")
    root = safe_path(manifest["archive_root"])
    if (len(root.parts) != 1 or str(root) in {"release-assets", "release-notes.md", manifest["batch"] + ".zip"}
            or manifest.get("archive_name") != manifest["batch"] + ".zip"):
        raise ValueError("Archive root must be one directory and archive name must match the batch")
    check_hash_record(manifest, MAX_ARCHIVE_BYTES, "archive")
    parts = manifest.get("parts", [])
    if not isinstance(parts, list) or not 0 < len(parts) <= 150:
        raise ValueError("Invalid part list")
    for index, part in enumerate(parts):
        check_hash_record(part, MAX_PART_BYTES, f"part {index}")
        if require_blobs and not re.fullmatch(r"[0-9a-f]{40}", part.get("blob_sha", "")):
            raise ValueError(f"Missing or invalid Git blob SHA: part {index}")
    if sum(part["bytes"] for part in parts) != manifest["bytes"]:
        raise ValueError("Part sizes do not sum to the archive size")
    files = manifest.get("files", [])
    if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES:
        raise ValueError("Invalid delivery file list")
    inventory = {}
    for record in files:
        path = safe_path(record["path"])
        if path.suffix.lower() not in SUFFIXES or str(path) in inventory:
            raise ValueError(f"Unsupported or duplicate manifest path: {path}")
        check_hash_record(record, MAX_EXTRACTED_BYTES, str(path))
        inventory[str(path)] = record
    if sum(record["bytes"] for record in files) > MAX_EXTRACTED_BYTES:
        raise ValueError("Delivery exceeds extracted size limit")
    for path in inventory:
        if any(str(parent) in inventory for parent in PurePosixPath(path).parents if str(parent) != "."):
            raise ValueError("A file is also used as a directory")
    videos = manifest.get("videos", [])
    if not isinstance(videos, list) or len(videos) != 4:
        raise ValueError("Delivery must specify exactly four videos")
    video_paths, subtitles, video_names = set(), set(), set()
    for video in videos:
        path, subtitle = video.get("path"), video.get("subtitle")
        if (path not in inventory or subtitle not in inventory
                or PurePosixPath(path).suffix != ".mp4" or PurePosixPath(subtitle).suffix != ".srt"):
            raise ValueError("Each video needs a listed MP4 and SRT")
        video_paths.add(path)
        subtitles.add(subtitle)
        video_names.add(PurePosixPath(path).name)
    if len(video_paths) != 4 or len(subtitles) != 4 or len(video_names) != 4:
        raise ValueError("Videos, subtitles, and Release asset basenames must be unique")
    if {path for path in inventory if path.lower().endswith(".mp4")} != video_paths:
        raise ValueError("Unlisted or extra MP4 in the inventory")
    graphic_sets = manifest.get("graphic_sets", [])
    if not isinstance(graphic_sets, list) or len(graphic_sets) != 4:
        raise ValueError("Delivery must specify four graphic sets")
    if {entry.get("id") for entry in graphic_sets} != {"A", "B", "C", "D"}:
        raise ValueError("Graphic set IDs must be A, B, C, D")
    image_paths = []
    for graphic in graphic_sets:
        images = graphic.get("images", [])
        if len(images) != 4 or any(path not in inventory or not path.endswith(".png") for path in images):
            raise ValueError("Each graphic set must list four PNGs")
        image_paths.extend(images)
        copy = graphic.get("copy", {})
        if set(copy) != {"title", "body", "pinned_comment", "sources"}:
            raise ValueError("Each graphic set needs separate title, body, comment, and sources")
        if (len(set(copy.values())) != 4
                or any(path not in inventory or PurePosixPath(path).suffix not in {".txt", ".md"}
                       for path in copy.values())):
            raise ValueError("Graphic copy paths must identify four listed text files")
    if len(set(image_paths)) != 16:
        raise ValueError("The sixteen carousel PNGs must be distinct")
    report = manifest.get("summary_report")
    if report not in inventory or not report.endswith(".json"):
        raise ValueError("A listed JSON summary report is required")
    if not isinstance(manifest.get("release_notes"), str) or not manifest["release_notes"].strip():
        raise ValueError("Release notes are required")
    return inventory


def check_file(path: Path, record: dict) -> None:
    if path.stat().st_size != record["bytes"] or sha256_file(path) != record["sha256"]:
        raise ValueError(f"Size or SHA-256 mismatch: {path.name}")


def fetch_blob(part: dict, token: str) -> bytes:
    blob_sha = part["blob_sha"]
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPOSITORY}/git/blobs/{blob_sha}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": BATCH})
    with urllib.request.urlopen(request, timeout=90) as response:
        payload = json.loads(response.read(8 * 1024 * 1024))
    if payload.get("sha") != blob_sha or payload.get("encoding") != "base64":
        raise ValueError("Unexpected GitHub blob response")
    data = base64.b64decode("".join(payload["content"].split()), validate=True)
    if len(data) != part["bytes"] or hashlib.sha256(data).hexdigest() != part["sha256"]:
        raise ValueError("Downloaded delivery part failed its size or SHA-256 check")
    if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != blob_sha:
        raise ValueError("Git blob object hash mismatch")
    return data


def checked_members(archive: ZipFile, manifest: dict, inventory: dict) -> list:
    root = manifest["archive_root"]
    allowed_directories = {root}
    for path in inventory:
        allowed_directories.update(f"{root}/{parent}" for parent in PurePosixPath(path).parents if str(parent) != ".")
    seen, actual = set(), set()
    members = archive.infolist()
    if len(members) > MAX_FILES * 3:
        raise ValueError("Too many ZIP entries")
    for member in members:
        name = member.filename[:-1] if member.is_dir() else member.filename
        path = safe_path(name)
        mode = member.external_attr >> 16
        if (name in seen or member.flag_bits & 1 or stat.S_ISLNK(mode)
                or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
            raise ValueError(f"Unsafe ZIP entry: {name}")
        seen.add(name)
        if member.is_dir():
            if name not in allowed_directories or member.file_size != 0:
                raise ValueError(f"Unexpected ZIP directory: {name}")
            continue
        if stat.S_ISDIR(mode) or len(path.parts) < 2 or path.parts[0] != root:
            raise ValueError(f"Invalid archive root or file mode: {name}")
        relative = "/".join(path.parts[1:])
        if relative not in inventory or member.file_size != inventory[relative]["bytes"]:
            raise ValueError(f"Unlisted ZIP file or size mismatch: {name}")
        actual.add(relative)
    if actual != set(inventory):
        raise ValueError("ZIP file list does not exactly match the manifest")
    return members


def extract_verified(archive_path: Path, staged: Path, manifest: dict, inventory: dict) -> Path:
    with ZipFile(archive_path) as archive:
        members = checked_members(archive, manifest, inventory)
        for member in members:
            target = staged.joinpath(*PurePosixPath(member.filename).parts)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("xb") as destination:
                shutil.copyfileobj(source, destination)
    folder = staged / manifest["archive_root"]
    for path, record in inventory.items():
        check_file(folder / path, record)
    return folder


def validate_media(folder: Path, manifest: dict) -> dict:
    from PIL import Image

    report = json.loads((folder / manifest["summary_report"]).read_text(encoding="utf-8"))
    if report.get("status") != "completed":
        raise ValueError("The production summary report is not completed")
    videos = []
    for video in manifest["videos"]:
        path = folder / video["path"]
        probe = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            text=True, timeout=60))
        video_streams = [stream for stream in probe["streams"] if stream["codec_type"] == "video"]
        audio_streams = [stream for stream in probe["streams"] if stream["codec_type"] == "audio"]
        if len(video_streams) != 1 or len(audio_streams) != 1 or float(probe["format"]["duration"]) <= 0:
            raise ValueError(f"Expected one video stream and original-audio stream: {video['path']}")
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-i", str(path),
                        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                       check=True, timeout=300)
        subtitle = (folder / video["subtitle"]).read_text(encoding="utf-8-sig")
        if not re.search(r"\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}", subtitle):
            raise ValueError(f"No valid timecoded subtitles: {video['subtitle']}")
        stream = video_streams[0]
        videos.append({"path": video["path"], "duration": float(probe["format"]["duration"]),
                       "dimensions": [stream["width"], stream["height"]], "full_decode_passed": True,
                       "sha256": sha256_file(path)})
        print(f"Fully decoded {video['path']}", flush=True)
    images = []
    for graphic in manifest["graphic_sets"]:
        for path in graphic["images"]:
            with Image.open(folder / path) as picture:
                if picture.format != "PNG" or picture.size != (1080, 1440):
                    raise ValueError(f"Carousel image must be a 1080 x 1440 PNG: {path}")
                picture.load()
            images.append(path)
        for path in graphic["copy"].values():
            if not (folder / path).read_text(encoding="utf-8").strip():
                raise ValueError(f"Empty publishing copy: {path}")
    return {"status": "passed", "archive_sha256": manifest["sha256"],
            "files_verified": len(manifest["files"]), "videos": videos,
            "carousel_images": images, "carousel_dimensions": [1080, 1440],
            "visual_acceptance": "Technical validation only; visual review is recorded in the production report."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "deliveries" / (BATCH + ".json"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs" / (BATCH + "-verified"))
    parser.add_argument("--local-archive", type=Path, help="Verify an existing local ZIP without GitHub access")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    inventory = validate_manifest(manifest, require_blobs=args.local_archive is None)
    output = args.output_dir.resolve()
    if output.exists():
        raise ValueError("Output directory must be new")
    if args.local_archive is None:
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY:
            raise ValueError("The matching GITHUB_REPOSITORY and GITHUB_TOKEN are required")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=BATCH + "-", dir=output.parent) as temporary:
        staged = Path(temporary)
        archive_path = staged / manifest["archive_name"]
        if args.local_archive:
            check_file(args.local_archive, manifest)
            shutil.copyfile(args.local_archive, archive_path)
        else:
            with archive_path.open("xb") as archive_file:
                for index, part in enumerate(manifest["parts"], 1):
                    archive_file.write(fetch_blob(part, token))
                    print(f"Recovered part {index}/{len(manifest['parts'])}", flush=True)
        check_file(archive_path, manifest)
        folder = extract_verified(archive_path, staged, manifest, inventory)
        checks = validate_media(folder, manifest)
        assets = staged / "release-assets"
        assets.mkdir()
        shutil.copyfile(archive_path, assets / archive_path.name)
        for video in manifest["videos"]:
            shutil.copyfile(folder / video["path"], assets / PurePosixPath(video["path"]).name)
        (assets / "delivery-validation.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (assets / "SHA256SUMS.txt").write_text("".join(f"{sha256_file(path)}  {path.name}\n" for path in sorted(assets.iterdir())), encoding="utf-8")
        (staged / "release-notes.md").write_text(manifest["release_notes"], encoding="utf-8")
        staged.rename(output)
    print(f"Verified all four videos and sixteen carousel images: {output}", flush=True)


if __name__ == "__main__":
    main()
