#!/usr/bin/env python3
"""Side-by-side review video of two or more renders of the same clip.

Each panel gets a caption bar; the audio comes from the first input. This is
for review only: deliver the individual renders, not the comparison.

  .venv/bin/python scripts/compare_videos.py outputs/a/video.mp4 outputs/b/video.mp4 \
      --labels 认可基准 增强合成 --output outputs/compare/compare.mp4
"""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studio"))
from render_cards import _font, _probe  # noqa: E402


def label_png(text, width, height, path, font_path, font_index):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (width, height), "#141414")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_path, int(height * 0.55), index=font_index)
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - box[2] + box[0]) / 2 - box[0], (height - box[3] + box[1]) / 2 - box[1]),
              text, font=font, fill="#FFFFFF")
    image.save(path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("videos", nargs="+", type=Path)
    p.add_argument("--labels", nargs="+", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--panel-width", type=int, default=540, help="每个画面的宽度（偶数像素）")
    a = p.parse_args()
    if len(a.videos) < 2 or len(a.videos) != len(a.labels):
        p.error("至少两个视频，且标签数量与视频数量一致")
    if a.output.exists():
        p.error(f"输出已存在：{a.output}")
    sizes = [_probe(v, "ffprobe")[1:3] for v in a.videos]
    if len(set(sizes)) != 1:
        p.error(f"画幅不一致：{sizes}")
    w, h = sizes[0]
    pw = a.panel_width // 2 * 2
    ph = round(h * pw / w / 2) * 2
    bar = max(40, pw // 12 // 2 * 2)
    font_path, font_index = _font({})
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        inputs, graph = [], []
        for i, (video, text) in enumerate(zip(a.videos, a.labels)):
            png = Path(scratch) / f"label{i}.png"
            label_png(text, pw, bar, png, font_path, font_index)
            inputs += ["-i", str(video)]
        for i in range(len(a.videos)):
            inputs += ["-loop", "1", "-i", str(Path(scratch) / f"label{i}.png")]
        n = len(a.videos)
        for i in range(n):
            graph.append(f"[{i}:v]scale={pw}:{ph}:flags=lanczos,setsar=1[v{i}];"
                         f"[{n + i}:v]setsar=1[l{i}];[l{i}][v{i}]vstack=shortest=1[p{i}]")
        graph.append("".join(f"[p{i}]" for i in range(n)) + f"hstack=inputs={n}:shortest=1,format=yuv420p[out]")
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *inputs, "-filter_complex", ";".join(graph),
                        "-map", "[out]", "-map", "0:a?", "-c:v", "libx264", "-crf", "18", "-preset", "fast",
                        "-c:a", "aac", "-shortest", "-movflags", "+faststart", "-n", str(a.output)], check=True)
    print(a.output)


if __name__ == "__main__":
    main()
