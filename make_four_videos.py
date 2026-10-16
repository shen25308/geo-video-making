#!/usr/bin/env python3
"""固定流程：剪掉确认的长静音 → 拼接母版 → 四版完整视频。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "studio"))
import backgrounds
import render_cards
from captions import write_srt
from caption_position import infer_caption_position
from stitching import prepare_master
from make_video import style_for
from scripts.video_names import expected_files, parse_start_number


@dataclass(frozen=True)
class Variant:
    background: str | None
    style: str
    speed: float
    mirror: bool


VARIANTS = (
    Variant(None, "plain", 1.0, False),
    Variant("现代办公室", "comic", 0.88, True),
    Variant("暖色书房", "bubble", 0.93, True),
    Variant("绿植空间", "electric", 0.96, True),
)


def fixed_style(name: str) -> dict:
    """Reuse the approved historical artwork, independent of source folders."""
    styles = json.loads((ROOT / "studio/four_video_styles.json").read_text(encoding="utf-8"))
    return {**render_cards.DEFAULTS, **style_for(name), **deepcopy(styles[name])}


def check_video(path: Path, width: int, height: int, duration: float) -> dict:
    info, actual_w, actual_h, actual_d = render_cards._probe(path, "ffprobe")
    audio = [s for s in info["streams"] if s.get("codec_type") == "audio"]
    if (actual_w, actual_h) != (width, height) or abs(actual_d - duration) > 0.25:
        raise RuntimeError(f"成片尺寸或时长不正确：{path.name}")
    if len(audio) != 1 or abs(float(audio[0].get("duration", 0)) - actual_d) > 0.25:
        raise RuntimeError(f"成片音轨缺失或音画时长不匹配：{path.name}")
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-i", str(path),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], check=True)
    return {"duration": actual_d, "width": actual_w, "height": actual_h, "decode_passed": True}


def build_four(sources: list[Path], output_dir: Path, *, start_number: int,
               caption_y: float | None = None) -> Path:
    start_number = parse_start_number(start_number)
    filenames = expected_files(start_number)
    sources = [s.expanduser().resolve() for s in sources]
    if not sources or any(not p.is_file() for p in sources):
        raise ValueError("请按拼接顺序提供存在的原视频")
    subtitles = [p.with_suffix(".srt") for p in sources]
    if any(not p.is_file() for p in subtitles):
        raise ValueError("每段原视频都需要同名的原片时间轴校对字幕 .srt")
    if caption_y is not None and (not math.isfinite(caption_y) or not 0 < caption_y < 1):
        raise ValueError("caption-y 必须是 0–1 之间的有限数字")
    output = output_dir.expanduser().resolve()
    work = output.parent / f".{output.name}.work"
    if output.exists() or work.exists():
        raise FileExistsError("输出目录或对应工作目录已存在，请使用新的 --output-dir")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RuntimeError(f"缺少 {tool}，请先运行 scripts/setup_cloud.sh")
    backgrounds.runtime()
    styles = {v.style: fixed_style(v.style) for v in VARIANTS}
    for v in VARIANTS:
        render_cards._font(styles[v.style])
        if v.background:
            backgrounds.options({"background": {"enabled": True,
                "image": str(ROOT / "studio/背景素材" / f"{v.background}.png")}})
    work.mkdir(parents=True, exist_ok=False)
    staging = work / "final"
    staging.mkdir()
    report = {"status": "running", "sources": [str(p) for p in sources], "variants": [],
              "start_number": start_number,
              "visual_review": "not implied by technical checks"}
    started = time.monotonic()
    try:
        print("1/3 按顺序剪辑并拼接共同母版…", flush=True)
        master, cues, edit_report = prepare_master(sources, subtitles, work)
        report["edit"] = edit_report
        write_srt(cues, work / "master.srt")
        _, width, height, duration = render_cards._probe(master, "ffprobe")
        for number, variant in enumerate(VARIANTS, 1):
            filename = filenames[number - 1]
            print(f"2/3 生成第 {number}/4 版：{filename}（{variant.speed:g} 倍速）", flush=True)
            style = styles[variant.style]
            if caption_y is not None:
                style["caption_y_override"] = caption_y
            position, placement_report = infer_caption_position(master, width, height, cues, style)
            style.update(position)
            source = master
            bg_report = None
            if variant.background:
                source = work / f"background-{number}.mp4"
                config = {"background": {"enabled": True,
                    "image": str(ROOT / "studio/背景素材" / f"{variant.background}.png")}}
                bg_report = backgrounds.replace(master, source, config)
            path = staging / filename
            render_cards.render_video(source, cues, path, style, "ffmpeg", "ffprobe",
                                      mirror=variant.mirror, speed=variant.speed)
            checks = check_video(path, width, height, duration / variant.speed)
            write_srt([dict(c, start=c["start"] / variant.speed, end=c["end"] / variant.speed)
                       for c in cues], work / f"{path.stem}.srt")
            report["variants"].append({"filename": filename, "speed": variant.speed,
                "mirror": variant.mirror, "style": style, "placement": placement_report,
                "background": bg_report, **checks})
        if sorted(p.name for p in staging.iterdir()) != sorted(filenames):
            raise RuntimeError("成片目录必须且只能包含固定四个 MP4")
        # The delivery directory becomes visible only after every variant passed.
        if output.exists():
            raise FileExistsError(f"输出目录已存在，未覆盖：{output}")
        staging.rename(output)
        report["status"] = "completed"
        print(f"3/3 四版完整视频已通过技术检查：{output}", flush=True)
        return output
    except Exception as exc:
        report.update(status="failed", error=str(exc))
        raise
    finally:
        report["wall_seconds"] = round(time.monotonic() - started, 3)
        (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", type=Path, help="按顺序拼接的原片；每段须有同名 .srt")
    parser.add_argument("--output-dir", type=Path, required=True, help="新的交付目录，只放四个 MP4")
    parser.add_argument("--start-number", type=parse_start_number, required=True,
                        help="用户指定的批次正整数；生成 N.1.mp4 至 N.4.mp4，交付为 N.zip")
    parser.add_argument("--caption-y", type=float, help="人脸无法定位时显式指定字幕中心高度比例")
    args = parser.parse_args(argv)
    build_four(args.sources, args.output_dir, start_number=args.start_number, caption_y=args.caption_y)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
