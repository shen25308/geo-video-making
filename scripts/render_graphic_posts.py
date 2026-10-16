#!/usr/bin/env python3
"""Render reviewed video-derived copy as original Chinese graphic carousels.

Uses programmatic vector drawing, not stock photos or edited source images.
Text is checked against a real CJK cmap and measured before each draw.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import shutil
import sys
from functools import lru_cache
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 1080, 1440
STYLE_NAMES = {"A": "蓝白工具书", "B": "暖纸编辑手记", "C": "深色技术排查", "D": "绿色执行清单"}
PALETTES = {
    "A": dict(bg="#F4F7FC", paper="#FFFFFF", ink="#152E50", muted="#516783", accent="#285BE7", light="#E5EDFF", rule="#C9D6EF"),
    "B": dict(bg="#F4EDDF", paper="#FCF8EF", ink="#373126", muted="#756957", accent="#B64C31", light="#EBDCC6", rule="#CEBDA3"),
    "C": dict(bg="#111B2A", paper="#1B2A3D", ink="#EDF5FC", muted="#B6C7D9", accent="#62DECB", light="#244247", rule="#385168"),
    "D": dict(bg="#EAF2E4", paper="#FEFFF8", ink="#24472E", muted="#536B50", accent="#347344", light="#D2E6C8", rule="#AAC7A3"),
}
TOPIC_NAMES = {
    "video-01": "信息入口", "video-02": "参数表达", "video-03": "门店信息", "video-04": "抓取诊断",
    "video-05": "经营决策", "video-06": "到店路径", "video-07": "文档结构",
    "video-08": "引用对比", "video-09": "商品购物", "video-10": "图片表达",
    "video-11": "品牌观察", "video-12": "AI 可见度监测",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=ROOT / "content/graphic-posts")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory; existing paths are never overwritten")
    parser.add_argument("--font-dir", type=Path, default=Path("/usr/share/fonts/opentype/noto"))
    return parser.parse_args()


class Fonts:
    def __init__(self, directory: Path):
        self.paths = {
            "regular": directory / "NotoSansCJK-Regular.ttc",
            "bold": directory / "NotoSansCJK-Bold.ttc",
            "serif": directory / "NotoSerifCJK-Bold.ttc",
        }
        self.coverage = {}
        for name, path in self.paths.items():
            if not path.is_file():
                raise ValueError(f"Missing Chinese font: {path}; install fonts-noto-cjk or pass --font-dir")
            # Collection face 2 is Simplified Chinese in Noto CJK TTC releases.
            with TTFont(path, fontNumber=2, lazy=True) as font:
                self.coverage[name] = set(font.getBestCmap())

    @lru_cache(maxsize=128)
    def get(self, size: int, face: str = "regular") -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(str(self.paths[face]), size=size, index=2)

    def check(self, text: str, face: str = "regular") -> None:
        missing = sorted({ch for ch in text if not ch.isspace() and ord(ch) not in self.coverage[face]})
        if missing:
            raise ValueError(f"Unsupported glyphs in {face}: {missing!r}")


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """Keep Latin words intact where possible and respect editorial line breaks."""
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._:/%+-]*|[^A-Za-z0-9]", paragraph)
        for token in tokens:
            pieces = [token] if draw.textlength(token, font=font) <= width else list(token)
            for piece in pieces:
                if line and draw.textlength(line + piece, font=font) > width:
                    # Avoid a closing Chinese punctuation mark at line start.
                    if piece in "，。；：？！、）》】”’" and len(line) > 1:
                        # Roll back the whole final Latin word: "AI。" must not
                        # become an "A" at the prior line end followed by "I。".
                        latin_tail = re.search(r"[A-Za-z0-9][A-Za-z0-9._:/%+-]*$", line)
                        tail = latin_tail.group() if latin_tail else line[-1]
                        prefix = line[:-len(tail)]
                        if not prefix.strip() or draw.textlength(tail + piece, font=font) > width:
                            tail, prefix = line[-1], line[:-1]
                        lines.append(prefix.rstrip())
                        line = tail + piece
                    else:
                        lines.append(line.rstrip())
                        line = piece.lstrip()
                else:
                    line += piece
        lines.append(line.rstrip())
    return lines


class CardCanvas:
    def __init__(self, fonts: Fonts, style: str, context: str):
        self.fonts = fonts
        self.style = style
        self.p = PALETTES[style]
        self.context = context
        self.image = Image.new("RGB", (WIDTH, HEIGHT), self.p["bg"])
        self.draw = ImageDraw.Draw(self.image)
        self.text_boxes = []

    def box(self, bounds, fill=None, outline=None, radius=0, width=1):
        if radius:
            self.draw.rounded_rectangle(bounds, radius=radius, fill=fill, outline=outline, width=width)
        else:
            self.draw.rectangle(bounds, fill=fill, outline=outline, width=width)

    def text(self, text: str, box: tuple[int, int, int, int], size: int = 32, minimum: int | None = None,
             color: str | None = None, face="regular", leading=1.32, align="left") -> int:
        self.fonts.check(text, face)
        x, y, width, height = box
        minimum = size if minimum is None else minimum
        for current_size in range(size, minimum - 1, -1):
            font = self.fonts.get(current_size, face)
            lines = wrap_text(self.draw, text, font, width)
            line_step = round(current_size * leading)
            line_heights = [self.draw.textbbox((0, 0), line or " ", font=font, anchor="lt")[3] for line in lines]
            block_height = max((index * line_step + value for index, value in enumerate(line_heights)), default=0)
            if block_height <= height and all(self.draw.textlength(line, font=font) <= width for line in lines):
                break
        else:
            raise ValueError(f"{self.context}: text cannot fit {box} at {minimum}px: {text!r}")
        for index, line in enumerate(lines):
            tx = x
            if align == "right":
                tx += width - self.draw.textlength(line, font=font)
            elif align == "center":
                tx += (width - self.draw.textlength(line, font=font)) / 2
            ty = y + index * line_step
            bounds = self.draw.textbbox((tx, ty), line, font=font, anchor="lt")
            # Actual glyph bounds, not only estimated line counts, must stay inside their frame.
            if bounds[0] < x - 1 or bounds[1] < y - 1 or bounds[2] > x + width + 1 or bounds[3] > y + height + 1:
                raise ValueError(f"{self.context}: glyph bounds escape text frame: {text!r}")
            if bounds[0] < 0 or bounds[1] < 0 or bounds[2] > WIDTH or bounds[3] > HEIGHT:
                raise ValueError(f"{self.context}: text escapes image: {text!r}")
            self.draw.text((tx, ty), line, font=font, fill=color or self.p["ink"], anchor="lt")
        self.text_boxes.append({"text": text, "box": list(box), "font_px": current_size, "lines": len(lines)})
        return block_height


def illustration(canvas: CardCanvas, video_id: str, variant: str, card_index: int, x: int, y: int, size: int = 206):
    """Topic-specific vector illustrations with four treatments and changing details."""
    p, draw = canvas.p, canvas.draw
    scale = size / 200
    def xy(px, py):
        return (round(x + px * scale), round(y + py * scale))
    def rect(bounds, fill=None, outline=None, radius=0, width=3):
        a, b, c, d = bounds
        canvas.box((*xy(a, b), *xy(c, d)), fill=fill, outline=outline, radius=round(radius * scale), width=max(1, round(width * scale)))
    def line(points, color=None, width=3):
        draw.line([xy(a, b) for a, b in points], fill=color or p["accent"], width=max(1, round(width * scale)))
    def circle(cx, cy, r, fill, outline=None, width=2):
        draw.ellipse((*xy(cx-r, cy-r), *xy(cx+r, cy+r)), fill=fill, outline=outline, width=max(1, round(width*scale)))
    def document(a, b, w=64, h=81, fill=None):
        rect((a,b,a+w,b+h), fill=fill or p["paper"], outline=p["accent"], radius=5)
        for row, length in enumerate((w-20,w-28,w-24)):
            line([(a+10,b+22+row*15),(a+length,b+22+row*15)], p["rule"], 3)
    if variant == "A":
        for point in range(10, 200, 22):
            line([(point, 0), (point, 200)], p["light"], 1)
            line([(0, point), (200, point)], p["light"], 1)
    elif variant == "B":
        circle(100, 100, 94, p["light"])
        line([(14,185),(185,185)], p["rule"], 2)
    elif variant == "C":
        rect((1,1,199,199), outline=p["rule"], radius=10, width=1)
        for point in (15, 100, 185):
            circle(point, 14, 2, p["accent"])
        line([(1,29),(198,29)],p["rule"],1)
    else:
        rect((0,0,200,200), fill=p["light"], radius=30)
        circle(162, 34, 11, p["accent"])
        line([(157,34),(161,38),(168,30)],p["paper"],2)
    offset = (card_index - 1) * 4
    if video_id == "video-01":
        document(13, 63, 57, 83)
        document(108, 100, 70, 86)
        document(108, 37, 70, 48, p["light"])
        line([(71,104),(88,104),(88,61),(107,61)],width=4)
        line([(88,104),(88,143),(107,143)],width=4)
        circle(42, 93+offset, 5, p["accent"])
    elif video_id == "video-02":
        rect((16,42,186,178), fill=p["paper"], outline=p["accent"],radius=8)
        rect((17,43,185,78),fill=p["accent"],radius=5)
        line([(82,79),(82,177)],p["rule"],2)
        for row in range(3):
            yy=99+row*27
            line([(27,yy),(66,yy)],p["muted"],4)
            rect((96,yy-6,120+row*16+offset,yy+5),fill=p["light"],radius=3)
            if row<2: line([(17,yy+15),(185,yy+15)],p["rule"],1)
        circle(170,61,5,p["paper"])
    elif video_id == "video-03":
        rect((28,83,171,174),fill=p["paper"],outline=p["accent"],radius=5)
        rect((21,64,179,92),fill=p["accent"],radius=4)
        for xx in range(30,175,29): rect((xx,65,xx+13,92),fill=p["light"])
        rect((47,111,85,149),fill=p["light"],outline=p["accent"],radius=2)
        rect((108,110,151,174),fill=p["light"],outline=p["accent"],radius=3)
        circle(139,143,3,p["accent"])
        line([(15,176),(185,176)],p["accent"],3)
        circle(132,39,16,p["accent"])
        circle(132,39,5,p["paper"])
        draw.polygon([xy(121,49),xy(143,49),xy(132,62)],fill=p["accent"])
    elif video_id in {"video-04", "video-16"}:
        rect((25,52,78,104),fill=p["paper"],outline=p["accent"],radius=10)
        circle(40,74,4,p["accent"]); circle(62,74,4,p["accent"])
        line([(36,92),(66,92)],width=3)
        line([(52,51),(52,37)],width=3); circle(52,34,4,p["accent"])
        line([(78,81),(112,81)],width=3)
        rect((124,47,179,169),fill=p["light"],outline=p["accent"],radius=5)
        for bar in range(3): line([(134+bar*17,59),(134+bar*17,156)],width=3)
        circle(151,106,24,p["paper"],p["accent"])
        line([(138,105),(148,115),(166,96)],width=5)
        line([(51,119),(51,151),(110,151)],p["muted"],3)
        line([(101,144),(111,151),(101,158)],p["muted"],3)
    elif video_id == "video-05":
        rect((20,37,184,185),fill=p["light"],outline=p["accent"],radius=6)
        for grid in range(6):
            xx=34+grid*27; yy=48+grid*25
            line([(xx,48),(xx,173)],p["muted"],1)
            line([(34,yy),(169,yy)],p["muted"],1)
        positions=[(88,98),(115,98),(115,123),(88,148),(142,73),(61,73),(61,123)]
        for n,(a,b) in enumerate(positions[:4+card_index]):
            circle(a,b,10,p["ink"] if n%2==0 else p["paper"],p["muted"],1)
        circle(142,148,5,p["accent"])
        circle(142,148,13,None,p["accent"],2)
    elif video_id == "video-06":
        for xx in (40,100,160): line([(xx,34),(xx,187)],p["rule"],9)
        for yy in (63,121,173): line([(11,yy),(190,yy)],p["rule"],9)
        line([(30,165),(72,165),(72,105),(137,105),(137,56)],width=7)
        circle(30,165,9,p["paper"],p["accent"],3)
        rect((115,44,162,76),fill=p["paper"],outline=p["accent"],radius=3)
        rect((110,38,168,49),fill=p["accent"],radius=3)
        rect((135,58,147,76),fill=p["light"])
        circle(138,22,8,p["accent"])
    elif video_id == "video-08":
        document(12,53,74,102)
        document(112,53,74,102)
        line([(92,88),(106,88)],width=3)
        line([(92,113),(106,113)],width=3)
        for xx in (29,128):
            rect((xx,39,xx+12,51),fill=p["accent"],radius=2)
            line([(xx+12,50),(xx+7,58)],width=3)
            rect((xx+19,39,xx+31,51),fill=p["accent"],radius=2)
            line([(xx+31,50),(xx+26,58)],width=3)
        circle(48,173,11,p["light"],p["accent"],2)
        circle(150,173,11,p["accent"])
        line([(144,173),(149,178),(157,167)],p["paper"],2)
    elif video_id == "video-09":
        document(24,37,64,85)
        rect((113,45,168,115),fill=p["light"],outline=p["accent"],radius=5)
        line([(127,45),(127,31),(155,31),(155,45)],width=3)
        line([(22,137),(42,137),(52,165),(170,165),(183,132),(69,132)],width=4)
        circle(65,181,8,p["accent"])
        circle(155,181,8,p["accent"])
        circle(140,76,11,p["paper"],p["accent"],2)
        line([(134,76),(139,81),(148,69)],width=2)
    elif video_id == "video-10":
        rect((16,38,185,149),fill=p["paper"],outline=p["accent"],radius=7)
        circle(148,66,12,p["light"],p["accent"],2)
        draw.polygon([xy(29,134),xy(77,75),xy(112,117),xy(138,94),xy(177,134)],fill=p["light"],outline=p["accent"])
        line([(29,167),(161,167)],p["accent"],4)
        line([(29,182),(130+offset,182)],p["muted"],3)
    elif video_id == "video-12":
        # Original monitoring diagram; intentionally illustrative, not measured data.
        rect((13,40,187,175), fill=p["paper"], outline=p["accent"], radius=8)
        for yy in (70,100,130): line([(29,yy),(172,yy)],p["rule"],1)
        line([(29,55),(29,153),(173,153)],p["muted"],2)
        series = [
            [(33,124),(61,101),(89,117),(117,82),(145,91),(172,63)],
            [(33,114),(61,107),(89,110),(117,94),(145,97),(172,81)],
            [(33,117),(61,101),(89,52),(117,109),(145,95),(172,100)],
            [(33,126),(61,117),(89,108),(117,94),(145,86),(172,74)],
        ][card_index-1]
        line(series,p["accent"],5)
        for xx,yy in series: circle(xx,yy,4,p["accent"])
        if card_index == 3:
            circle(89,52,15,None,p["accent"],2)
    elif video_id == "video-11":
        rect((21,36,157,175),fill=p["paper"],outline=p["accent"],radius=7)
        for row in range(3):
            yy=63+row*36
            circle(42,yy,7,p["light"],p["accent"],2)
            line([(60,yy-4),(137-row*10,yy-4)],p["accent"],3)
            line([(60,yy+8),(115-row*8,yy+8)],p["rule"],3)
        circle(135,132,29,p["light"],p["accent"],4)
        line([(155,153),(183,181)],p["accent"],9)
        line([(122,132),(132,142),(150,120)],p["accent"],4)
    else:
        document(69,35,65,51)
        line([(101,87),(101,108),(37,108),(37,125)],width=3)
        line([(101,108),(163,108),(163,125)],width=3)
        line([(101,108),(101,125)],width=3)
        for xx in (13,76,139): document(xx,125,47,60)
        circle(101,108,5,p["accent"])


def render_card(fonts: Fonts, data: dict, variant: dict, card: dict, card_number: int, path: Path) -> list[dict]:
    style, video_id = variant["id"], data["video_id"]
    c = CardCanvas(fonts, style, f"{video_id}/{style}/{card_number:02d}")
    p, d = c.p, c.draw
    section = variant.get("account") or TOPIC_NAMES.get(video_id,"内容实践")
    if style == "A":
        c.box((0,0,24,HEIGHT),fill=p["accent"])
        c.text("实用参考手册",(64,55,500,43),28,color=p["accent"],face="bold")
        c.text(section,(744,55,270,43),28,color=p["muted"],align="right")
        d.line((64,116,1016,116),fill=p["rule"],width=2)
        c.text(card["eyebrow"],(64,143,705,42),28,color=p["accent"],face="bold")
        c.text(card["headline"],(64,203,725,173),72,60,face="bold",leading=1.14)
        c.text(card["intro"],(64,394,714,143),32,30,color=p["muted"],leading=1.38)
        illustration(c,video_id,style,card_number,809,202,205)
        for i,point in enumerate(card["points"]):
            y=561+i*194
            c.box((64,y,1016,y+180),fill=p["paper"],radius=15)
            c.box((83,y+21,142,y+80),fill=p["accent"],radius=10)
            c.text(str(i+1),(83,y+26,59,47),34,color=p["paper"],face="bold",align="center")
            c.text(point["label"],(167,y+19,822,48),36,34,face="bold")
            c.text(point["text"],(167,y+72,812,102),32,30,color=p["muted"],leading=1.20)
        c.box((64,1170,1016,1333),fill=p["accent"],radius=15)
        c.text("下一步",(88,1190,840,40),28,color=p["paper"],face="bold")
        c.text(card["takeaway"],(88,1240,902,80),33,30,color=p["paper"],face="bold",leading=1.23)
    elif style == "B":
        # Paper rules and offset margin are an editorial composition, not a recolor.
        for y in range(125,1380,18): d.line((48,y,55,y),fill=p["rule"],width=1)
        c.text("观察与实践",(82,52,620,44),29,face="serif")
        c.text(f"{card_number:02d} / 04",(804,52,193,44),29,color=p["accent"],face="bold",align="right")
        d.line((82,111,998,111),fill=p["ink"],width=3)
        c.text(card["eyebrow"],(82,141,699,42),28,color=p["accent"],face="bold")
        c.text(card["headline"],(82,201,703,182),71,58,face="serif",leading=1.18)
        c.text(card["intro"],(82,394,702,144),32,30,color=p["muted"],leading=1.38)
        illustration(c,video_id,style,card_number,801,230,195)
        for i,point in enumerate(card["points"]):
            y=572+i*193
            d.line((82,y-11,998,y-11),fill=p["rule"],width=2)
            c.text(f"0{i+1}",(83,y+8,92,62),46,color=p["accent"],face="serif")
            c.text(point["label"],(188,y+8,230,125),34,32,face="serif",leading=1.25)
            c.text(point["text"],(449,y+10,538,157),32,30,color=p["ink"],leading=1.36)
        c.box((82,1170,998,1335),fill=p["light"])
        c.box((82,1170,88,1335),fill=p["accent"])
        c.text("写在最后",(110,1189,780,41),28,color=p["accent"],face="serif")
        c.text(card["takeaway"],(110,1241,858,81),33,30,face="serif",leading=1.23)
    elif style == "C":
        c.box((33,33,1047,1407),outline=p["rule"],radius=20)
        for i in range(3):
            d.ellipse((63+i*23,65,73+i*23,75),fill=p["accent"] if i==0 else p["rule"])
        c.text("检查 · 验证 · 再判断",(172,51,741,47),28,color=p["muted"])
        d.line((64,110,1017,110),fill=p["rule"],width=2)
        c.box((64,141,76,181),fill=p["accent"])
        c.text(card["eyebrow"],(94,140,680,45),29,color=p["accent"],face="bold")
        c.text(card["headline"],(64,202,721,175),71,59,face="bold",leading=1.15)
        c.text(card["intro"],(64,395,720,144),32,30,color=p["muted"],leading=1.38)
        illustration(c,video_id,style,card_number,812,226,201)
        for i,point in enumerate(card["points"]):
            y=559+i*195
            c.box((64,y,1017,y+181),fill=p["paper"],outline=p["rule"],radius=12)
            d.line((91,y+23,91,y+154),fill=p["accent"],width=4)
            c.text(f"0{i+1}",(108,y+24,83,48),34,color=p["accent"],face="bold")
            c.text(point["label"],(210,y+22,779,48),35,33,face="bold")
            c.text(point["text"],(210,y+73,777,102),32,30,color=p["muted"],leading=1.20)
        c.box((64,1171,1017,1333),fill=p["light"],outline=p["accent"],radius=12)
        c.text("执行建议",(88,1191,838,41),28,color=p["accent"],face="bold")
        c.text(card["takeaway"],(88,1241,901,80),33,30,face="bold",leading=1.23)
    else:
        d.ellipse((793,-115,1226,318),fill=p["light"])
        c.text("把问题拆成可做的事",(64,54,715,44),29,color=p["accent"],face="bold")
        c.box((64,117,169,122),fill=p["accent"])
        c.text(card["eyebrow"],(64,149,697,43),28,color=p["accent"],face="bold")
        c.text(card["headline"],(64,207,727,174),70,59,face="bold",leading=1.16)
        c.text(card["intro"],(64,397,721,143),32,30,color=p["muted"],leading=1.38)
        illustration(c,video_id,style,card_number,811,239,204)
        for i,point in enumerate(card["points"]):
            y=561+i*194
            c.box((64,y,1016,y+180),fill=p["paper"],radius=24)
            c.box((88,y+23,139,y+74),outline=p["accent"],radius=11,width=3)
            d.line((99,y+49,110,y+60,129,y+37),fill=p["accent"],width=5)
            c.text(point["label"],(166,y+21,820,48),35,33,face="bold")
            c.text(point["text"],(166,y+73,820,102),32,30,color=p["muted"],leading=1.20)
        c.box((64,1170,1016,1333),fill=p["accent"],radius=24)
        c.text("今天先做一件事",(90,1190,844,43),28,color=p["paper"],face="bold")
        c.text(card["takeaway"],(90,1241,899,80),33,30,color=p["paper"],face="bold",leading=1.23)
    footer_y=1370
    c.text(section,(82 if style=="B" else 64,footer_y,665,42),28,color=p["muted"])
    c.text(f"{card_number:02d} / 04",(813,footer_y,203,42),28,color=p["muted"],align="right")
    path.parent.mkdir(parents=True,exist_ok=True)
    c.image.save(path,optimize=True)
    # Verify the encoded deliverable, including output dimensions and decode integrity.
    with Image.open(path) as check:
        if check.size != (WIDTH,HEIGHT) or check.format != "PNG":
            raise ValueError(f"Unexpected image format: {path}")
        check.verify()
    return c.text_boxes


def required_text(value, context):
    if not isinstance(value,str) or not value.strip():
        raise ValueError(f"{context}: expected nonempty string")


def load_sources(directory: Path) -> list[tuple[Path,dict]]:
    sources=[]
    for path in sorted(directory.glob("video-*.json")):
        data=json.loads(path.read_text(encoding="utf-8"))
        if data.get("video_id") != path.stem or not re.fullmatch(r"video-\d{2,}",data["video_id"]):
            raise ValueError(f"Invalid video_id in {path}")
        for key in ("topic","source_srt","source_range"):
            required_text(data.get(key),f"{path.name}/{key}")
        srt=(ROOT/data["source_srt"]).resolve()
        if not srt.is_relative_to(ROOT) or not srt.is_file():
            raise ValueError(f"Missing or unsafe source SRT in {path}")
        variants=data.get("variants",[])
        if len(variants)!=4 or {v.get("id") for v in variants}!={"A","B","C","D"}:
            raise ValueError(f"{path.name}: requires exactly variants A/B/C/D")
        if len({v.get("title") for v in variants})!=4:
            raise ValueError(f"{path.name}: variant titles must differ")
        references=data.get("references",[])
        reference_ids={ref.get("id") for ref in references}
        if len(reference_ids)!=len(references):
            raise ValueError(f"{path.name}: duplicate reference ids")
        for variant in variants:
            context=f"{path.name}/{variant['id']}"
            for key in ("angle","title","dek","body","source_note"):
                required_text(variant.get(key),f"{context}/{key}")
            if not isinstance(variant.get("tags"),list) or not all(isinstance(tag,str) and tag.strip() for tag in variant["tags"]):
                raise ValueError(f"{context}: invalid tags")
            if not set(variant.get("reference_ids",[]))<=reference_ids:
                raise ValueError(f"{context}: unknown reference id")
            if len(variant.get("cards",[]))!=4:
                raise ValueError(f"{context}: requires four cards")
            for index,card in enumerate(variant["cards"],1):
                for key in ("eyebrow","headline","intro","takeaway"):
                    required_text(card.get(key),f"{context}/{index}/{key}")
                if len(card.get("points",[]))!=3:
                    raise ValueError(f"{context}/{index}: requires three points")
                for point in card["points"]:
                    for key in ("label","text"):
                        required_text(point.get(key),f"{context}/{index}/point/{key}")
        sources.append((path,data))
    if not sources:
        raise ValueError(f"No reviewed video-*.json themes found in {directory}")
    inventory_path=directory/"source-inventory.json"
    if inventory_path.is_file():
        inventory=json.loads(inventory_path.read_text(encoding="utf-8"))
        declared=inventory.get("sources",[])
        expected_ids={item.get("video_id") for item in declared}
        actual_ids={data["video_id"] for _,data in sources}
        if len(expected_ids)!=len(declared) or expected_ids!=actual_ids:
            raise ValueError(f"Source inventory mismatch: expected {sorted(expected_ids)}, found {sorted(actual_ids)}")
        actual_counts={"theme_count":len(sources),"variant_count":sum(len(data["variants"]) for _,data in sources),"image_count":sum(len(variant["cards"]) for _,data in sources for variant in data["variants"])}
        for key,value in actual_counts.items():
            if inventory.get(key)!=value:
                raise ValueError(f"Source inventory {key}={inventory.get(key)!r} does not match reviewed content ({value})")
        by_id={data["video_id"]:data for _,data in sources}
        for item in declared:
            source_path=(ROOT/by_id[item["video_id"]]["source_srt"]).resolve()
            if item.get("local_srt") and source_path!=(ROOT/item["local_srt"]).resolve():
                raise ValueError(f"{item['video_id']}: content source differs from inventoried source")
            if item.get("sha256") and hashlib.sha256(source_path.read_bytes()).hexdigest()!=item["sha256"]:
                raise ValueError(f"{item['video_id']}: source subtitle SHA-256 differs from inventory")
    return sources


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(text.rstrip()+"\n",encoding="utf-8")


def variant_markdown(data: dict, variant: dict) -> str:
    parts=[f"# {variant['title']}",f"账号定位：{variant.get('account', variant['id'])}",variant["dek"],variant["body"]," ".join("#"+tag.lstrip("#") for tag in variant["tags"]),"## 图片文案"]
    for number,card in enumerate(variant["cards"],1):
        parts += [f"### {number:02d} · {card['headline'].replace(chr(10),' ')}",card["intro"]]
        parts += [f"- **{point['label']}**：{point['text']}" for point in card["points"]]
        parts += [f"行动：{card['takeaway']}"]
    parts += ["## 来源与编辑范围",variant["source_note"],f"源字幕：`{data['source_srt']}`；范围：{data['source_range']}"]
    for ref in data.get("references",[]):
        if ref["id"] in variant.get("reference_ids",[]):
            parts += [f"- [{ref['title']}]({ref['url']})：{ref['supports']}（{ref.get('verification','待核对')}）"]
    return "\n\n".join(parts)


def variant_sources(data: dict, variant: dict) -> str:
    parts=[f"# 来源说明 · {variant['title']}",f"原视频主题：{data['topic']}。字幕文件：`{data['source_srt']}`；时间范围：{data['source_range']}。",variant["source_note"],"## 文字依据"]
    references=[ref for ref in data.get("references",[]) if ref["id"] in variant.get("reference_ids",[])]
    parts.extend(f"- **{ref['id']} [{ref['title']}]({ref['url']})**：{ref['supports']}；核对状态：{ref.get('verification','待核对')}。" for ref in references)
    if not references:
        parts.append("本套采用原字幕中的讨论主题与编辑性建议；不将经营类比作为外部事实结论。")
    parts.extend(["## 图片说明","四张信息卡使用本仓库程序绘制的原创几何插图、线条与排版。示意图不是真实门店、产品、客户或测试截图，不使用第三方摄影素材。字体为 Noto CJK（SIL Open Font License），交付中只含渲染后的图片，未重新分发字体文件。","参考资料用于核对文字事实，不代表引用页面或其机构为本图文背书。图中折线仅为原创图解，不是研究数据曲线。若另有网页集合头图，生成方式见对应素材说明。"])
    return "\n\n".join(parts)


def pinned_comment(data: dict, variant: dict) -> str:
    references=[ref for ref in data.get("references",[]) if ref["id"] in variant.get("reference_ids",[])]
    parts=["补充来源：本篇由原视频主题重新整理，操作步骤与示例为编辑性表达；示例不代表真实客户结果。"]
    parts.extend(f"{ref['title']}：{ref['url']}" for ref in references)
    if not references:
        parts.append("本篇以原视频讨论和经营类比为线索；具体取舍需结合自己的成本、客户和工作流程。")
    parts.extend(data.get("public_source_notes",[]))
    parts.append("配图为程序绘制的原创示意图，不使用他人照片或图文截图；图解折线不是实测数据。")
    return "\n\n".join(parts)


def fact_table(all_data: list[dict]) -> str:
    def cell(value):
        return str(value).replace("|","\\|").replace("\n"," ")
    rows=["# 事实回溯表","本表将原视频依据、外部参考资料及其核对状态对应到实际图文。未核实的效果承诺不会因出现来源链接而自动成立；每条资料仅支持表中注明的范围。","| 主题 | 编号 | 来源 / 事实范围 | 可支持的内容 | 核对状态 | 使用的套别 |","|---|---|---|---|---|---|"]
    for data in all_data:
        rows.append("| "+" | ".join(cell(value) for value in [data["video_id"],"字幕",f"`{data['source_srt']}` · {data['source_range']}","原视频话题与讨论线索；编辑建议、示例的边界另见来源说明","仓库字幕快照","A / B / C / D"])+" |")
        for ref in data.get("references",[]):
            variants=" / ".join(variant["id"] for variant in data["variants"] if ref["id"] in variant.get("reference_ids",[]))
            rows.append("| "+" | ".join(cell(value) for value in [data["video_id"],ref["id"],f"[{ref['title']}]({ref['url']})",ref["supports"],ref.get("verification","待核对"),variants or "选题参考"])+" |")
    result = "\n\n".join(rows[:2])+"\n\n"+"\n".join(rows[2:])
    for data in all_data:
        if data.get("fact_checks"):
            result += f"\n\n## {data['video_id']} 逐项核对\n\n"
            result += "| 陈述 | 一手原句 / 计算依据 | 支持范围 | 使用位置 | 核对状态 |\n|---|---|---|---|---|\n"
            for fact in data["fact_checks"]:
                result += "| " + " | ".join(cell(fact.get(key,"")) for key in ("claim","quote","scope","used_on","status")) + " |\n"
            result += "\n### 不采用的说法与修正\n\n" + "\n".join("- "+note for note in data.get("editorial_notes",[]))
    return result


def make_contact_sheet(fonts: Fonts, output: Path, data: dict) -> Path:
    thumb_w,thumb_h=270,360
    margin,header,row_label,gap=26,110,52,16
    sheet=Image.new("RGB",(margin*2+thumb_w*4+gap*3,header+4*(thumb_h+row_label+gap)+margin),"#E8EBEF")
    draw=ImageDraw.Draw(sheet)
    title=f"{data['video_id']} · {data['topic']}"
    font=fonts.get(32,"bold")
    while draw.textlength(title,font=font)>sheet.width-2*margin:
        title=title[:-2]+"…"
    draw.text((margin,30),title,font=font,fill="#203041",anchor="lt")
    for row,variant in enumerate(sorted(data["variants"],key=lambda v:v["id"])):
        y=header+row*(thumb_h+row_label+gap)
        draw.text((margin,y),f"{variant['id']} · {variant.get('account', STYLE_NAMES[variant['id']])} · {variant['title']}",font=fonts.get(25),fill="#35455A",anchor="lt")
        for col in range(4):
            source=output/data["video_id"]/variant["id"]/f"{col+1:02d}.png"
            with Image.open(source) as image:
                thumb=image.resize((thumb_w,thumb_h),Image.Resampling.LANCZOS)
                sheet.paste(thumb,(margin+col*(thumb_w+gap),y+row_label))
    path=output/"预览"/f"{data['video_id']}-总览.jpg"
    path.parent.mkdir(parents=True,exist_ok=True)
    sheet.save(path,quality=91,subsampling=0)
    return path


def build_html(all_data: list[dict]) -> str:
    esc=html.escape
    sections=[]
    themes=len(all_data)
    variants=sum(len(data["variants"]) for data in all_data)
    image_count=sum(len(variant["cards"]) for data in all_data for variant in data["variants"])
    nav="".join(f'<a href="#{data["video_id"]}">{esc(data["topic"])}</a>' for data in all_data)
    for data in all_data:
        entries=[]
        for variant in sorted(data["variants"],key=lambda v:v["id"]):
            base=f"{data['video_id']}/{variant['id']}"
            card_markup="".join(f'<a href="{base}/{i:02d}.png" target="_blank"><img loading="lazy" src="{base}/{i:02d}.png" alt="{esc(variant["cards"][i-1]["headline"].replace(chr(10)," "))}"></a>' for i in range(1,5))
            entries.append(f'''<article class="style-{variant['id']}"><div class="meta">{variant['id']} · {STYLE_NAMES[variant['id']]} · {esc(variant['angle'])}</div><h3>{esc(variant['title'])}</h3><p class="dek">{esc(variant['dek'])}</p><div class="images">{card_markup}</div><div class="downloads"><a href="{base}/标题.txt" download>标题</a><a href="{base}/正文.txt" download>发布正文</a><a href="{base}/置顶评论.txt" download>置顶评论</a><a href="{base}/完整文案.md" download>完整文案</a><a href="{base}/来源.md" download>来源</a></div><details><summary>展开发布正文</summary><pre>{esc(variant['body'])}</pre><p>{esc(' '.join('#'+tag.lstrip('#') for tag in variant['tags']))}</p></details></article>''')
        sections.append(f'<section id="{data["video_id"]}"><div class="section-top">{data["video_id"]} · 4 套图文</div><h2>{esc(data["topic"])}</h2>{"".join(entries)}</section>')
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>小红书图文交付总览</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f3ef;color:#213044;font-family:system-ui,"Noto Sans CJK SC",sans-serif}main{max-width:1440px;margin:auto;padding:48px 32px 100px}header{padding:40px 0 30px;border-bottom:1px solid #ccd3d7}h1{font-size:clamp(30px,4vw,54px);margin:0 0 20px;letter-spacing:-1px}header p{max-width:760px;color:#5c6976;line-height:1.8}nav{display:flex;flex-wrap:wrap;gap:10px;margin:26px 0}a{color:#2856b9;text-decoration:none}nav a,.downloads a{padding:9px 15px;border:1px solid #ccd3d7;border-radius:8px;background:#fff}section{padding-top:54px;scroll-margin-top:24px}.section-top,.meta{font-size:14px;letter-spacing:1px;color:#667487}h2{font-size:34px;margin:12px 0 26px}article{margin:0 0 26px;padding:28px;background:#fff;border-radius:16px;border-left:6px solid #285be7}.style-B{border-color:#b64c31;background:#fcf8ef}.style-C{border-color:#62decb;background:#17283a;color:#edf5fc}.style-D{border-color:#347344;background:#fbfff9}h3{font-size:27px;margin:13px 0}.dek{color:#667487}.style-C .dek,.style-C .meta{color:#b6c7d9}.images{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:25px}.images img{display:block;width:100%;border-radius:6px;box-shadow:0 5px 15px #0001}.downloads{display:flex;flex-wrap:wrap;gap:9px;margin:22px 0}details{padding-top:8px}summary{cursor:pointer}pre{font:inherit;line-height:1.85;white-space:pre-wrap;max-width:850px}.style-C .downloads a{border-color:#466079;background:#23394d;color:#d5e7ff}.toplinks{display:flex;gap:22px;flex-wrap:wrap;font-size:14px}@media(max-width:720px){main{padding:20px 14px 50px}article{padding:18px}.images{grid-template-columns:repeat(2,1fr);gap:10px}h2{font-size:27px}h3{font-size:23px}}
</style><main><header><div class="meta">__COUNTS__</div><h1>把视频内容，整理成可读的图文。</h1><p>每个主题提供四种展开角度，每套含四张 1080 × 1440 小红书竖版信息卡。点击图片查看原图；标题、正文及来源说明均可单独打开。此总览可离线使用。</p>__HERO__<div class="toplinks"><a href="发布清单.csv" download>下载发布清单</a><a href="来源与改写说明.md">来源与改写说明</a><a href="README.md">使用说明</a></div><nav>'''+nav+'</nav></header>'+"".join(sections)+"</main></html>"
    return page.replace("__COUNTS__",f"{themes} 个视频主题 / {variants} 套独立文案 / {image_count} 张图片")


def source_notes(all_data: list[dict]) -> str:
    parts=["# 来源与改写说明",f"本批次以仓库中 {len(all_data)} 个视频主题的校订字幕为选题依据，重新组织为图文；各主题的时间轴类型见对应来源范围。卡片中的建议是编辑性整理；示例不是已发生的客户案例。信息卡图像由本项目用原创几何构图与矢量线条绘制，不使用他人图文截图。本批次未使用第三方摄影图；网页集合头图如有提供，其生成方式单独列入素材清单。",
           "每主题四套分别改变讨论问题、信息顺序、行动任务、例子与视觉布局。此交付不承诺平台的查重、推荐或 AI 引用结果；发布前请按自己的实际经验补充、核对适用信息。",
           "画面使用对应主题的原创几何图解；折线与图标仅用于解释概念，不冒充实测数据或研究原图。字体使用 Noto CJK；渲染检查包括字体字符覆盖、文字框边界、输出尺寸及解码。预览图仅供挑选，发布使用套内原尺寸 PNG。"]
    for data in all_data:
        parts.extend([f"## {data['video_id']} · {data['topic']}",f"字幕：`{data['source_srt']}`；时间范围：{data['source_range']}","### 对原视频说法的处理"])
        parts.extend("- "+note for note in data.get("editorial_notes",[]))
        parts.append("### 四套改写范围")
        parts.extend(f"- **{v['id']} / {v['angle']} / {v['title']}**：{v['source_note']}" for v in sorted(data["variants"],key=lambda v:v["id"]))
        parts.append("### 参考资料与核对状态")
        parts.extend(f"- **{r['id']} [{r['title']}]({r['url']})**：{r['supports']}。核对状态：{r.get('verification','待核对')}。" for r in data.get("references",[]))
    return "\n\n".join(parts)


def main() -> int:
    args=parse_args()
    output=args.output_dir.expanduser().resolve()
    if output.exists():
        raise ValueError(f"Refusing existing output path: {output}; choose a fresh directory")
    sources=load_sources(args.input_dir)
    fonts=Fonts(args.font_dir)
    # Validate all card glyphs before creating output.
    for _,data in sources:
        for variant in data["variants"]:
            for card in variant["cards"]:
                texts=[card[k] for k in ("eyebrow","headline","intro","takeaway")]
                texts.extend(value for point in card["points"] for value in point.values())
                for text in texts:
                    fonts.check(text)
                    if variant["id"]=="B": fonts.check(text,"serif")
    output.mkdir(parents=True)
    rows=[]
    layout_checks=[]
    all_data=[data for _,data in sources]
    for source,data in sources:
        for variant in sorted(data["variants"],key=lambda v:v["id"]):
            folder=output/data["video_id"]/variant["id"]
            folder.mkdir(parents=True)
            write_text(folder/"标题.txt",variant["title"])
            if variant.get("account"):
                write_text(folder/"账号定位.txt", variant["account"])
            tags=" ".join("#"+tag.lstrip("#") for tag in variant["tags"])
            write_text(folder/"正文.txt",variant["body"]+"\n\n"+tags)
            write_text(folder/"完整文案.md",variant_markdown(data,variant))
            write_text(folder/"置顶评论.txt",pinned_comment(data,variant))
            write_text(folder/"来源.md",variant_sources(data,variant))
            for index,card in enumerate(variant["cards"],1):
                path=folder/f"{index:02d}.png"
                boxes=render_card(fonts,data,variant,card,index,path)
                layout_checks.append({"image":path.relative_to(output).as_posix(),"size":[WIDTH,HEIGHT],"glyphs":"passed","text_bounds":"passed","minimum_font_px":min(box['font_px'] for box in boxes),"body_font_floor_px":30,"text_frames":len(boxes)})
            rows.append({"视频":data["video_id"],"主题":data["topic"],"方案":variant["id"],"切入角度":variant["angle"],"视觉风格":STYLE_NAMES[variant["id"]],"发布标题":variant["title"],"图片数量":4,"图片目录":folder.relative_to(output).as_posix(),"正文文件":(folder/"正文.txt").relative_to(output).as_posix(),"来源时间":data["source_range"],"发布状态":"待发布"})
            print(f"Rendered {data['video_id']}/{variant['id']}: 4 PNG",flush=True)
        make_contact_sheet(fonts,output,data)
        snapshot=output/"来源"/source.name
        snapshot.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,snapshot)
        shutil.copyfile(ROOT/data["source_srt"],snapshot.with_suffix(".srt"))
    for provenance_name in ("SOURCE_MAP.md","source-inventory.json"):
        provenance=args.input_dir/provenance_name
        if provenance.is_file():
            shutil.copyfile(provenance,output/"来源"/provenance_name)
    with (output/"发布清单.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    hero_source=args.input_dir/"assets/collection-hero.jpg"
    hero_html=""
    if hero_source.is_file():
        (output/"assets").mkdir()
        shutil.copyfile(hero_source,output/"assets/collection-hero.jpg")
        hero_note=hero_source.parent/"来源说明.md"
        if hero_note.is_file():
            shutil.copyfile(hero_note,output/"assets/来源说明.md")
        hero_html='<figure style="margin:25px 0 30px"><img src="assets/collection-hero.jpg" alt="知识内容制作与门店信息的原创概念插画" style="width:min(100%,720px);height:auto;display:block;border-radius:14px"><figcaption style="color:#667487;font-size:13px;margin-top:9px">原创 AI 概念插画 · 非真实场景照片</figcaption></figure>'
    write_text(output/"index.html",build_html(all_data).replace("__HERO__",hero_html))
    write_text(output/"来源与改写说明.md",source_notes(all_data))
    write_text(output/"research/事实表.md",fact_table(all_data))
    copy_sections = []
    for data in all_data:
        for variant in sorted(data["variants"], key=lambda item: item["id"]):
            copy_sections.append("\n".join([
                f"【{variant.get('account', variant['id'])}】",
                "标题：" + variant["title"], "", variant["body"], "",
                " ".join("#" + tag.lstrip("#") for tag in variant["tags"]),
            ]))
    write_text(output/"四账号发布文案.txt", "\n\n────────────\n\n".join(copy_sections))
    write_text(output/"README.md",f"""# {len(sources)} 个视频主题 · {len(rows)} 套小红书图文交付

