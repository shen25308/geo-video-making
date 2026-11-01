#!/usr/bin/env python3
"""Render one unchanged source plus the three studio presets and package them."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = (
    ("office-comic-097", "办公室漫画版", "office", "comic", 0.97),
    ("study-bubble-093", "书房气泡版", "study", "bubble", 0.93),
    ("plants-electric-088", "绿植青橙版", "plants", "electric", 0.88),
)
BACKGROUNDS = {
    "office": ROOT / "studio/背景素材/现代办公室.png",
    "study": ROOT / "studio/背景素材/暖色书房.png",
    "plants": ROOT / "studio/背景素材/绿植空间.png",
}


def save(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON 必须是对象：{path}")
    return value


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def resolve_mode(explicit: str | None, production: dict, approve: bool) -> str:
    if production.get("schema") != 1:
        raise ValueError("production.json 需要 schema: 1")
    mode = explicit or production.get("mode")
    if mode not in {"preview", "full"}:
        raise ValueError("请通过 --mode 或 production.json 明确选择 preview/full")
    if mode == "full" and not (approve and production.get("preview_approved") is True):
        raise ValueError("全片需要真实预览确认记录及 --approve-preview；请先制作并查看预览")
    return mode


def validate_review(production: dict, source: Path) -> None:
    review = production.get("preview_review")
    if not isinstance(review, dict) or not isinstance(review.get("note"), str) or not review["note"].strip():
        raise ValueError("全片需要 preview_review.note 记录真实用户反馈")
    if review.get("source_sha256") != digest(source):
        raise ValueError("预览确认的原片与当前原片不同；请重新确认本次预览")
    expected = {name: digest(path) for name, path in BACKGROUNDS.items()}
    if review.get("background_sha256") != expected:
        raise ValueError("预览确认的背景与当前三套背景不同；请重新确认本次预览")


def command(source_dir: Path, output: Path, variant: tuple, mode: str) -> list[str]:
    name, _, background, style, speed = variant
    args = [sys.executable, str(ROOT / "make_video.py"), str(source_dir / "source.mp4"),
            "--srt", str(source_dir / "source.srt"), "--output-dir", str(output),
            "--background", background, "--style", style, "--speed", str(speed),
            "--mirror", "--style-json", str(source_dir / "styles" / f"{name}.json"),
            "--mode", mode]
    if mode == "preview":
        args += ["--seconds", "8"]
    else:
        args.append("--approve-preview")
    return args


def probe(path: Path) -> dict:
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
    ]))
    video = next(s for s in info["streams"] if s.get("codec_type") == "video")
    audio = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    duration = float(video.get("duration") or info["format"]["duration"])
    return {"width": video["width"], "height": video["height"], "duration": duration,
            "video_codec": video["codec_name"], "audio_codec": audio.get("codec_name") if audio else None,
            "audio_duration": float(audio.get("duration") or info["format"]["duration"]) if audio else None}


def copy_original(source: Path, destination: Path) -> dict:
    shutil.copyfile(source, destination)
    sha = digest(source)
    if digest(destination) != sha:
        raise RuntimeError("原片复制校验失败")
    return {"status": "completed", "mode": "assembled_original", "preview": False,
            "output": destination.name, "speed": 1.0, "mirror": False,
            "background": "original", "subtitles_burned": False,
            "source_sha256": sha, "copy_sha256_verified": True, **probe(destination)}


def retime_review(review: dict, speed: float, limit: float) -> dict:
    result = deepcopy(review)
    result.update(speed=speed, output_source_seconds=limit)
    for phrase in result.get("unclear_phrases", []):
        start, end = float(phrase["source_start"]), float(phrase["source_end"])
        visible = start < limit and end > 0
        phrase.update(included_in_output=visible,
                      rendered_start=max(0, start) / speed if visible else None,
                      rendered_end=min(end, limit) / speed if visible else None)
    return result


def render(source_dir: Path, output: Path, mode: str, production: dict) -> Path:
    source, subtitles = source_dir / "source.mp4", source_dir / "source.srt"
    required = [source, subtitles] + [source_dir / "styles" / f"{v[0]}.json" for v in VARIANTS]
    for path in required:
        if not path.is_file():
            raise ValueError(f"缺少输入：{path}")
    if output == source_dir or source_dir in output.parents:
        raise ValueError("输出目录不能位于源素材目录内")
    if mode == "full":
        validate_review(production, source)
    original_info = probe(source)
    output.mkdir(parents=True, exist_ok=False)
    delivery = output / "delivery"
    delivery.mkdir()
    batch = {"status": "running", "mode": mode, "preview": mode == "preview",
             "expected_video_count": 4, "videos": []}
    review_path = source_dir / "subtitle-review.json"
    review = read_json(review_path) if review_path.is_file() else None
    try:
        original = copy_original(source, delivery / "01-original.mp4")
        original["label"] = "合并原片（完整，未变速、未镜像、未烧录字幕）"
        save(delivery / "01-original.report.json", original)
        batch["videos"].append(original)
        shutil.copyfile(subtitles, delivery / "source.srt")
        for filename in ("edit-decisions.json", "transcript.txt"):
            if (source_dir / filename).is_file():
                shutil.copyfile(source_dir / filename, delivery / filename)
        if review is not None:
            save(delivery / "source.subtitle-review.json", retime_review(review, 1, original_info["duration"]))
        for number, variant in enumerate(VARIANTS, 2):
            name, label, background, style, speed = variant
            job = output / name
            subprocess.run(command(source_dir, job, variant, mode), check=True, cwd=ROOT)
            report = read_json(job / "report.json")
            if report.get("status") != "completed" or not report.get("decode_passed"):
                raise RuntimeError(f"{name} 未完成或解码检查未通过")
            if report.get("preview") != (mode == "preview"):
                raise RuntimeError(f"{name} 的实际制作模式与本批不一致")
            actual = probe(job / "video.mp4")
            limit = min(8, original_info["duration"]) if mode == "preview" else original_info["duration"]
            if (actual["width"], actual["height"]) != (original_info["width"], original_info["height"]):
                raise RuntimeError(f"{name} 尺寸不符")
            if abs(actual["duration"] - limit / speed) > 0.3:
                raise RuntimeError(f"{name} 时长不符")
            if original_info["audio_codec"] and (not actual["audio_codec"] or abs(actual["audio_duration"] - actual["duration"]) > 0.15):
                raise RuntimeError(f"{name} 音轨或音视频时长检查失败")
            stem = f"{number:02d}-{name}"
            shutil.copyfile(job / "video.mp4", delivery / f"{stem}.mp4")
            shutil.copyfile(job / "video.srt", delivery / f"{stem}.srt")
            report.update(output=f"{stem}.mp4", rendered_subtitles=f"{stem}.srt",
                          label=label + ("（前8秒预览）" if mode == "preview" else "（完整）"),
                          background_preset=background, subtitle_style=style, media_checks=actual)
            if review is not None:
                filename = f"{stem}.subtitle-review.json"
                save(delivery / filename, retime_review(review, speed, limit))
                report["subtitle_review_file"] = filename
            save(delivery / f"{stem}.report.json", report)
            batch["videos"].append(report)
        files = sorted(delivery.glob("*.mp4"))
        if len(files) != 4 or len(batch["videos"]) != 4:
            raise RuntimeError("交付包必须恰好包含4个视频")
        batch.update(status="completed", video_count=4,
                     description="1份完整合并原片＋3份前8秒预览，尚不是三套完整成片" if mode == "preview" else "1份完整合并原片＋3份完整处理版",
                     source_timeline="source.srt 使用合并原片时间轴；每版编号SRT使用对应输出时间轴",
                     visual_review="预览和技术检查不能自动代表用户视觉批准")
        (delivery / "说明.txt").write_text(batch["description"] + "\n\n"
            "01-original.mp4：原背景、原声、1倍速、不镜像、不烧录字幕。\n"
            "02：办公室、漫画字幕、0.97倍速。\n03：书房、气泡字幕、0.93倍速。\n"
            "04：绿植、青橙字幕、0.88倍速。三个处理版均保留原声并镜像。\n\n"
            "source.srt 是合并原片时间轴；编号SRT对应各输出视频。字幕复核记录中的模糊术语保留原声，字幕仅展示能确认的内容。\n",
            encoding="utf-8")
        save(delivery / "report.json", batch)
        subprocess.run([sys.executable, str(ROOT / "scripts/package_result.py"), str(delivery)], check=True, cwd=ROOT)
        archive = delivery.with_suffix(".zip")
        with ZipFile(archive) as packed:
            if packed.testzip() is not None or len([n for n in packed.namelist() if n.endswith(".mp4")]) != 4:
                raise RuntimeError("ZIP 完整性或视频数量检查失败")
        batch["archive"] = str(archive)
        save(output / "report.json", batch)
        return archive
    except Exception as exc:
        batch.update(status="failed", error=str(exc))
        save(output / "report.json", batch)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=ROOT / "examples/video-08")
    parser.add_argument("--output-dir", type=Path, required=True, help="必须为新的目录")
    parser.add_argument("--mode", choices=("preview", "full"), help="省略时读取 production.json")
    parser.add_argument("--approve-preview", action="store_true", help="仅在本次三套预览已获用户确认时使用")
    args = parser.parse_args(argv)
    try:
        source_dir = args.source_dir.expanduser().resolve()
        production = read_json(source_dir / "production.json")
        mode = resolve_mode(args.mode, production, args.approve_preview)
        archive = render(source_dir, args.output_dir.expanduser().resolve(), mode, production)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(f"完成：{archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
