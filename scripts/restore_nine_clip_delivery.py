#!/usr/bin/env python3
"""Restore the existing four-version ZIP from verified GitHub blobs.

Only reads the source repository. Does not create commits, releases or artifacts.
The destination must not exist; existing deliveries are never overwritten.
"""

import argparse
import base64
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen
from zipfile import ZipFile


SOURCE_REPOSITORY = "shen25308/geo-video-making"
EXPECTED_PACKAGE_SHA256 = "78082f588747a9d7b019c1e8c963207835e41779556a121b931c9ac2e9c886f1"


def download_archive(manifest, destination):
    token = os.environ.get("DELIVERY_TOKEN")
    if not token:
        raise ValueError("DELIVERY_TOKEN is required to read the private source repository")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if api_url != "https://api.github.com":
        raise ValueError("The source blobs are hosted on api.github.com")
    with destination.open("xb") as output:
        for index, chunk in enumerate(manifest["chunks"], 1):
            request = Request(
                f"{api_url}/repos/{SOURCE_REPOSITORY}/git/blobs/{chunk['uploaded_sha']}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            for attempt in range(4):
                try:
                    with urlopen(request, timeout=90) as response:
                        payload = json.load(response)
                    if payload.get("encoding") != "base64":
                        raise ValueError("Unexpected blob encoding")
                    encoded = "".join(payload["content"].split())
                    data = base64.b64decode(encoded, validate=True)
                    if len(data) != chunk["size"]:
                        raise ValueError("Blob size mismatch")
                    if hashlib.sha256(data).hexdigest() != chunk["sha256"]:
                        raise ValueError("Blob SHA-256 mismatch")
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(2 ** attempt)
            output.write(data)
            print(f"Verified source chunk {index}/{len(manifest['chunks'])}", flush=True)


def verify_and_extract(archive, manifest, destination):
    if destination.exists():
        raise FileExistsError(f"Destination already exists: {destination}")
    if archive.stat().st_size != manifest["package_size"]:
        raise ValueError("Source ZIP size mismatch")
    with archive.open("rb") as source:
        archive_hash = hashlib.file_digest(source, "sha256").hexdigest()
    if archive_hash != EXPECTED_PACKAGE_SHA256:
        raise ValueError("Source ZIP SHA-256 mismatch")
    with ZipFile(archive) as package:
        names = package.namelist()
        if names != manifest["members"]:
            raise ValueError("Source ZIP members differ from the reviewed manifest")
        for name in names:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or "\\" in name:
                raise ValueError("Unsafe source ZIP member")
        videos = [name for name in names if name.lower().endswith(".mp4")]
        if videos != manifest["videos"] or len(videos) != 4:
            raise ValueError("Source ZIP must contain the four expected complete MP4s")
        if package.testzip() is not None:
            raise ValueError("Source ZIP integrity check failed")
        destination.mkdir(parents=True)
        package.extractall(destination)
    print(f"Restored four source versions to {destination / 'delivery'}")
    print(f"Source ZIP SHA-256: {archive_hash}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--local-archive", type=Path, help="Verify a local ZIP instead of fetching GitHub blobs")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("--output-dir must be a new directory")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest["package_sha256"] != EXPECTED_PACKAGE_SHA256:
        parser.error("Manifest does not identify the reviewed source package")
    if args.local_archive:
        verify_and_extract(args.local_archive, manifest, args.output_dir)
        return
    with tempfile.TemporaryDirectory(prefix="geo-source-delivery-") as temporary:
        archive = Path(temporary) / "nine-clips-four-versions.zip"
        download_archive(manifest, archive)
        verify_and_extract(archive, manifest, args.output_dir)


if __name__ == "__main__":
    main()
