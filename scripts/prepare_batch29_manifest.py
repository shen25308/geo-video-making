#!/usr/bin/env python3
"""Prepare integrity records and base64-ready chunks; never sends data or publishes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

from deliver_batch29 import ARCHIVES, DELIVERY, GROUPS, MAX_PART, REPOSITORY, safe_path, validate_manifest


def record(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archives-dir", type=Path, required=True)
    p.add_argument("--parts-dir", type=Path, required=True)
    p.add_argument("--notes", type=Path, required=True)
    p.add_argument("--video-notes", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--part-bytes", type=int, default=2 * 1024**2)
    a = p.parse_args()
    if not 65536 <= a.part_bytes <= MAX_PART:
        raise ValueError("Use a chunk size from 64 KiB through 4 MiB")
    if a.output.exists():
        raise FileExistsError("Manifest output must be new")
    a.parts_dir.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema_version": 1, "repository": REPOSITORY, "delivery_id": DELIVERY,
        "groups": list(GROUPS), "raw_sources_included": False,
        "release_notes": a.notes.read_text().strip(),
        "video_release_notes": a.video_notes.read_text().strip(), "archives": []
    }
    queue = []
    for name, group in ARCHIVES.items():
        path = a.archives_dir / name
        data = path.read_bytes()
        item = {"archive_name": name, **record(data), "parts": [], "files": []}
        with ZipFile(path) as z:
            for info in z.infolist():
                safe_path(info.filename)
                if info.is_dir():
                    raise ValueError("ZIP directory entries are not allowed")
                b = z.read(info)
                f = {"path": info.filename, **record(b)}
                if group is not None:
                    if info.filename not in {f"{group}.{i}.mp4" for i in range(1, 5)}:
                        raise ValueError("Unexpected video name")
                    tmp = a.parts_dir / ("probe-" + info.filename)
                    tmp.write_bytes(b)
                    try:
                        probe = json.loads(subprocess.check_output([
                            "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(tmp)
                        ], text=True))
                    finally:
                        tmp.unlink()
                    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
                    f["video"] = {"width": v["width"], "height": v["height"],
                                  "duration": float(probe["format"]["duration"]),
                                  "mirror": info.filename != f"{group}.1.mp4"}
                item["files"].append(f)
        for i, start in enumerate(range(0, len(data), a.part_bytes)):
            b = data[start:start + a.part_bytes]
            chunk = a.parts_dir / f"{name}.part-{i:04d}"
            chunk.write_bytes(b)
            git_sha = hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest()
            item["parts"].append({**record(b), "blob_sha": git_sha})
            queue.append({"path": str(chunk.resolve()), "blob_sha": git_sha, **record(b)})
        manifest["archives"].append(item)
    validate_manifest(manifest)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with a.output.open("x", encoding="utf-8") as f:
        f.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    (a.parts_dir / "upload-queue.json").write_text(json.dumps(queue, indent=2) + "\n")
    print(json.dumps({"manifest": str(a.output), "parts": len(queue), "total_bytes": sum(x["bytes"] for x in queue)}))


if __name__ == "__main__":
    main()

