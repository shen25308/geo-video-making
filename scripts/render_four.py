#!/usr/bin/env python3
"""Deliver four captioned videos, keeping production metadata outside the package."""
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "studio"))
from captions import read_srt
from make_video import style_for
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


def original_command(source_dir: Path, output: Path) -> list[str]:
    return [sys.executable, str(ROOT / "make_video.py"), str(source_dir / "source.mp4"),
            "--srt", str(source_dir / "source.srt"), "--output-dir", str(output),
            "--background", "none", "--style", "comic", "--speed", "1.0", "--no-mirror",
            "--style-json", str(source_dir / "styles/office-comic-097.json"), "--mode", "full"]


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


def expected_style(source_dir: Path, variant: tuple) -> dict:
    settings = style_for(variant[3])
    settings.update(read_json(source_dir / "styles" / f"{variant[0]}.json"))
    return settings


def validate_result(video: Path, rendered_srt: Path, source_srt: Path,
                    original_info: dict, speed: float, mode: str, report: dict) -> dict:
    if report.get("status") != "completed" or report.get("decode_passed") is not True:
        raise ValueError(f"制作未完成或未通过解码检查：{video}")
    if report.get("mode") != mode or report.get("preview") is not (mode == "preview"):
        raise ValueError(f"制作模式不符：{video}")
    actual = probe(video)
    limit = min(8, original_info["duration"]) if mode == "preview" else original_info["duration"]
    if (actual["width"], actual["height"]) != (original_info["width"], original_info["height"]):
        raise ValueError(f"尺寸不符：{video}")
    if abs(actual["duration"] - limit / speed) > 0.3:
        raise ValueError(f"时长不符：{video}")
    if original_info["audio_codec"] and (not actual["audio_codec"] or abs(actual["audio_duration"] - actual["duration"]) > 0.15):
        raise ValueError(f"音轨或音视频时长检查失败：{video}")
    expected = [dict(c, end=min(c["end"], limit)) for c in read_srt(source_srt) if c["start"] < limit]
    cues = read_srt(rendered_srt)
    if len(cues) != len(expected):
        raise ValueError(f"字幕数量不符：{rendered_srt}")
    for source, rendered in zip(expected, cues):
        if (source["text"] != rendered["text"] or
                abs(source["start"] / speed - rendered["start"]) > 0.002 or
                abs(source["end"] / speed - rendered["end"]) > 0.002):
            raise ValueError(f"字幕文字或时间映射不符：{rendered_srt}")
    return actual


def validated_reuse(source_dir: Path, reuse_dir: Path, original_info: dict) -> dict:
    """Accept only a matching, successful full delivery with its provenance reports."""
    batch = read_json(reuse_dir / "report.json")
    if (batch.get("status") != "completed" or batch.get("mode") != "full" or
            batch.get("preview") is not False or batch.get("video_count") != 4):
        raise ValueError("复用目录必须是成功的四视频全片交付，且保留制作报告")
    source_sha = digest(source_dir / "source.mp4")
    original = read_json(reuse_dir / "01-original.report.json")
    if (original.get("status") != "completed" or original.get("source_sha256") != source_sha or
            digest(reuse_dir / "01-original.mp4") != source_sha):
        raise ValueError("复用目录的原片与本次原片不一致")
    if digest(reuse_dir / "source.srt") != digest(source_dir / "source.srt"):
        raise ValueError("复用目录的原片字幕已变化，不能复用烧录字幕的视频")
    reused = {}
    for number, variant in enumerate(VARIANTS, 2):
        name, _, background, style, speed = variant
        stem = f"{number:02d}-{name}"
        video, srt = reuse_dir / f"{stem}.mp4", reuse_dir / f"{stem}.srt"
        report = read_json(reuse_dir / f"{stem}.report.json")
        bg = report.get("background")
        if not isinstance(bg, dict):
            raise ValueError(f"复用视频缺少背景制作记录：{name}")
        config = bg.get("config")
        if (not isinstance(config, dict) or config.get("source_sha256") != source_sha or
                bg.get("background_sha256") != digest(BACKGROUNDS[background])):
            raise ValueError(f"复用视频的源片或背景不一致：{name}")
        if (report.get("background_preset") != background or report.get("subtitle_style") != style or
                report.get("speed") != speed or report.get("mirror") is not True or
                report.get("style") != expected_style(source_dir, variant) or
                report.get("output") != video.name or report.get("rendered_subtitles") != srt.name):
            raise ValueError(f"复用视频的样式或制作参数不一致：{name}")
        actual = validate_result(video, srt, source_dir / "source.srt", original_info, speed, "full", report)
        reused[name] = (video, srt, report, actual)
    return reused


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


