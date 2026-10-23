#!/usr/bin/env python3
"""Publish a verified final video/carousel bundle as GitHub Release assets.

Adapted from the four-video delivery workflow. Media stays outside the Git tree.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request
from zipfile import ZipFile


def verify(data, record):
    if len(data) != record["bytes"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise ValueError("Asset size or SHA-256 mismatch")


def safe_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise ValueError("Invalid flat asset filename")
    return name


def stage_bundle(manifest, package, folder):
    verify(package, manifest)
    records = manifest["assets"]
    names = [safe_name(manifest["package"])] + [safe_name(r["name"]) for r in records]
    if len(set(names + ["SHA256SUMS.txt"])) != len(names) + 1:
        raise ValueError("Duplicate asset filename")
    staged = {manifest["package"]: package}
    with ZipFile(io.BytesIO(package)) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Duplicate archive member")
        videos = {r["member"] for r in records if r["name"].endswith(".mp4")}
        if len(videos) != 4 or videos != {n for n in archive.namelist() if n.endswith(".mp4")}:
            raise ValueError("Expected exactly four finished videos")
        for record in records:
            info = archive.getinfo(record["member"])
            if info.file_size != record["bytes"] or info.file_size > 100_000_000:
                raise ValueError("Invalid archive member size")
            data = archive.read(record["member"])
            verify(data, record)
            staged[record["name"]] = data
    # No archive extraction: only validated flat names are written.
    folder.mkdir(parents=True, exist_ok=False)
    for name, data in staged.items():
        (folder / name).write_bytes(data)


def fetch_package(manifest):
    package = bytearray()
    repo = manifest["repository"]
    for part in manifest["parts"]:
        sha = part["blob_sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Invalid blob SHA")
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/git/blobs/{sha}",
            headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=90) as response:
            blob = json.load(response)
        if blob.get("encoding") != "base64":
            raise ValueError("Unexpected blob encoding")
        block = base64.b64decode(blob["content"])
        verify(block, part)
        package.extend(block)
    verify(package, manifest)
    return package


def gh(*args, check=True):
    result = subprocess.run(["gh", *args], text=True, capture_output=True, timeout=300)
    if check and result.returncode:
        raise RuntimeError(result.stderr)
    return result


def publish(manifest, folder):
    release = manifest["release"]
    repo, tag, target = manifest["repository"], release["tag"], os.environ["RELEASE_TARGET"]
    if release.get("publish") is not True or not re.fullmatch(r"[0-9a-f]{40}", target):
        raise ValueError("Publication is not authorized or target is invalid")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", tag):
        raise ValueError("Invalid release tag")
    records = [{"name": manifest["package"], "bytes": manifest["bytes"], "sha256": manifest["sha256"]}, *manifest["assets"]]
    files = []
    for record in records:
        path = folder / safe_name(record["name"])
        verify(path.read_bytes(), record)
        files.append(path)
    sums = folder / "SHA256SUMS.txt"
    sums.write_text("".join(f"{r['sha256']}  {r['name']}\n" for r in records), encoding="utf-8")
    files.append(sums)
    with tempfile.TemporaryDirectory(prefix="media-release-") as temp:
        temporary = Path(temp)
        notes = temporary / "notes.md"
        notes.write_text(release["notes"], encoding="utf-8")
        result = gh("release", "view", tag, "--repo", repo, "--json", "url,isDraft,assets", check=False)
        if result.returncode:
            if "not found" not in result.stderr.lower():
                raise RuntimeError(result.stderr)
            gh("release", "create", tag, "--repo", repo, "--target", target,
               "--draft", "--title", release["title"], "--notes-file", str(notes))
            is_draft = True
        else:
            is_draft = json.loads(result.stdout)["isDraft"]
        if is_draft:
            gh("release", "upload", tag, *map(str, files), "--repo", repo, "--clobber")
        downloaded = temporary / "downloaded"
        downloaded.mkdir()
        gh("release", "download", tag, "--repo", repo, "--dir", str(downloaded))
        expected = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        actual = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in downloaded.iterdir() if p.is_file()}
        if actual != expected:
            raise RuntimeError("Downloaded assets differ; Release will not be published")
        if is_draft:
            gh("release", "edit", tag, "--repo", repo, "--draft=false", "--latest=false")
        receipt = json.loads(gh("release", "view", tag, "--repo", repo, "--json", "url,isDraft,assets").stdout)
        receipt.update(verified_sha256=expected, raw_sources_included=False)
        (folder / "release-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
        print("RELEASE_RESULT=" + json.dumps(receipt, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    repo = manifest["repository"]
    if repo != os.environ["GITHUB_REPOSITORY"] or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        parser.error("Manifest repository mismatch")
    if args.publish:
        publish(manifest, args.output_dir)
    else:
        stage_bundle(manifest, fetch_package(manifest), args.output_dir)
        print("Final bundle and individual assets verified.")


if __name__ == "__main__":
    main()