- 共 {len(sources)} 个主题、{len(rows)} 套文案、{len(layout_checks)} 张原创排版图片；每套 4 张 PNG，尺寸 1080 × 1440（3:4）。
- 解压后用浏览器打开 `index.html`，离线浏览全部图文；点击缩略图看原图。
- 主题编号下的 `A/` 至 `D/` 文件夹中：`标题.txt`、`正文.txt` 可直接复制；`01.png` 至 `04.png` 按顺序上传；`完整文案.md` 含图片文字及来源。
- 每套还有可发布的 `置顶评论.txt` 与单独的 `来源.md`；`research/事实表.md` 将依据、支持范围、核对状态与使用套别对应起来。
- 同一主题 A 为蓝白工具书、B 为暖纸编辑手记、C 为深色技术排查、D 为绿色执行清单。每套角度、正文、卡片措辞和构图均不同。
- `发布清单.csv` 使用 UTF-8 BOM，可在表格软件中打开并填写发布状态。
- `预览/` 为按主题排列的联系表，用于挑选，不用于正式发布。
- `来源/` 保留本批次 JSON 与原时间轴字幕快照；`来源与改写说明.md` 记录改写边界及引用核对状态。
- `manifest.json` 列出文件 SHA-256、尺寸、字体信息和排版检查；`report.json` 是打包器读取的明确交付名单。
- `素材清单.json` 记录本批次图片的生成方式、路径和 SHA-256；信息卡是程序绘制的原创示意图；网页封面如有提供，其生成方式单独记录。

