#!/usr/bin/env python3
"""Crop user-supplied Peec webpage screenshots without changing their pixels."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from PIL import Image, ImageChops

SOURCE_URL = "https://peec.ai/blog/the-key-to-prompt-tracking"
# Boxes are x, y, width, height in the user's original screenshot pixels.
CROPS = [
    ("01-research-sample", 1, (880, 398, 1320, 186), "Seven months and 120 million chats"),
    ("02-fifty-prompts", 2, (72, 234, 1176, 440), "50 prompts; 20% branded; one run per prompt per day"),
    ("03-monthly-precision", 2, (72, 1158, 572, 386), "Monthly visibility precision: 95% CI, ±6.1 pp"),
    ("04-prompt-breadth", 1, (900, 654, 1300, 280), "TL;DR: choose more prompts rather than more runs"),
    ("05-daily-noise", 4, (32, 400, 1320, 190), "Daily changes below 12.4 pp with 50 runs"),
]
INTERVALS = [
    ("01-research-sample", 4.766667, 11.133333),
    ("02-fifty-prompts", 11.133333, 14.493333),
    ("03-monthly-precision", 18.5, 22.94),
    ("04-prompt-breadth", 24.833333, 30.666667),
    ("05-daily-noise", 30.666667, 46.5),
]


def prepare(job: Path) -> None:
    originals = job / "research/user-originals"
    output = job / "research/crops"
    output.mkdir(parents=True, exist_ok=False)
    records = {}
    for identifier, number, box, description in CROPS:
        source = originals / f"screenshot-{number:02}.png"
        destination = output / f"{identifier}.png"
        x, y, width, height = box
        with Image.open(source) as im:
            if not (x >= 0 and y >= 0 and x + width <= im.width and y + height <= im.height):
                raise ValueError("Crop exceeds screenshot dimensions")
            expected = im.convert("RGB").crop((x, y, x + width, y + height))
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-i", str(source),
                        "-vf", f"format=rgb24,crop={width}:{height}:{x}:{y}",
                        "-frames:v", "1", str(destination)], check=True)
        with Image.open(destination) as im:
            if ImageChops.difference(im.convert("RGB"), expected).getbbox():
                raise ValueError("Crop pixels differ from the user screenshot")
        records[identifier] = {
            "id": identifier, "source_image_number": number,
            "source_file": str(source.relative_to(job)),
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "image": str(destination.relative_to(job)),
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
            "crop_xywh": list(box), "description": description,
            "source_url": SOURCE_URL, "pixel_identity_checked": True,
        }
    timeline = {
        "status": "prepared_awaiting_visual_review",
        "source_kind": "user_provided_webpage_screenshot", "source_url": SOURCE_URL,
        "provenance_note": "User supplied four screenshots in 归档.zip. This task did not capture the website.",
        "selected_images": [1, 2, 4],
        "image_transform": "Rectangular pixel-exact cropping, followed by proportional video scaling only",
        "entries": [dict(records[identifier], start=start, end=end)
                    for identifier, start, end in INTERVALS],
        "omissions": "Screenshot 3 has an unrelated 12-prompts hover tooltip. No screenshot is shown over the ±13 pp sentence because no supplied screenshot shows ±13.2 pp.",
        "layout": "Overlay beneath the speaker and captions, within x=20..700, y=900..1250; never a standalone full-screen photo.",
    }
    (job / "citation-timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (job / "research/user-screenshot-provenance.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(job / "citation-timeline.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    prepare(parser.parse_args().job.resolve())
