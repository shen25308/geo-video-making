#!/usr/bin/env python3
"""Add the supplied Search Console reference to four completed videos."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image

import multimodal_four as production

ROOT = Path(__file__).resolve().parents[1]
SOURCE_URL = "https://developers.google.com/search/blog/2026/09/web-multimodal-in-sc"
SOURCE_RUN = 38511611014
START, FOCUS, END = 7.30, 9.468, 13.648


def audio_hash(path):
    return subprocess.check_output([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
        "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-",
    ], text=True).strip()


def patch(stage, image, output):
    if not image.is_file():
        raise FileNotFoundError(f"Original screenshot file is required: {image}")
    with Image.open(image) as screenshot:
        width, height = screenshot.size
        screenshot.verify()
    if width < 1000 or height < 600 or not 1.55 < width / height < 1.65:
        raise ValueError("Expected the full landscape Search Console screenshot")
    recipe = production.config()
    # Validate all four original deliverables before creating any corrected ones.
    for variant in recipe["variants"]:
        name = variant["file"]
        report = json.loads((stage / (name + ".json")).read_text(encoding="utf-8"))
        production.validate_video(stage / (name + ".mp4"), stage / (name + ".srt"),
                                  variant, recipe, report)
    output.mkdir(parents=True, exist_ok=False)
    review = output.parent / (output.name + "-review")
    review.mkdir(exist_ok=False)
    for variant in recipe["variants"]:
        name, speed = variant["file"], variant["speed"]
        original = stage / (name + ".mp4")
        dest = output / (name + ".mp4")
        start, focus, end = START / speed, FOCUS / speed, END / speed
        # First show the full screenshot, then enlarge its Search type dialog.
        # Both sit below all existing caption styles, with the face unobscured.
        filters = (
            "[1:v]split[whole][detail];"
            "[whole]scale=520:274:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=520:274:(ow-iw)/2:(oh-ih)/2:color=white,setsar=1[full];"
            "[detail]crop=iw*0.40:ih*0.338:iw*0.30:ih*0.198,"
            "scale=520:274:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=520:274:(ow-iw)/2:(oh-ih)/2:color=white,setsar=1[close];"
            f"[0:v][full]overlay=x=12:y=662:shortest=1:"
            f"enable='gte(t,{start:.9f})*lt(t,{focus:.9f})'[v1];"
            f"[v1][close]overlay=x=12:y=662:shortest=1:"
            f"enable='gte(t,{focus:.9f})*lt(t,{end:.9f})'[out]"
        )
        production.run([
            "ffmpeg", "-v", "error", "-nostdin", "-n", "-i", original,
            "-loop", "1", "-framerate", "30", "-i", image,
            "-filter_complex_threads", "1", "-filter_complex", filters,
            "-map", "[out]", "-map", "0:a:0", "-c:v", "libx264",
            "-threads", "2", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-fps_mode:v", "passthrough", "-enc_time_base:v", "-1",
            "-c:a", "copy", "-map_metadata", "-1", "-movflags", "+faststart", dest,
        ])
        production.run([
            "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", dest,
            "-map", "0:v:0", "-map", "0:a:0", "-fps_mode:v", "passthrough",
            "-enc_time_base:v", "-1", "-f", "null", "-",
        ])
        before = next(s for s in production.probe(original)["streams"] if s["codec_type"] == "video")
        after = next(s for s in production.probe(dest)["streams"] if s["codec_type"] == "video")
        if before["nb_frames"] != after["nb_frames"]:
            raise ValueError(f"Overlay changed the video frame count: {name}")
        if audio_hash(original) != audio_hash(dest):
            raise ValueError(f"Overlay changed the original encoded audio: {name}")
        srt = output / (name + ".srt")
        shutil.copy2(stage / (name + ".srt"), srt)
        report = json.loads((stage / (name + ".json")).read_text(encoding="utf-8"))
        report.update(status="completed", decode_passed=True)
        report["reference_patch"] = dict(
            source_run=SOURCE_RUN, source_video_sha256=production.digest(original),
            screenshot_sha256=production.digest(image), screenshot_source=SOURCE_URL,
            source_timing=dict(start=START, focus=FOCUS, end=END),
            rendered_timing=dict(start=start, focus=focus, end=end),
            card=dict(x=12, y=662, width=520, height=274),
            original_audio_preserved=True, original_frame_count_preserved=True,
            subtitle_file_unchanged=True,
        )
        production.validate_video(dest, srt, variant, recipe, report)
        production.save(output / (name + ".json"), report)
        for label, timestamp in (("whole", 8.0 / speed), ("focus", 11.0 / speed)):
            production.run([
                "ffmpeg", "-v", "error", "-nostdin", "-n", "-ss", timestamp,
                "-i", dest, "-frames:v", "1", review / (variant["id"] + "-" + label + ".png"),
            ])
        print(f"Patched and technically verified {variant['id']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-dir", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    patch(args.stage_dir.resolve(), args.image.resolve(), args.output_dir.resolve())


if __name__ == "__main__":
    main()
