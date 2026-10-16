"""Typeset verified source notes, explicitly labelled as notes, not screenshots."""
from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from process_control import run_logged
from render_cards import _font, _probe


def overlay(video: Path, manifest: Path, output: Path, limit: float, speed: float = 1.0):
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    _, width, height, duration = _probe(video, "ffprobe")
    active = []
    for item in entries:
        start, end = float(item["start"]) / speed, float(item["end"]) / speed
        if not all(math.isfinite(x) for x in (start, end)) or not 0 <= start < end:
            raise ValueError("引用卡片时间无效")
        if not str(item["url"]).startswith("https://"):
            raise ValueError("引用卡片必须保留来源 URL")
        if start < min(duration, limit):
            active.append(dict(item, start=start, end=end))
    if not active:
        return video
    folder = output.parent / "citations"
    folder.mkdir()
    font_path, font_index = _font({})
    scale = width / 720
    font = lambda size: ImageFont.truetype(font_path, round(size * scale), index=font_index)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-n", "-threads", "2", "-i", str(video)]
    filters, previous = [], "0:v"
    for i, item in enumerate(active, 1):
        card_width, card_height = round(width * .90), round(268 * scale)
        card = Image.new("RGBA", (card_width, card_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(card)
        draw.rounded_rectangle((0, 0, card_width - 1, card_height - 1), radius=round(20 * scale),
                               fill="#FCFCF8F5", outline="#BBC9DAFF", width=2)
        draw.rounded_rectangle((0, 0, round(7 * scale), card_height - 1), radius=3, fill="#2D61B0")
        rows = [(item["publisher"] + " · 官方文档要点", 20, 22, "#446080"),
                (item["title"], 32, 55, "#132E4B"),
                (item["lines"][0], 29, 106, "#153858"),
                (item["lines"][1], 24, 150, "#44566A"),
                ("来源说明卡 · 非网页截图", 17, 198, "#687C91"),
                (item["display_url"], 15, 228, "#536F91")]
        for text, size, y, color in rows:
            selected = font(size)
            if draw.textlength(text, font=selected) > card_width - round(48 * scale):
                raise ValueError(f"引用卡片文字超宽：{text}")
            draw.text((round(24 * scale), round(y * scale)), text, font=selected, fill=color, anchor="lt")
        path = folder / f"{i:02d}.png"
        card.save(path)
        command += ["-loop", "1", "-framerate", "30", "-threads", "1", "-i", str(path)]
        filters.append(f"[{previous}][{i}:v]overlay=x=(W-w)/2:y=H*0.72:enable='gte(t,{item['start']})*lt(t,{item['end']})':shortest=1[c{i}]")
        previous = f"c{i}"
    command += ["-filter_complex_threads", "2", "-filter_complex", ";".join(filters), "-map", f"[{previous}]", "-map", "0:a?",
                "-t", str(min(duration, limit)), "-c:v", "libx264", "-threads", "2", "-preset", "fast", "-crf", "16",
                "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(output)]
    run_logged(command, "合成引用说明卡", folder / "overlay.log", timeout=600, idle_timeout=180)
    return output
