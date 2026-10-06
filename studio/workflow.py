#!/usr/bin/env python3
"""Local Chinese subtitle workflow for Apple Silicon Macs."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

BASE = Path(__file__).resolve().parent
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ["PATH"] = os.pathsep.join(["/opt/homebrew/bin", str(Path.home() / ".local/bin"), os.environ.get("PATH", "")])
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".m4v", ".webm", ".avi"}


def settings() -> dict:
    return json.loads((BASE / "设置.json").read_text(encoding="utf-8"))


def binary(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"找不到 {name}，请先安装 FFmpeg。")
    return found


def command(args: list[str]) -> None:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-4000:] or f"命令失败：{args[0]}")


def choose_file(prompt: str) -> Path | None:
    script = '''on run argv
    try
        set selectedFile to choose file with prompt (item 1 of argv)
        return POSIX path of selectedFile
    on error number -128
        return ""
    end try
end run'''
    result = subprocess.run(["osascript", "-e", script, prompt], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("无法打开选择文件窗口：" + result.stderr.strip())
    value = result.stdout.rstrip("\n")
    return Path(value) if value else None


def choose_background(config: dict, batch: bool = False) -> dict | None:
    from backgrounds import PRESETS
    current = config.get("background", {})
    keep_choice = ["沿用当前背景"] if current.get("enabled") and current.get("image") else []
    choices = (["每条视频用不同背景（依次轮换）"] if batch else []) + keep_choice + list(PRESETS) + ["选择自己的背景图片", "保留原背景"]
    default = Path(current.get("image", "")).stem
    if not current.get("enabled"):
        default = "保留原背景"
    elif batch and current.get("batch_mode") == "cycle":
        default = choices[0]
    if default not in choices:
        default = "沿用当前背景" if keep_choice else "暖色书房"
    script = '''on run argv
    set choices to items 2 thru -1 of argv
    set selectedItem to choose from list choices with title "口播视频工作流" with prompt "选择背景；新素材会先生成 8 秒预览和完整字幕。" default items {item 1 of argv}
    if selectedItem is false then return ""
    return item 1 of selectedItem
end run'''
    result = subprocess.run(["osascript", "-e", script, default, *choices], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("无法打开背景选择窗口：" + result.stderr.strip())
    chosen = result.stdout.strip()
    if not chosen:
        return None
    updated = deepcopy(config)
    background = updated.setdefault("background", {})
    background.update(enabled=chosen != "保留原背景", batch_mode="same")
    if chosen in PRESETS:
        background["image"] = f"背景素材/{chosen}.png"
    elif chosen == "选择自己的背景图片":
        image = choose_file("选择一张静态背景图片（PNG、JPEG 或 WebP）")
        if image is None:
            return None
        background["image"] = str(image.resolve())
    elif chosen == "每条视频用不同背景（依次轮换）":
        background.update(batch_mode="cycle", image=f"背景素材/{PRESETS[0]}.png",
                          batch_images=[f"背景素材/{name}.png" for name in PRESETS])
    return updated


def probe(video: Path) -> dict:
    result = subprocess.run([binary("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(video)], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"无法读取视频：{video.name}\n{result.stderr[-1000:]}")
    info = json.loads(result.stdout)
    if not any(s["codec_type"] == "video" for s in info["streams"]):
        raise ValueError("所选文件没有视频画面。")
    if not any(s["codec_type"] == "audio" for s in info["streams"]):
        raise ValueError("所选视频没有音轨，无法自动识别字幕。")
    return info


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def model_path(config: dict) -> Path:
    from asr_models import prepare_model
    return prepare_model(config, BASE)


def render(video: Path, cues: list[dict], output: Path, config: dict) -> None:
    from render_cards import render_video
    options = video_options(config)
    render_video(video, cues, output, config["style"], binary("ffmpeg"), binary("ffprobe"), **options)


def video_options(config: dict) -> dict:
    options = config.get("video", {})
    mirror = options.get("mirror", False)
    speed = options.get("speed", 1.0)
    if not isinstance(mirror, bool):
        raise ValueError("video.mirror 必须是 true 或 false。")
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not math.isfinite(speed) or not 0.5 <= speed <= 2:
        raise ValueError("video.speed 必须是 0.5 到 2 之间的有限数值。")
    return {"mirror": mirror, "speed": float(speed)}


def render_export(video: Path, cues: list[dict], output: Path, config: dict, *, preview_seconds: float | None = None) -> dict:
    from captions import write_srt
    import backgrounds
    tick = time.perf_counter()
    options = video_options(config)
    sidecar = output.with_suffix(".srt")
    report_path = output.with_suffix(".timing.json")
    if any(path.exists() for path in (output, sidecar, report_path)):
        raise FileExistsError(f"输出文件已存在，为避免覆盖请换一个文件名：{output}")
    background = backgrounds.options(config)
    report = None
    render_source = video
    selected_cues = cues
    if background["enabled"]:
        folder = output.parent / ".background-renders" / output.stem
        render_source = folder / "换背景原速.mp4"
        report = backgrounds.replace(video, render_source, config, seconds=preview_seconds)
        duration = report["config"]["duration"]
        selected_cues = [dict(c, end=min(c["end"], duration)) for c in cues if c["start"] < duration]
    elif preview_seconds is not None:
        raise ValueError("背景预览需要先启用换背景。")
    render_start = time.perf_counter()
    render(render_source, selected_cues, output, config)
    render_seconds = time.perf_counter() - render_start
    if report:
        final_info = probe(output)
        final_video = next(s for s in final_info["streams"] if s["codec_type"] == "video")
        if int(final_video.get("nb_frames", -1)) != report["frames"]:
            raise RuntimeError("最终成片帧数与换背景结果不一致，请查看处理记录。")
        command([binary("ffmpeg"), "-v", "error", "-nostdin", "-xerror", "-i", str(output), "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"])
    write_srt([dict(c, start=c["start"] / options["speed"], end=c["end"] / options["speed"]) for c in selected_cues], sidecar)
    timing = {"video": output.name, "subtitles": sidecar.name, **options,
              "preview": preview_seconds is not None, "source_cue_count": len(cues),
              "exported_cue_count": len(selected_cues), "background": report,
              "subtitle_speed_render_seconds": render_seconds, "wall_seconds": time.perf_counter() - tick,
              "visual_qc": "未由程序进行视觉检查；请播放检查人物边缘和动作。"}
    save_json(report_path, timing)
    return {**{key: timing[key] for key in ("video", "subtitles", "mirror", "speed", "preview")},
            "timing": report_path.name, "background_image": background.get("image")}


def export_project(video: Path, cues: list[dict], job: Path, manifest: dict, config: dict, *, force_preview: bool = False) -> Path:
    import backgrounds
    config = backgrounds.snapshot(config, job)
    background = backgrounds.options(config)
    key = backgrounds.review_key(video, config)
    preview = background["enabled"] and (force_preview or key not in manifest.get("approved_backgrounds", {}))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    label = "背景预览" if preview else ("换背景字幕版" if background["enabled"] else "字幕版")
    output = job / f"{label}-{stamp}.mp4"
    print(("生成背景短片预览；完整文稿和字幕已保留…" if preview else "导出完整视频，应用当前背景、镜像、倍速和字幕…"), flush=True)
    exported = render_export(video, cues, output, config, preview_seconds=background["preview_seconds"] if preview else None)
    manifest["version"] = 3
    manifest["settings"] = config
    manifest.setdefault("renders", []).append(exported)
    if preview:
        manifest["pending_render"] = {"settings": config, "review_key": key, "preview_video": output.name,
                                      "preview_sha256": backgrounds.digest(output)}
        manifest["status"] = "完整字幕已就绪，背景预览待确认"
        print("请播放“背景预览”短片。满意后双击“04-预览满意后导出全片.command”，选择本项目的 字幕.srt。", flush=True)
    else:
        manifest.pop("pending_render", None)
        manifest["status"] = "完成"
    manifest.pop("error", None)
    save_json(job / "项目.json", manifest)
    return output


def check_transcript_coverage(result: dict, cues: list[dict]) -> None:
    """Do not silently drop recognized speech while splitting caption lines."""
    from opencc import OpenCC
    converter = OpenCC("t2s")
    normalize = lambda text: "".join(c for c in converter.convert(text) if c.isalnum()).casefold()
    expected = "".join(s.get("text", "") for s in result.get("segments", []))
    actual = "".join(c["text"] for c in cues)
    if normalize(expected) != normalize(actual):
        raise ValueError("字幕断句后的文字与完整识别结果不一致，已停止导出以避免漏字。请检查保存的识别原始结果。")


def run_video(video: Path, subtitles_only: bool = False, config: dict | None = None) -> Path:
    from captions import cues_from_result, write_srt
    import backgrounds
    video = video.expanduser().resolve()
    if not video.is_file():
        raise ValueError(f"文件不存在：{video}")
    info = probe(video)
    config = deepcopy(config if config is not None else settings())
    video_options(config)
    backgrounds.options(config)
    model = model_path(config)
    jobs = BASE / "成品"
    jobs.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    job = Path(tempfile.mkdtemp(prefix=f"{video.stem[:48]}-{stamp}-", dir=jobs))
    source = job / ("原视频" + video.suffix.lower())
    shutil.copy2(video, source)
    config = backgrounds.snapshot(config, job)
    manifest = {"version": 3, "source": source.name, "original_path": str(video), "srt": "字幕.srt", "srt_timeline": "source", "duration": float(info["format"]["duration"]), "settings": config, "status": "识别中", "renders": []}
    save_json(job / "项目.json", manifest)
    print(f"\n处理：{video.name}\n成品目录：{job}", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="audio-", dir=job) as scratch:
            audio = Path(scratch) / "speech.wav"
            print("1/3 提取声音…", flush=True)
            command([binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(source), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)])
            engine = config.get("asr_engine", "digital-human-whisper-tiny")
            print(f"2/3 识别完整中文并对齐时间（{engine}）…", flush=True)
            import mlx_whisper
            prompt = config.get("digital_human_initial_prompt", "") if engine == "digital-human-whisper-tiny" else config.get("initial_prompt", "")
            result = mlx_whisper.transcribe(str(audio), path_or_hf_repo=str(model), language="zh", task="transcribe", word_timestamps=True, initial_prompt=prompt or None, temperature=0, condition_on_previous_text=False, verbose=False)
        save_json(job / "识别原始结果.json", result)
        (job / "完整识别原稿.txt").write_text(result.get("text", "") + "\n", encoding="utf-8")
        cues = cues_from_result(result, max_chars=config.get("max_chars", 22), max_duration=config.get("max_duration", 4.5))
        check_transcript_coverage(result, cues)
        duration = manifest["duration"]
        cues = [dict(c, end=min(c["end"], duration)) for c in cues if c["start"] < duration and c["end"] > c["start"]]
        if not cues:
            raise ValueError("没有识别到有效语音；原始结果已保存，请检查音轨。")
        write_srt(cues, job / "字幕.srt")
        (job / "文稿.txt").write_text("\n".join(c["text"] for c in cues) + "\n", encoding="utf-8")
        manifest["status"] = "字幕就绪"
        manifest["cue_count"] = len(cues)
        save_json(job / "项目.json", manifest)
        if not subtitles_only:
            print("3/3 合成画面与字幕…", flush=True)
            export_project(source, cues, job, manifest, config)
    except Exception as exc:
        manifest["status"] = "失败"
        manifest["error"] = str(exc)
        save_json(job / "项目.json", manifest)
        raise
    print(f"{manifest['status']}：{job}", flush=True)
    return job


def load_project(srt: Path) -> tuple[Path, Path, dict, list[dict]]:
    from captions import read_srt
    srt = srt.expanduser().resolve()
    project_path = srt.parent / "项目.json"
    if not project_path.is_file():
        raise ValueError("请选择成品目录中的“字幕.srt”（同目录应有“项目.json”和原视频）。")
    manifest = json.loads(project_path.read_text(encoding="utf-8"))
    if srt.name != manifest.get("srt", "字幕.srt"):
        raise ValueError("请编辑并选择本项目的“字幕.srt”（原视频时间轴）。其他与成片同名的 SRT 已做变速，仅供播放器/剪辑软件使用。")
    video = (srt.parent / manifest["source"]).resolve()
    if video.parent != srt.parent or not video.is_file():
        raise ValueError("找不到本项目保存的原视频。")
    cues = read_srt(srt)
    if not cues:
        raise ValueError("字幕文件为空，请填写完整字幕后再导出。")
    duration = float(manifest["duration"])
    if max(c["end"] for c in cues) > duration + 0.1:
        raise ValueError("字幕结束时间超过视频时长，请修改 SRT 后重试。")
    return srt, video, manifest, cues


def rerender(srt: Path, config: dict | None = None, *, force_preview: bool = False) -> Path:
    srt, video, manifest, cues = load_project(srt)
    if config is None:
        config = settings()
        if "background" in manifest.get("settings", {}):
            config["background"] = deepcopy(manifest["settings"]["background"])
    if force_preview and not config.get("background", {}).get("enabled"):
        raise ValueError("请先选择背景图片，再生成背景预览。")
    print("使用已校对的字幕重新合成，不重复识别声音…", flush=True)
    output = export_project(video, cues, srt.parent, manifest, config, force_preview=force_preview)
    print(f"{manifest['status']}：{output}", flush=True)
    return output.parent


def finish_preview(srt: Path) -> Path:
    import backgrounds
    srt, video, manifest, cues = load_project(srt)
    pending = manifest.get("pending_render")
    if not pending:
        if manifest.get("status") == "完成":
            print(f"已经导出全片：{srt.parent}，本次跳过。", flush=True)
            return srt.parent
        raise ValueError("这个项目尚无背景预览。请先从入口 02 生成背景预览。")
    config = pending["settings"]
    key = backgrounds.review_key(video, config)
    preview = (srt.parent / pending["preview_video"]).resolve()
    if not key or key != pending["review_key"] or preview.parent != srt.parent or not preview.is_file() or backgrounds.digest(preview) != pending["preview_sha256"]:
        raise ValueError("原视频、背景或预览文件已改变，请通过入口 02 重新生成预览。")
    manifest.setdefault("approved_backgrounds", {})[key] = {
        "approved_at": datetime.now().isoformat(timespec="seconds"),
        "preview_video": preview.name, "method": "用户从预览满意后导出入口或 --approve-preview 明确继续"}
    output = export_project(video, cues, srt.parent, manifest, config)
    print(f"完整成片：{output}", flush=True)
    return srt.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="完整中文口播工作流：本机全文识别 → RVM 换背景 → 左右镜像与变速 → 全片字幕")
    parser.add_argument("action", choices=["run", "rerender", "batch", "preview", "finish", "finish-batch"])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--choose", action="store_true", help="打开 macOS 选文件窗口")
    parser.add_argument("--subtitles-only", action="store_true", help="只生成字幕，先校对再渲染")
    parser.add_argument("--reveal", action="store_true", help="完成后打开成品文件夹")
    parser.add_argument("--choose-background", action="store_true", help="选择内置背景、自选图片或保留原背景")
    parser.add_argument("--approve-preview", action="store_true", help="已查看背景预览，明确继续导出完整视频")
    args = parser.parse_args()
    finishing = args.action in ("finish", "finish-batch")
    if finishing and not args.approve_preview:
        parser.error("请先播放项目中的背景预览；满意后使用 --approve-preview，或双击入口 04 / 05 导出全片。")
    if finishing and args.choose_background:
        parser.error("全片导出使用已预览的背景；换一张背景请用入口 02。")
    if args.subtitles_only and args.action not in ("run", "batch"):
        parser.error("--subtitles-only 只适用于 run 或 batch。")
    files = [Path(f) for f in args.files]
    if args.choose:
        if args.action == "finish-batch":
            parser.error("finish-batch 使用最近批次清单，不需要选择文件。")
        prompt = "选择要自动添加中文字幕的视频"
        if args.action in ("rerender", "preview"):
            prompt = "选择成品项目中的 字幕.srt（可校对重导或更换背景）"
        elif args.action == "finish":
            prompt = "已看过背景预览且满意：选择同目录的 字幕.srt，继续导出全片"
        chosen = choose_file(prompt)
        if chosen is None:
            print("已取消。")
            return 0
        files.append(chosen)
    config = settings()
    if args.choose_background:
        if args.action in ("rerender", "preview") and len(files) == 1:
            project_file = files[0].expanduser().resolve().parent / "项目.json"
            if project_file.is_file():
                saved = json.loads(project_file.read_text(encoding="utf-8"))
                if "background" in saved.get("settings", {}):
                    config["background"] = deepcopy(saved["settings"]["background"])
        config = choose_background(config, args.action == "batch")
        if config is None:
            print("已取消。")
            return 0
    if args.action == "batch":
        folder = BASE / "待处理"
        folder.mkdir(exist_ok=True)
        files.extend(sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS))
    if args.action == "finish-batch":
        batch_path = BASE / "最近批次.json"
        if not batch_path.is_file():
            parser.error("尚无最近批次，请先使用入口 03。")
        batch = json.loads(batch_path.read_text(encoding="utf-8"))
        for relative in batch.get("projects", []):
            job = (BASE / relative).resolve()
            if job.parent != (BASE / "成品").resolve():
                parser.error("批次项目路径无效，请重新使用入口 03。")
            manifest = json.loads((job / "项目.json").read_text(encoding="utf-8"))
            files.append(job / manifest["srt"])
    if not files:
        parser.error("请提供视频路径、使用 --choose，或将视频放入“待处理”文件夹后批量处理。")
    failed = 0
    last = None
    files = list(dict.fromkeys(file.expanduser().resolve() for file in files))
    batch = {"created_at": datetime.now().isoformat(timespec="seconds"), "projects": [], "failed_inputs": []}
    if args.action == "batch":
        save_json(BASE / "最近批次.json", batch)
    for index, file in enumerate(files):
        try:
            if finishing:
                last = finish_preview(file)
            elif args.action in ("rerender", "preview"):
                last = rerender(file, config if args.choose_background else None, force_preview=args.action == "preview")
            else:
                from backgrounds import for_batch
                last = run_video(file, args.subtitles_only, for_batch(config, index) if args.action == "batch" else config)
            if args.action == "batch":
                batch["projects"].append(str(last.relative_to(BASE)))
        except Exception as exc:
            failed += 1
            if args.action == "batch":
                batch["failed_inputs"].append({"file": str(file), "error": str(exc)})
            print(f"\n处理失败：{file.name}\n{exc}", file=sys.stderr, flush=True)
        if args.action == "batch":
            save_json(BASE / "最近批次.json", batch)
    if args.reveal and last:
        subprocess.run(["open", str(BASE / "成品" if args.action in ("batch", "finish-batch") else last)], check=False)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已停止，原视频和已生成的字幕仍保留。", file=sys.stderr)
        raise SystemExit(130)
