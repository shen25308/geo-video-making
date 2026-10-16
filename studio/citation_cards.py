"""Overlay verified source screenshots without rewriting their contents."""
from __future__ import annotations

import json
import math
import hashlib
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image
from process_control import run_logged
from render_cards import _probe


def overlay(video: Path, manifest: Path, output: Path, limit: float, speed: float = 1.0):
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("引用截图速度必须大于零")
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    _, width, height, duration = _probe(video, "ffprobe")
    active = []
    for item in entries:
        start, end = float(item["start"]) / speed, float(item["end"]) / speed
        if not all(math.isfinite(x) for x in (start, end)) or not 0 <= start < end:
            raise ValueError("引用截图时间无效")
        source_url = urlparse(str(item["url"]))
        if source_url.scheme != "https" or not source_url.hostname:
            raise ValueError("引用截图必须保留来源 URL")
        if start < min(duration, limit):
            active.append(dict(item, start=start, end=end))
    if not active:
        return video
    folder = output.parent / "citations"
    folder.mkdir(parents=True, exist_ok=False)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-n", "-threads", "2", "-i", str(video)]
    filters, previous = [], "0:v"
    for i, item in enumerate(active, 1):
        source = (manifest.parent / item["image"]).resolve()
        if hashlib.sha256(source.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("引用截图校验失败")
        fraction, y_fraction = float(item.get("width", .95)), float(item.get("y", .70))
        if not (0 < fraction <= 1 and 0 <= y_fraction < 1):
            raise ValueError("引用截图位置无效")
        screenshot_width, y = round(width * fraction), round(height * y_fraction)
        with Image.open(source) as original:
            screenshot_height = round(original.height * screenshot_width / original.width)
            if screenshot_height <= 0 or screenshot_height + y > height:
                raise ValueError("引用截图超出画面；请调整宽度或位置")
            # Resizing preserves the captured page's aspect ratio and typography.
            screenshot = original.convert("RGB").resize((screenshot_width, screenshot_height), Image.Resampling.LANCZOS)
        path = folder / f"{i:02d}.png"
        screenshot.save(path)
        command += ["-loop", "1", "-framerate", "30", "-threads", "1", "-i", str(path)]
        filters.append(f"[{previous}][{i}:v]overlay=x=(W-w)/2:y={y}:enable='gte(t,{item['start']})*lt(t,{item['end']})':shortest=1[c{i}]")
        previous = f"c{i}"
    command += ["-filter_complex_threads", "2", "-filter_complex", ";".join(filters), "-map", f"[{previous}]", "-map", "0:a?",
                "-t", str(min(duration, limit)), "-c:v", "libx264", "-threads", "2", "-preset", "fast", "-crf", "16",
                "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(output)]
    run_logged(command, "合成官方来源截图", folder / "overlay.log", timeout=600, idle_timeout=180)
    return output
