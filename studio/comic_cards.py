"""Mixed-size comic emphasis for the local subtitle-card renderer."""
from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont


@lru_cache(maxsize=1)
def _emphasis_fonts() -> tuple[str, int, str, int]:
    from render_cards import _font
    cjk_path, regular_index = _font({})
    choices = []
    for index in range(64):
        try:
            family, style = ImageFont.truetype(cjk_path, 24, index=index).getname()
        except OSError:
            break
        score = (20 if "SC" in family else 0) + (10 if style in ("Semibold", "Bold", "Heavy") else 0)
        choices.append((score, -index, index))
    cjk_index = max(choices)[2] if choices else regular_index
    rounded = Path("/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf")
    latin_path, latin_index = (str(rounded), 0) if rounded.is_file() else (cjk_path, cjk_index)
    return cjk_path, cjk_index, latin_path, latin_index


def comic_card(text: str, width: int, height: int, settings: dict, font_path: str, font_index: int) -> Image.Image:
    from render_cards import _rgba

    scale = width / 720
    ss = 2
    unit = scale * ss
    px = round(float(settings["padding_x"]) * unit)
    py = round(float(settings["padding_y"]) * unit)
    # Even a transparent base caption needs room for the sticker outline.
    px, py = max(px, round(10 * unit)), max(py, round(8 * unit))
    maximum = round(width * float(settings["max_width"]) * ss) - 2 * px
    base_size = round(float(settings["font_size"]) * unit)
    highlights = settings["highlight_words"]
    pattern = re.compile("|".join(re.escape(w) for w in sorted(highlights, key=len, reverse=True)))
    token_pattern = r"[A-Za-z0-9_][A-Za-z0-9_./@:+#%&=?~\-]*|."
    cjk_path, cjk_index, latin_path, latin_index = _emphasis_fonts()
    factor = float(settings.get("highlight_scale", 1.35))
    if not math.isfinite(factor) or not 1 <= factor <= 2:
        raise ValueError("highlight_scale 必须在 1 到 2 之间。")
    black = round(float(settings.get("highlight_stroke_width", 4)) * unit)
    white = round(float(settings.get("highlight_outer_width", 3)) * unit)
    bold = round(float(settings.get("highlight_bold_width", 0.9)) * unit)
    dx = round(float(settings.get("highlight_shadow_x", 4)) * unit)
    dy = round(float(settings.get("highlight_shadow_y", 5)) * unit)
    base_stroke = round(float(settings.get("stroke_width", 0)) * unit)
    outer = black + white + bold
    ink = _rgba(settings.get("highlight_stroke_color", "#17141FFF"), "highlight_stroke_color")
    border = _rgba(settings.get("highlight_outer_color", "#FFFFFFFF"), "highlight_outer_color")
    shadow = _rgba(settings.get("highlight_shadow_color", "#10101ECC"), "highlight_shadow_color")
    base_color = _rgba(settings["text_color"], "text_color")
    base_outline = _rgba(settings["stroke_color"], "stroke_color")
    paragraphs = []
    for paragraph in text.split("\n"):
        pieces = []
        position = 0
        for match in pattern.finditer(paragraph):
            pieces.extend((t, False) for t in re.findall(token_pattern, paragraph[position:match.start()]))
            pieces.append((match.group(), True))
            position = match.end()
        pieces.extend((t, False) for t in re.findall(token_pattern, paragraph[position:]))
        paragraphs.append(pieces)

    for size in range(base_size, max(round(base_size * 0.70), round(22 * unit)) - 1, -1):
        normal = ImageFont.truetype(font_path, size, index=font_index)
        emphasized_size = round(size * factor)
        cjk = ImageFont.truetype(cjk_path, emphasized_size, index=cjk_index)
        latin = ImageFont.truetype(latin_path, emphasized_size, index=latin_index)
        lines = []
        for pieces in paragraphs:
            line, length = [], 0.0
            for token, emphasized in pieces:
                font = (latin if re.fullmatch(r"[A-Za-z0-9_./@:+#%&=?~\- ]+", token) else cjk) if emphasized else normal
                inset = outer + round(2 * unit) if emphasized else base_stroke
                advance = font.getlength(token) + (2 * inset + max(0, dx) if emphasized else 0)
                box = font.getbbox(token, anchor="ls", stroke_width=outer if emphasized else base_stroke)
                run = {"text": token, "emphasis": emphasized, "font": font, "inset": inset,
                       "advance": advance, "above": -box[1], "below": box[3] + (max(0, dy) if emphasized else 0)}
                if length + advance > maximum and line:
                    while line and line[-1]["text"].isspace():
                        length -= line.pop()["advance"]
                    lines.append((line, length))
                    line, length = [], 0.0
                if not line and token.isspace():
                    continue
                line.append(run)
                length += advance
            while line and line[-1]["text"].isspace():
                length -= line.pop()["advance"]
            if line:
                lines.append((line, length))
        if lines and len(lines) <= 3 and all(length <= maximum for _, length in lines):
            break
    else:
        raise ValueError(f"卡通重点词放不进三行，请拆分字幕：{text}")

    line_metrics = [(max(r["above"] for r in runs), max(r["below"] for r in runs)) for runs, _ in lines]
    gap = round(size * 0.18)
    cw = math.ceil(max(length for _, length in lines)) + 2 * px
    ch = sum(a + b for a, b in line_metrics) + gap * (len(lines) - 1) + 2 * py
    if ch > height * ss:
        raise ValueError("卡通字幕高度超过画面。")
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    radius = round(float(settings["radius"]) * unit)
    draw.rounded_rectangle((0, 0, cw - 1, ch - 1), radius=radius,
                           fill=_rgba(settings["background_color"], "background_color"))
    top = py
    for (runs, length), (above, below) in zip(lines, line_metrics):
        x = (cw - length) / 2
        baseline = top + above
        for run in runs:
            if run["emphasis"]:
                rx = x + run["inset"]
                word = run["text"]
                color = _rgba(highlights[word], "highlight_words")
                draw.text((rx + dx, baseline + dy), word, font=run["font"], anchor="ls",
                          fill=shadow, stroke_width=outer, stroke_fill=shadow)
                draw.text((rx, baseline), word, font=run["font"], anchor="ls",
                          fill=color, stroke_width=outer, stroke_fill=border)
                draw.text((rx, baseline), word, font=run["font"], anchor="ls",
                          fill=color, stroke_width=black + bold, stroke_fill=ink)
                draw.text((rx, baseline), word, font=run["font"], anchor="ls",
                          fill=color, stroke_width=bold, stroke_fill=color)
            else:
                draw.text((x, baseline), run["text"], font=run["font"], anchor="ls",
                          fill=base_color, stroke_width=base_stroke, stroke_fill=base_outline)
            x += run["advance"]
        top += above + below + gap
    card = card.resize((math.ceil(cw / ss), math.ceil(ch / ss)), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    x = round(width * float(settings["center_x"]) - card.width / 2)
    y = round(height * float(settings["center_y"]) - card.height / 2)
    x, y = max(0, min(width - card.width, x)), max(0, min(height - card.height, y))
    canvas.alpha_composite(card, (x, y))
    canvas.info["comic_lines"] = ["".join(run["text"] for run in runs) for runs, _ in lines]
    return canvas
