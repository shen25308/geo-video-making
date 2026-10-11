"""Prepare full-frame or transparent lower-screen reference screenshot layers."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import render_cards


def prepare(spec: Path, work: Path, width: int, height: int, duration: float) -> list[dict]:
    events = json.loads(spec.read_text(encoding="utf-8"))
    if not isinstance(events, list):
        raise ValueError("插图配置必须是列表")
    font_path, font_index = render_cards._font({})
    result = []
    previous_end = 0.0
    scale = width / 720
    px = lambda value: round(value * scale)
    for index, event in enumerate(events):
        start, end = float(event["start"]), float(event["end"])
        if not all(math.isfinite(t) for t in (start, end)) or start < previous_end or end <= start:
            raise ValueError("插图时间必须递增、无重叠且有限")
        previous_end = end
        source = (spec.parent / event["image"]).resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        if start >= duration:
            continue
        layout = event.get("layout", "full_frame")
        if layout not in {"full_frame", "lower_overlay"}:
            raise ValueError("插图布局须为 full_frame 或 lower_overlay")
        if layout == "lower_overlay":
            # Keep the speaker and talking-head background visible above the
            # screenshot. The source image itself is never mirrored or cropped.
            canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(canvas)
            with Image.open(source) as original:
                picture = original.convert("RGB")
                picture.thumbnail((width - px(52), px(270)), Image.Resampling.LANCZOS)
            panel_width = picture.width + px(20)
            panel_height = picture.height + px(54)
            x = (width - panel_width) // 2
            y = height - px(24) - panel_height
            draw.rounded_rectangle((x+px(3), y+px(4), x+panel_width+px(3), y+panel_height+px(4)),
                                   radius=px(12), fill=(0, 0, 0, 95))
            draw.rounded_rectangle((x, y, x+panel_width, y+panel_height),
                                   radius=px(12), fill="#FFFFFFFF")
            font = ImageFont.truetype(font_path, px(24), index=font_index)
            draw.text((x+px(12), y+px(8)), event["title"], font=font, fill="#12243AFF")
            canvas.paste(picture, (x+px(10), y+px(44)))
            path = work / f"reference-{index:02}.png"
            canvas.save(path)
            result.append({"path": str(path), "start": start, "end": min(end, duration),
                           "layout": layout, "overlay_box": [x, y, x+panel_width, y+panel_height],
                           "source_image": source.name,
                           "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
            continue
        canvas = Image.new("RGB", (width, height), "#11223B")
        draw = ImageDraw.Draw(canvas)
        def label(text, size, y, fill):
            font = ImageFont.truetype(font_path, px(size), index=font_index)
            while font.getlength(text) > width - px(72) and size > 20:
                size -= 1
                font = ImageFont.truetype(font_path, px(size), index=font_index)
            draw.text((px(36), px(y)), text, font=font, fill=fill)
        label("资料截图", 24, 142, "#76E8D2")
        label(event["title"], 46, 206, "#FFFFFF")
        draw.rounded_rectangle((px(36), px(294), px(134), px(301)), radius=px(3), fill="#76E8D2")
        with Image.open(source) as original:
            picture = original.convert("RGB")
            picture.thumbnail((width - px(32), px(360)), Image.Resampling.LANCZOS)
        x = (width - picture.width) // 2
        y = px(535) - picture.height // 2
        draw.rounded_rectangle((x-px(8), y-px(8), x+picture.width+px(8), y+picture.height+px(8)), radius=px(10), fill="#FFFFFF")
        canvas.paste(picture, (x, y))
        label(event["summary"], 30, 746, "#DCE7F5")
        # The lower area is deliberately empty for the normal timed captions.
        path = work / f"reference-{index:02}.png"
        canvas.save(path)
        result.append({"path": str(path), "start": start, "end": min(end, duration),
                       "source_image": source.name,
                       "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    return result