发布前请核对你自己的产品、门店或文档事实。示例场景不能当作真实客户案例；不同文案与视觉不代表平台查重或传播结果保证。

## 重新生成

在仓库安装 `requirements-graphics.txt` 与 Noto CJK 字体后，运行：

```bash
.venv/bin/python scripts/render_graphic_posts.py --input-dir {args.input_dir.as_posix()} --output-dir outputs/graphic-posts-new
.venv/bin/python scripts/package_result.py outputs/graphic-posts-new
```

输出目录必须全新。无 GPU、无外部图片、无网页网络依赖。图面正文最低 30 px，辅助文字最低 28 px；字体来自 Noto CJK（SIL Open Font License），字体文件未随交付重新分发。
""")
    counts={"themes":len(sources),"variants":len(rows),"images":len(layout_checks)}
    assets=[]
    for path in sorted(output.rglob("*")):
        if path.is_file() and path.suffix.lower() in (".png",".jpg"):
            relative=path.relative_to(output).as_posix()
            kind="contact_sheet" if relative.startswith("预览/") else ("ai_concept_illustration" if relative.startswith("assets/") else "original_programmatic_infographic")
            assets.append({"path":relative,"kind":kind,"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"photographic_evidence":False})
    write_text(output/"素材清单.json",json.dumps({"schema_version":1,"assets":assets},ensure_ascii=False,indent=2))
    files=[]
    for path in sorted(output.rglob("*")):
        if path.is_file():
            item={"path":path.relative_to(output).as_posix(),"bytes":path.stat().st_size,"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
            if path.suffix.lower() in (".png",".jpg"):
                with Image.open(path) as image: item["dimensions"]=list(image.size)
            files.append(item)
    manifest={"schema_version":1,"kind":"graphic_posts","counts":counts,"image_dimensions":[WIDTH,HEIGHT],"fonts":{name:path.name for name,path in fonts.paths.items()},"files":files,"layout_checks":layout_checks,"hash_scope":"All deliverables except manifest.json and report.json; those two inventory files do not hash themselves."}
    write_text(output/"manifest.json",json.dumps(manifest,ensure_ascii=False,indent=2))
    deliverables=sorted([item["path"] for item in files]+["manifest.json","report.json"])
    write_text(output/"report.json",json.dumps({"status":"completed","kind":"graphic_posts","deliverables":deliverables,"counts":counts},ensure_ascii=False,indent=2))
    print(json.dumps({"status":"completed","output_dir":str(output),"counts":counts,"deliverable_files":len(deliverables)},ensure_ascii=False))
    return 0


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError,KeyError,TypeError,json.JSONDecodeError) as error:
        print(f"Graphic render failed: {error}",file=sys.stderr)
        raise SystemExit(1)
