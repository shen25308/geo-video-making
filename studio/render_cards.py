"""Render timed Chinese subtitles as configurable cards on macOS and Linux.

Only Pillow and the Python standard library are required. FFmpeg needs its normal
PNG, concat, overlay, H.264 and AAC support; libass is not used.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import time

from PIL import Image, ImageColor, ImageDraw, ImageFont

from process_control import run_logged


DEFAULTS = {
    "font_size": 42,
    "max_width": 0.82,
    "center_x": 0.5,
    "center_y": 0.63,
    "padding_x": 18,
    "padding_y": 12,
    "radius": 18,
    "text_color": "#000000",
    "background_color": "#FFFFFFFF",
    "stroke_color": "#000000",
    "stroke_width": 0,
    "crf": 18,
    "preset": "medium",
}


def _rgba(value, name: str) -> tuple[int, int, int, int]:
    """Accept Pillow color strings or JSON-friendly RGB/RGBA components."""
    try:
        if isinstance(value, str):
            return ImageColor.getcolor(value, "RGBA")
        if isinstance(value, (tuple, list)) and len(value) in (3, 4):
            if all(isinstance(part, int) and not isinstance(part, bool) and 0 <= part <= 255 for part in value):
                return tuple(value) + ((255,) if len(value) == 3 else ())
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} 颜色无效，请使用 #RRGGBB、#RRGGBBAA 或 RGBA 数组。") from exc
    raise ValueError(f"{name} 颜色无效，请使用 #RRGGBB、#RRGGBBAA 或 RGBA 数组。")


def _run(command: list[str], label: str) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except FileNotFoundError as exc:
        raise RuntimeError(f"{label}失败：找不到程序 {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{label}超时（30 秒），已停止子进程。") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-6000:]
        raise RuntimeError(f"{label}失败（退出码 {result.returncode}）：\n{detail}")
    return result


def _encoding_progress(duration: float):
    """Print one readable update per FFmpeg progress block, about every 5 seconds."""
    seconds = 0.0
    previous = None

    def on_line(line: str) -> None:
        nonlocal seconds, previous
        key, separator, value = line.strip().partition("=")
        if not separator:
            return
        if key == "out_time_us":
            try:
                seconds = max(0.0, int(value) / 1_000_000)
            except ValueError:
                return
        elif key == "progress":
            completed = min(duration, seconds)
            percent = min(100, round(completed / duration * 100))
            update = (round(completed, 1), value)
            if update != previous:
                print(f"字幕合成：{percent}%（{completed:.1f}/{duration:.1f} 秒）", flush=True)
                previous = update

    return on_line


def _probe(video: Path, ffprobe: str) -> tuple[dict, int, int, float]:
    result = _run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)],
        "读取视频信息",
    )
    try:
        info = json.loads(result.stdout)
        stream = next(s for s in info["streams"] if s.get("codec_type") == "video")
        width, height = int(stream["width"]), int(stream["height"])
        duration = float(stream.get("duration") or info.get("format", {}).get("duration"))
    except (ValueError, TypeError, KeyError, StopIteration) as exc:
        raise ValueError("无法读取有效的视频画面尺寸和时长。") from exc
    rotation = float(stream.get("tags", {}).get("rotate", 0))
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            rotation = float(side_data["rotation"])
    if round(rotation) % 180 == 90:
        width, height = height, width
    if not math.isfinite(duration) or duration <= 0 or width <= 0 or height <= 0:
        raise ValueError("视频尺寸或时长无效。")
    if width % 2 or height % 2:
        raise ValueError("H.264/yuv420p 要求画面宽高均为偶数；请先调整此视频的奇数尺寸。")
    return info, width, height, duration


def _font(settings: dict) -> tuple[str, int]:
    configured = settings.get("font_path")
    if configured:
        candidates = [Path(configured).expanduser()]
    else:
        candidates = []
        for version in ("Font7", "Font8"):
            base = Path("/System/Library/AssetsV2") / f"com_apple_MobileAsset_{version}"
            if base.is_dir():
                candidates.extend(sorted(base.glob("*.asset/AssetData/PingFang.ttc")))
        candidates.extend([
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/System/Library/Fonts/STHeiti Medium.ttc"),
            Path("/System/Library/Fonts/Supplemental/Songti.ttc"),
        ])
    errors = []
    for path in candidates:
        if not path.is_file():
            continue
        if "font_index" in settings:
            index = int(settings["font_index"])
            try:
                ImageFont.truetype(str(path), 24, index=index)
                return str(path), index
            except OSError as exc:
                errors.append(str(exc))
                continue
        # TTC index ordering varies between macOS releases. Inspect the names.
        choices = []
        for index in range(64):
            try:
                family, style = ImageFont.truetype(str(path), 24, index=index).getname()
            except OSError:
                break
            score = (20 if "SC" in family else 0) + (4 if style == "Medium" else 0)
            score += 2 if style == "Regular" else 0
            choices.append((score, -index, index))
        if choices:
            return str(path), max(choices)[2]
    suffix = f"（{'；'.join(errors)}）" if errors else ""
    raise ValueError("找不到可读取的中文字体，请在配置中设置 font_path 和可选的 font_index。" + suffix)


def _wrap(text: str, font: ImageFont.FreeTypeFont, maximum: int) -> list[str]:
    # English words and identifiers such as llms.txt are indivisible. If one
    # unit exceeds the width, _card will reduce the font instead of splitting it.
    token_pattern = r"[A-Za-z0-9_][A-Za-z0-9_./@:+#%&=?~\-]*|."
    lines = []
    closing = set("，。！？、；：,.!?;:）)]》】」』…")
    for paragraph in text.split("\n"):
        wrapped, current = [], ""
        for unit in re.findall(token_pattern, paragraph):
            if current and font.getlength(current + unit) > maximum:
                wrapped.append(current.rstrip())
                current = unit.lstrip()
            else:
                current += unit
        if current.strip() or not wrapped:
            wrapped.append(current.rstrip())
        # Keep punctuation with the preceding complete unit, without moving
        # content across a manual line break or cutting an ASCII identifier.
        for index in range(1, len(wrapped)):
            previous_units = re.findall(token_pattern, wrapped[index - 1])
            if wrapped[index] and wrapped[index][0] in closing and len(previous_units) > 1:
                moved = previous_units[-1]
                candidate = moved + wrapped[index]
                if font.getlength(candidate) <= maximum:
                    wrapped[index - 1] = wrapped[index - 1][:-len(moved)].rstrip()
                    wrapped[index] = candidate
        lines.extend(wrapped)
    return lines


def _card(text: str, width: int, height: int, settings: dict, font_path: str, font_index: int) -> Image.Image:
    if settings.get("cartoon_mode"):
        from cartoon_cards import cartoon_card
        return cartoon_card(text, width, height, settings, font_path, font_index)
    if settings.get("highlight_effect") == "comic" and any(word in text for word in settings.get("highlight_words", {})):
        from comic_cards import comic_card
        return comic_card(text, width, height, settings, font_path, font_index)
    scale = width / 720
    supersample = 2
    padding_x = round(float(settings["padding_x"]) * scale * supersample)
    padding_y = round(float(settings["padding_y"]) * scale * supersample)
    stroke_design = float(settings.get("stroke_width", DEFAULTS["stroke_width"]))
    if not math.isfinite(stroke_design) or stroke_design < 0:
        raise ValueError("stroke_width 必须是非负有限数字。")
    stroke_width = round(stroke_design * scale * supersample)
    text_color = _rgba(settings.get("text_color", DEFAULTS["text_color"]), "text_color")
    background_color = _rgba(settings.get("background_color", DEFAULTS["background_color"]), "background_color")
    stroke_color = _rgba(settings.get("stroke_color", DEFAULTS["stroke_color"]), "stroke_color")
    available_width = round(width * float(settings["max_width"]) * supersample) - 2 * padding_x
    maximum = available_width - 2 * stroke_width
    font_size = round(float(settings["font_size"]) * scale * supersample)
    if maximum <= 0 or font_size <= 0:
        raise ValueError("字体、卡片宽度或留白配置无效。")
    for size in range(font_size, max(5, round(6 * scale * supersample)) - 1, -1):
        font = ImageFont.truetype(font_path, size, index=font_index)
        lines = _wrap(text, font, maximum)
        bounds = [font.getbbox(line, stroke_width=stroke_width) for line in lines]
        if len(lines) <= 2 and all(font.getlength(line) <= maximum for line in lines) and all(right - left <= available_width for left, _, right, _ in bounds):
            break
    else:
        raise ValueError(f"字幕太长，缩小字号后仍放不进两行，请拆分字幕：{text[:80]}")
    line_height = max(bottom - top for _, top, _, bottom in bounds)
    line_gap = round(size * 0.20)
    text_height = line_height * len(lines) + line_gap * (len(lines) - 1)
    card_width = math.ceil(max(right - left for left, _, right, _ in bounds)) + 2 * padding_x
    card_height = text_height + 2 * padding_y
    if card_height > height * supersample:
        raise ValueError("字幕卡片高度超过画面，请减小字体或留白。")
    card = Image.new("RGBA", (card_width, card_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    radius = round(float(settings["radius"]) * scale * supersample)
    draw.rounded_rectangle((0, 0, card_width - 1, card_height - 1), radius=radius, fill=background_color)
    for index, (line, box) in enumerate(zip(lines, bounds)):
        left, top, right, bottom = box
        x = (card_width - (right - left)) / 2 - left
        y = padding_y + index * (line_height + line_gap) + (line_height - (bottom - top)) / 2 - top
        draw.text((x, y), line, font=font, fill=text_color, stroke_width=stroke_width, stroke_fill=stroke_color)
        highlights = settings.get("highlight_words", {})
        if highlights:
            # Recolor the original glyph mask, preserving kerning, spacing,
            # baseline and the existing outline instead of redrawing word runs.
            glyphs = Image.new("L", card.size, 0)
            ImageDraw.Draw(glyphs).text((x, y), line, font=font, fill=255)
            pattern = "|".join(re.escape(word) for word in sorted(highlights, key=len, reverse=True))
            for match in re.finditer(pattern, line):
                begin = max(0, math.floor(x + font.getlength(line[:match.start()])))
                end = min(card.width, math.ceil(x + font.getlength(line[:match.end()])))
                if end <= begin:
                    continue
                mask = Image.new("L", card.size, 0)
                mask.paste(glyphs.crop((begin, 0, end, card.height)), (begin, 0))
                color = _rgba(highlights[match.group()], "highlight_words")
                card.paste(color, (0, 0, card.width, card.height), mask)
    card = card.resize((math.ceil(card_width / supersample), math.ceil(card_height / supersample)), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    x = round(width * float(settings["center_x"]) - card.width / 2)
    y = round(height * float(settings["center_y"]) - card.height / 2)
    x = max(0, min(width - card.width, x))
    y = max(0, min(height - card.height, y))
    canvas.alpha_composite(card, (x, y))
    return canvas


def render_video(
    video: Path, cues: list[dict], output: Path, settings: dict, ffmpeg: str, ffprobe: str,
    *, mirror: bool = False, speed: float = 1.0,
) -> None:
    """Burn rounded subtitle cards into a new MP4, leaving ``video`` untouched.

    Each cue has numeric ``start``/``end`` seconds and nonempty ``text``. Cue
    intervals must not overlap. Settings use 720-pixel-wide design units and
    normalized center/max_width fractions; ``font_path``/``font_index`` override
    the discovered Chinese font. ``text_color``, ``background_color`` and
    ``stroke_color`` accept Pillow color strings or RGB/RGBA arrays, including
    transparent backgrounds. ``stroke_width`` also uses 720-pixel design units
    and defaults to zero. ``mirror`` flips only the source image left to
    right; subtitle cards stay readable. ``speed`` changes picture, audio and
    subtitle timing together, preserving audio pitch. Cue timestamps always
    refer to the original video. The destination must not already exist.
    """
    if not isinstance(mirror, bool):
        raise ValueError("mirror 必须是 true 或 false。")
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not math.isfinite(speed) or not 0.5 <= speed <= 2:
        raise ValueError("speed 必须是 0.5 到 2 之间的有限数字。")
    speed = float(speed)
    video, output = Path(video).expanduser().resolve(), Path(output).expanduser().resolve()
    if not video.is_file():
        raise FileNotFoundError(f"找不到视频：{video}")
    if output == video:
        raise ValueError("输出路径不能与原视频相同。")
    if output.exists():
        raise FileExistsError(f"输出文件已经存在，为避免覆盖请换一个文件名：{output}")
    options = {**DEFAULTS, **(settings or {})}
    for name in ("text_color", "background_color", "stroke_color"):
        options[name] = _rgba(options[name], name)
    highlights = options.get("highlight_words", {})
    if not isinstance(highlights, dict) or any(not isinstance(word, str) or not word.strip() for word in highlights):
        raise ValueError("highlight_words 必须是非空关键词到颜色的映射。")
    options["highlight_words"] = {word: _rgba(color, "highlight_words") for word, color in highlights.items()}
    if not math.isfinite(float(options["stroke_width"])) or float(options["stroke_width"]) < 0:
        raise ValueError("stroke_width 必须是非负有限数字。")
    for name in ("center_x", "center_y"):
        if not 0 <= float(options[name]) <= 1:
            raise ValueError(f"{name} 必须在 0 到 1 之间。")
    if not 0 < float(options["max_width"]) <= 1:
        raise ValueError("max_width 必须大于 0 且不超过 1。")
    for name in ("padding_x", "padding_y", "radius"):
        if float(options[name]) < 0:
            raise ValueError(f"{name} 不能为负数。")
    info, width, height, duration = _probe(video, ffprobe)
    font_path, font_index = _font(options)
    normalized = []
    for number, cue in enumerate(cues, 1):
        try:
            start, end = float(cue["start"]), float(cue["end"])
            raw_text = str(cue["text"]).replace("\r\n", "\n").replace("\r", "\n")
            text = "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in raw_text.split("\n")).strip()
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"第 {number} 条字幕缺少有效的 start、end 或 text。") from exc
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise ValueError(f"第 {number} 条字幕的时间无效：{start}–{end}")
        if text and start < duration:
            normalized.append((start, min(end, duration), text))
    normalized.sort(key=lambda cue: cue[0])
    for previous, current in zip(normalized, normalized[1:]):
        if current[0] < previous[1] - 0.000001:
            raise ValueError(f"字幕时间重叠：{previous[0]:.3f}–{previous[1]:.3f} 和 {current[0]:.3f}–{current[1]:.3f}。请先修正时间轴。")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".subtitle-cards-", dir=output.parent) as temporary:
        work = Path(temporary)
        Image.new("RGBA", (width, height), (0, 0, 0, 0)).save(work / "blank.png")
        intervals = []
        position = 0.0
        last_card_update = time.monotonic()
        print(f"生成字幕卡片：0/{len(normalized)}", flush=True)
        for index, (start, end, text) in enumerate(normalized):
            if start > position:
                intervals.append(("blank.png", start - position))
            filename = f"card-{index:06d}.png"
            _card(text, width, height, options, font_path, font_index).save(work / filename)
            intervals.append((filename, end - start))
            position = end
            now = time.monotonic()
            if now - last_card_update >= 5 or index + 1 == len(normalized):
                print(f"生成字幕卡片：{index + 1}/{len(normalized)}", flush=True)
                last_card_update = now
        if position < duration:
            intervals.append(("blank.png", duration - position))
        # Every still image has a 1 ms time base. The subtitle input extends past
        # the original video's end, so shortest=1 follows the original video and
        # does not synthesize an extra frame at the final subtitle timestamp.
        timeline = ["ffconcat version 1.0"]
        for filename, seconds in intervals:
            timeline.extend([f"file '{filename}'", "option framerate 1000", f"duration {seconds:.6f}"])
        timeline.extend(["file 'blank.png'", "option framerate 1000", "duration 1.000000", "file 'blank.png'", "option framerate 1000"])
        concat = work / "cards.ffconcat"
        concat.write_text("\n".join(timeline) + "\n", encoding="utf-8")
        rendered = work / "rendered.mp4"
        audio = [stream for stream in info["streams"] if stream.get("codec_type") == "audio"]
        audio_args = ["-c:a", "copy"] if speed == 1.0 and audio and all(stream.get("codec_name") == "aac" for stream in audio) else ["-c:a", "aac", "-b:a", "192k"]
        if audio and speed != 1.0:
            # atempo scales intervals but preserves the first timestamp. Scale
            # that offset too, retaining intentional delayed audio tracks.
            audio_args.extend(["-af", f"atempo={speed:.12g},asetpts=PTS-STARTPTS+STARTPTS/{speed:.12g}"])
        # Apply mirroring before overlay, so the source flips while text stays
        # in the normal reading direction. Change both image timelines by the
        # same factor; the concat file above deliberately uses source times.
        picture_filters = (["hflip"] if mirror else []) + [f"settb=AVTB,setpts=PTS/{speed:.12g}"]
        filters = (
            f"[0:v:0]{','.join(picture_filters)}[picture];"
            f"[1:v:0]settb=AVTB,setpts=(PTS-STARTPTS)/{speed:.12g}[cards];"
            "[picture][cards]overlay=x=0:y=0:format=auto:eof_action=repeat:shortest=1[v]"
        )
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", "-n",
            "-nostats", "-stats_period", "5", "-progress", "pipe:1",
            "-threads", "2", "-i", str(video),
            "-threads", "2", "-f", "concat", "-safe", "0", "-i", str(concat),
            "-filter_complex_threads", "2", "-filter_complex", filters,
            "-map", "[v]", "-map", "0:a?", "-map_metadata", "0",
            "-c:v", "libx264", "-threads", "2", "-preset", str(options["preset"]), "-crf", str(options["crf"]),
            "-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-enc_time_base:v", "1:90000", *audio_args,
            "-movflags", "+faststart", str(rendered),
        ]
        expected_duration = duration / speed
        run_logged(command, "合成字幕视频", output.parent / ".work" / "subtitles.log",
                   timeout=max(300, duration * 60), idle_timeout=300,
                   on_line=_encoding_progress(expected_duration))
        _, result_width, result_height, result_duration = _probe(rendered, ffprobe)
        if (result_width, result_height) != (width, height) or abs(result_duration - expected_duration) > 0.25:
            raise RuntimeError("导出检查失败：成片尺寸或变速后的时长不符合预期，未保存成片。")
        # Exclusive creation prevents overwriting even if another process wrote
        # this output path while FFmpeg was running. Both paths share a volume.
        try:
            output.hardlink_to(rendered)
        except FileExistsError as exc:
            raise FileExistsError(f"导出过程中目标文件已被创建，未覆盖：{output}") from exc
