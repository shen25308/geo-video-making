#!/usr/bin/env python3
"""Prepare local manifests and base64 chunks; this script never uploads files."""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
from pathlib import Path
import stat
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile
from fetch_group19_delivery import MAX_BYTES, MAX_PART, REPOSITORY, digest, safe_path, validate_manifest

def prepare(archive: Path, kind: str, output: Path, part_bytes: int = MAX_PART) -> dict:
    expected_name = "19.zip" if kind == "video" else "19-xiaohongshu.zip"
    if kind not in {"video", "graphics"} or archive.name != expected_name:
        raise ValueError(f"Expected completed {expected_name}")
    if archive.is_symlink() or not archive.is_file() or not 0 < archive.stat().st_size <= MAX_BYTES:
        raise ValueError("Expected a nonempty regular ZIP smaller than 2 GiB")
    if output.exists() or not 0 < part_bytes <= MAX_PART:
        raise ValueError("Use a fresh output directory and part size at most 4 MiB")
    inventory = []
    with ZipFile(archive) as packed:
        for item in packed.infolist():
            name = item.filename.rstrip("/") if item.is_dir() else item.filename
            safe_path(name)
            mode = item.external_attr >> 16
            if (stat.S_ISLNK(mode) or item.flag_bits & 1
                    or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise ValueError(f"Unsupported ZIP entry: {name}")
            if item.is_dir():
                continue
            h = hashlib.sha256()
            with packed.open(item) as source:
                for data in iter(lambda: source.read(1024**2), b""):
                    h.update(data)
            inventory.append({"path": name, "bytes": item.file_size, "sha256": h.hexdigest()})
    manifest = {"schema_version": 1, "repository": REPOSITORY, "batch_number": 19,
                "kind": kind, "archive_name": archive.name, "bytes": archive.stat().st_size,
                "sha256": digest(archive), "raw_sources_included": False,
                "parts": [], "files": inventory}
    pending = []
    with archive.open("rb") as source:
        for index, data in enumerate(iter(lambda: source.read(part_bytes), b""), 1):
            record = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "blob_sha": hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()}
            manifest["parts"].append(record)
            pending.append((f"{index:04d}.b64", base64.b64encode(data)))
    validate_manifest(manifest)
    output.mkdir(parents=True)
    chunks = output / "chunks"
    chunks.mkdir()
    for name, encoded in pending:
        (chunks / name).write_bytes(encoded)
    manifest_name = f"group-19-{kind}-20261016.json"
    (output / manifest_name).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan = {"archive": str(archive.resolve()), "manifest": manifest_name,
            "uploaded": False, "parts": [{"path": f"chunks/{name}", "base64_bytes": len(data),
                                          **record} for (name, data), record in zip(pending, manifest["parts"])]}
    (output / "upload-plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--kind", choices=["video", "graphics"], required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--part-bytes", type=int, default=MAX_PART)
    a = p.parse_args()
    plan = prepare(a.archive, a.kind, a.output_dir, a.part_bytes)
    print(json.dumps({"manifest": str(a.output_dir / plan["manifest"]),
                      "chunks": len(plan["parts"]), "uploaded": False}, ensure_ascii=False))
if __name__ == "__main__":
    main()