def render(source_dir: Path, output: Path, mode: str, production: dict,
           reuse_dir: Path | None = None) -> Path:
    source, subtitles = source_dir / "source.mp4", source_dir / "source.srt"
    required = [source, subtitles] + [source_dir / "styles" / f"{v[0]}.json" for v in VARIANTS]
    for path in required:
        if not path.is_file():
            raise ValueError(f"缺少输入：{path}")
    if output == source_dir or source_dir in output.parents:
        raise ValueError("输出目录不能位于源素材目录内")
    if output.exists():
        raise FileExistsError(f"输出目录已存在：{output}")
    if mode == "full":
        validate_review(production, source)
    original_info = probe(source)
    source_sha = digest(source)
    reused = {}
    if reuse_dir is not None:
        if mode != "full":
            raise ValueError("--reuse-dir 仅支持复用完整成片")
        if output == reuse_dir or reuse_dir in output.parents:
            raise ValueError("输出目录不能位于复用素材目录内")
        reused = validated_reuse(source_dir, reuse_dir, original_info)
    output.mkdir(parents=True, exist_ok=False)
    delivery = output / "delivery"
    delivery.mkdir()
    reports = output / "reports"
    reports.mkdir()
    batch = {"status": "running", "mode": mode, "preview": mode == "preview",
             "expected_video_count": 4, "videos": []}
    review_path = source_dir / "subtitle-review.json"
    review = read_json(review_path) if review_path.is_file() else None
    try:
        first_job = output / "original-captioned"
        subprocess.run(original_command(source_dir, first_job), check=True, cwd=ROOT)
        original = read_json(first_job / "report.json")
        actual = validate_result(first_job / "video.mp4", first_job / "video.srt", subtitles,
                                 original_info, 1.0, "full", original)
        if original.get("speed") != 1.0 or original.get("mirror") is not False:
            raise RuntimeError("原背景字幕版意外改变了速度或镜像设置")
        shutil.copyfile(first_job / "video.mp4", delivery / "01-original-captioned.mp4")
        shutil.copyfile(first_job / "video.srt", reports / "01-original-captioned.srt")
        original.update(output="01-original-captioned.mp4", label="原背景字幕版（完整，1倍速、不镜像）",
                        background_preset="none", subtitles_burned=True, source_sha256=source_sha,
                        media_checks=actual, rendered_subtitles="reports/01-original-captioned.srt")
        save(reports / "01-original-captioned.report.json", original)
        batch["videos"].append(original)
        shutil.copyfile(subtitles, reports / "source.srt")
        for filename in ("edit-decisions.json", "transcript.txt"):
            if (source_dir / filename).is_file():
                shutil.copyfile(source_dir / filename, reports / filename)
        if review is not None:
            save(reports / "source.subtitle-review.json", retime_review(review, 1, original_info["duration"]))
        for number, variant in enumerate(VARIANTS, 2):
            name, label, background, style, speed = variant
            if name in reused:
                video, srt, report, actual = reused[name]
                report = deepcopy(report)
                report.update(reused_from=str(reuse_dir), reused_video_sha256=digest(video))
            else:
                job = output / name
                subprocess.run(command(source_dir, job, variant, mode), check=True, cwd=ROOT)
                video, srt = job / "video.mp4", job / "video.srt"
                report = read_json(job / "report.json")
                actual = validate_result(video, srt, subtitles, original_info, speed, mode, report)
            limit = min(8, original_info["duration"]) if mode == "preview" else original_info["duration"]
            stem = f"{number:02d}-{name}"
            shutil.copyfile(video, delivery / f"{stem}.mp4")
            if digest(video) != digest(delivery / f"{stem}.mp4"):
                raise RuntimeError(f"视频复制校验失败：{name}")
            shutil.copyfile(srt, reports / f"{stem}.srt")
            report.update(output=f"{stem}.mp4", rendered_subtitles=f"reports/{stem}.srt",
                          label=label + ("（前8秒预览）" if mode == "preview" else "（完整）"),
                          background_preset=background, subtitle_style=style, media_checks=actual)
            if review is not None:
                filename = f"{stem}.subtitle-review.json"
                save(reports / filename, retime_review(review, speed, limit))
                report["subtitle_review_file"] = f"reports/{filename}"
            save(reports / f"{stem}.report.json", report)
            batch["videos"].append(report)
        files = sorted(delivery.iterdir())
        if len(files) != 4 or any(not p.is_file() or p.suffix != ".mp4" for p in files) or len(batch["videos"]) != 4:
            raise RuntimeError("交付目录必须只有4个MP4视频")
        if digest(source) != source_sha:
            raise RuntimeError("制作过程中源视频发生变化")
        batch.update(status="completed", video_count=4,
                     description="1份完整原背景字幕版＋3份前8秒预览，尚不是三套完整成片" if mode == "preview" else "1份完整原背景字幕版＋3份完整处理版；全部包含画面字幕",
                     source_sha256=source_sha, source_unchanged=True, delivery_files="MP4 only",
                     source_timeline="内部 reports/source.srt 使用合并原片时间轴；各版SRT及报告不交付",
                     visual_review="预览和技术检查不能自动代表用户视觉批准")
        save(output / "report.json", batch)
        subprocess.run([sys.executable, str(ROOT / "scripts/package_result.py"), str(delivery),
                        "--videos-only", "--report", str(output / "report.json")], check=True, cwd=ROOT)
        archive = delivery.with_suffix(".zip")
        with ZipFile(archive) as packed:
            if packed.testzip() is not None or sorted(packed.namelist()) != [p.name for p in files]:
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
    parser.add_argument("--reuse-dir", type=Path, help="复用带报告的旧成功全片交付目录，只重新制作第一个字幕视频")
    args = parser.parse_args(argv)
    try:
        source_dir = args.source_dir.expanduser().resolve()
        production = read_json(source_dir / "production.json")
        mode = resolve_mode(args.mode, production, args.approve_preview)
        reuse_dir = args.reuse_dir.expanduser().resolve() if args.reuse_dir else None
        archive = render(source_dir, args.output_dir.expanduser().resolve(), mode, production, reuse_dir)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(f"完成：{archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
