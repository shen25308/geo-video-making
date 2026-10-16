#!/usr/bin/env python3
"""Overlay verified webpage screenshots on the four existing captioned renders.

The input videos must be renders/*/video.mp4, before the old citation overlays.
A timeline JSON contains source-time entries with image, sha256, start, and end.
Screenshots are only scaled proportionally; their text and layout are untouched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

from PIL import Image

from render_prompt_tracking_batch import VARIANTS


def render(source_job: Path, timeline_file: Path, output: Path, preview: bool) -> None:
    timeline = json.loads(timeline_file.read_text(encoding="utf-8"))
    entries = timeline["entries"]
    source_kind = timeline.get("source_kind")
    if not entries or source_kind not in {"browser_screenshot", "user_provided_webpage_screenshot"}:
        raise ValueError("A nonempty browser-screenshot timeline is required")
    previous_end = 0.0
    verified = []
    for entry in entries:
        path = (timeline_file.parent / entry["image"]).resolve()
        if not path.is_relative_to(timeline_file.parent.resolve()):
            raise ValueError("Screenshot paths must stay within the job directory")
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"Screenshot hash mismatch: {path.name}")
        start, end = float(entry["start"]), float(entry["end"])
        if not previous_end <= start < end <= 49.134:
            raise ValueError("Screenshot intervals must be ordered and nonoverlapping")
        previous_end = end
        with Image.open(path) as im:
            width, height = im.size
            im.verify()
        scale = min(680 / width, 350 / height)
        display_width = max(2, int(width * scale) // 2 * 2)
        display_height = max(2, int(height * scale) // 2 * 2)
        verified.append((path, start, end, display_width, display_height))
    if output.exists():
        raise ValueError("Use a new output directory for each render")
    output.mkdir(parents=True)
    for name, _, _, speed in VARIANTS:
        print(f"Rendering {name}", flush=True)
        source = source_job / "renders" / name
        folder = output / name
        folder.mkdir()
        args = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-i", str(source / "video.mp4")]
        filters = []
        for index, (path, start, end, width, height) in enumerate(verified, 1):
            args.extend(["-i", str(path)])
            filters.append(f"[{index}:v]scale={width}:{height}:flags=lanczos,setsar=1[shot{index}]")
            previous = "0:v" if index == 1 else f"v{index-1}"
            filters.append(
                f"[{previous}][shot{index}]overlay=x=(W-w)/2:y=900+(350-h)/2:"
                f"enable='gte(t,{start/speed:.6f})*lt(t,{end/speed:.6f})'[v{index}]"
            )
        args.extend(["-filter_complex_threads", "2", "-filter_complex", ";".join(filters), "-map", f"[v{len(verified)}]",
                     "-map", "0:a:0", "-c:v", "libx264", "-crf", "18", "-preset", "fast",
                     "-threads", "4", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart"])
        if preview:
            args.extend(["-t", "8"])
        args.append(str(folder / "final.mp4"))
        subprocess.run(args, check=True)
        for filename in ["source.srt", "video.srt"]:
            shutil.copy2(source / filename, folder / filename)
    (output / "overlay-report.json").write_text(json.dumps({
        "status": "rendered_awaiting_review", "preview": preview,
        "source_kind": source_kind, "audio": "copied without re-encoding",
        "source_job": str(source_job), "timeline": timeline,
        "display_region": {"x": 20, "y": 900, "width": 680, "height": 350},
        "image_transform": "proportional scaling only; no rewritten webpage content",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-job", type=Path, required=True)
    parser.add_argument("--timeline", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    render(args.source_job.resolve(), args.timeline.resolve(), args.output_dir.resolve(), args.preview)
