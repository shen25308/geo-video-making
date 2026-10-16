#!/usr/bin/env python3
"""Reproducible eight-clip edit and four caption/background variants.

Inputs are explicitly supplied in edit_plan.json. Original uploads are never
modified. make_video.py remains the rendering entry point; this script only
prepares its source and adds the cited data diagrams after rendering.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = [
    ("01-original", "none", "plain", 1.0),
    ("02-office-1.06x", "office", "comic", 1.06),
    ("03-study-0.94x", "study", "bubble", 0.94),
    ("04-plants-1.12x", "plants", "electric", 1.12),
]


def run(args):
    subprocess.run([str(x) for x in args], check=True)


def stitch(job: Path):
    plan = json.loads((job / "edit_plan.json").read_text())
    work = job / "stitch"
    work.mkdir()
    for i, clip in enumerate(plan["clips"]):
        duration = clip["trim_end"] - clip["trim_start"]
        run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-i", clip["path"],
             "-ss", clip["trim_start"], "-t", f"{duration:.6f}",
             "-map", "0:v:0", "-map", "0:a:0", "-vf", "fps=30,setsar=1,setpts=PTS-STARTPTS",
             # Tiny boundary fades remove edit clicks without blending speech.
             "-af", f"aresample=48000,asetpts=PTS-STARTPTS,afade=t=in:d=0.006,afade=t=out:st={max(0,duration-.008):.6f}:d=0.008",
             "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
             "-c:a", "pcm_s16le", work / f"part-{i:02}.mkv"])
    listing = work / "concat.txt"
    listing.write_text("".join(f"file 'part-{i:02}.mkv'\n" for i in range(len(plan["clips"]))))
    run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "concat", "-safe", "0", "-i", listing,
         "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", job / "stitched.mp4"])


def render(job: Path, preview: bool):
    styles = job / "styles"
    styles.mkdir(exist_ok=True)
    for name, background, style, speed in VARIANTS:
        settings = {"font_size": 42 if style == "plain" else 44,
                    "center_y": 0.635, "max_width": 0.94,
                    "padding_x": 16, "padding_y": 12, "crf": 18, "preset": "fast"}
        if style == "plain":
            settings.update(text_color="#000000", background_color="#FFFFFFFF", radius=10)
        path = styles / f"{name}.json"
        path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
        args = [sys.executable, ROOT / "make_video.py", job / "stitched.mp4",
                "--srt", job / "source.srt", "--output-dir", job / ("previews" if preview else "renders") / name,
                "--mode", "preview" if preview else "full", "--background", background,
                "--style", style, "--style-json", path, "--speed", speed, "--no-mirror"]
        if not preview:
            args.append("--approve-preview")
        run(args)


def citations(job: Path):
    plan = json.loads((job / "edit_plan.json").read_text())
    clips = {c["id"]: c for c in plan["clips"]}
    card_dir = job / "research/cards"
    cards = [
        (card_dir / "01-research-sample.png", clips[1]["timeline_start"], clips[1]["timeline_end"]),
        (card_dir / "02-monthly-comparison.png", clips[4]["timeline_start"], clips[5]["timeline_end"]),
        (card_dir / "03-daily-noise.png", clips[7]["timeline_start"], clips[7]["timeline_end"]),
    ]
    for name, _, _, speed in VARIANTS:
        folder = job / "renders" / name
        args = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-i", folder / "video.mp4"]
        filters = []
        for i, (path, start, end) in enumerate(cards, 1):
            if not path.is_file():
                raise FileNotFoundError(path)
            args.extend(["-i", path])
            filters.append(f"[{'0:v' if i == 1 else 'v'+str(i-1)}][{i}:v]overlay=20:950:enable='between(t,{start/speed:.6f},{end/speed:.6f})'[v{i}]")
        args.extend(["-filter_complex", ";".join(filters), "-map", "[v3]", "-map", "0:a:0",
                     "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
                     "-c:a", "copy", "-movflags", "+faststart", folder / "final.mp4"])
        run(args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("stage", choices=["stitch", "preview", "full", "citations"])
    parser.add_argument("--start-at", choices=[v[0] for v in VARIANTS],
                        help="Start at a later variant; earlier outputs are not changed")
    args = parser.parse_args()
    if args.start_at:
        VARIANTS = VARIANTS[next(i for i, v in enumerate(VARIANTS) if v[0] == args.start_at):]
    job = args.job.resolve()
    {"stitch": stitch, "preview": lambda j: render(j, True),
     "full": lambda j: render(j, False), "citations": citations}[args.stage](job)
