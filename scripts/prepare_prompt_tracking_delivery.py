#!/usr/bin/env python3
"""Create a local hash manifest and binary upload parts; never contacts GitHub.

Layout JSON provides archive_root, videos, graphic_sets, summary_report, and
release_notes. Paths in videos/graphic_sets are relative to archive_root.
The complete ZIP is inspected and hashed. Upload only the .bin files as loose
Git blobs, then commit the generated manifest together with the fetch workflow.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import tempfile
from zipfile import ZipFile

from fetch_prompt_tracking_delivery import (
    BATCH, MAX_ARCHIVE_BYTES, MAX_EXTRACTED_BYTES, MAX_FILES, MAX_PART_BYTES,
    REPOSITORY, checked_members, sha256_file, validate_manifest,
)


def prepare(archive_path: Path, layout: dict, output: Path) -> dict:
    if output.exists():
        raise ValueError("Preparation directory must be new")
    archive_bytes = archive_path.stat().st_size
    if not 0 < archive_bytes <= MAX_ARCHIVE_BYTES:
        raise ValueError("ZIP exceeds the 150 MiB archive limit")
    manifest = {"schema_version": 1, "repository": REPOSITORY, "batch": BATCH,
                "archive_name": BATCH + ".zip", "archive_root": layout["archive_root"],
                "bytes": archive_bytes, "sha256": sha256_file(archive_path),
                "raw_sources_included": False, "parts": [], "files": [],
                "videos": layout["videos"], "graphic_sets": layout["graphic_sets"],
                "summary_report": layout.get("summary_report", "report.json"),
                "release_notes": layout["release_notes"]}
    prefix = layout["archive_root"] + "/"
    with ZipFile(archive_path) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        if (len(entries) > MAX_FILES or sum(entry.file_size for entry in entries) > MAX_EXTRACTED_BYTES
                or any(not entry.filename.startswith(prefix) for entry in entries)):
            raise ValueError("ZIP exceeds entry or extracted-size limits, or has the wrong root")
        # First build the inventory from ZIP metadata; the complete validator
        # rejects traversal, unsupported modes and duplicates before decompression.
        for entry in entries:
            manifest["files"].append({"path": entry.filename[len(prefix):],
                                      "bytes": entry.file_size, "sha256": "0" * 64})
        with archive_path.open("rb") as source:
            for data in iter(lambda: source.read(MAX_PART_BYTES), b""):
                manifest["parts"].append({"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                                           "blob_sha": hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()})
        inventory = validate_manifest(manifest)
        checked_members(archive, manifest, inventory)
        for entry in entries:
            digest = hashlib.sha256()
            with archive.open(entry) as source:
                for data in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(data)
            inventory[entry.filename[len(prefix):]]["sha256"] = digest.hexdigest()
    manifest["files"].sort(key=lambda entry: entry["path"])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="prepare-" + BATCH + "-", dir=output.parent) as temporary:
        staged = Path(temporary)
        with archive_path.open("rb") as source:
            for index, part in enumerate(manifest["parts"]):
                data = source.read(part["bytes"])
                if hashlib.sha256(data).hexdigest() != part["sha256"]:
                    raise ValueError("Archive changed while preparing its upload parts")
                (staged / f"part-{index:03d}.bin").write_bytes(data)
            if source.read(1):
                raise ValueError("Archive changed while preparing its upload parts")
        (staged / (BATCH + ".json")).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.rename(output)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--layout", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = prepare(args.archive, json.loads(args.layout.read_text(encoding="utf-8")), args.output_dir)
    print(json.dumps({"archive_bytes": manifest["bytes"], "archive_sha256": manifest["sha256"],
                      "files": len(manifest["files"]), "parts": len(manifest["parts"]),
                      "manifest": str(args.output_dir / (BATCH + ".json"))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
