#!/usr/bin/env python3
"""Portable, noninteractive entry point for the existing video studio."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "studio"))
import backgrounds
import render_cards
import citation_cards
from captions import cues_from_result, read_srt, write_srt, write_txt
from job_state import JobInterrupted, JobState, save_json
from process_control import run_logged


def save(path, value):
    save_json(path, value)


def video_step(command, label, log, duration):
    processed = 0.0

    def progress(line):
        nonlocal processed
        if line.startswith("out_time_us="):
            try:
                processed = max(0, int(line.split("=", 1)[1]) / 1_000_000)
            except ValueError:
                pass
        elif line.startswith("progress="):
            print(f"进度：{label} {min(processed, duration):.1f}/{duration:.1f} 秒", flush=True)

    command = [command[0], "-nostats", "-stats_period", "5", "-progress", "pipe:1", *command[1:]]
    return run_logged(command, label, log, timeout=max(300, duration * 60),
                      idle_timeout=300, on_line=progress)


def style_for(name):
    if name == "plain":
        return {}
    base = dict(font_size=56, max_width=0.94, center_x=0.5, center_y=0.77,
                padding_x=14, padding_y=10, radius=0, faux_bold=1.25,
                stroke_width=4.5, outer_stroke_width=2.5, shadow_x=5, shadow_y=7,
                background_color="#00000000", cartoon_mode=name,
                text_color="#FFE657FF", stroke_color="#131319FF",
                outer_stroke_color="#FFFBEFFF", shadow_color="#131319FF")
    if name == "bubble":
        base.update(font_size=55, center_y=0.78, padding_x=23, padding_y=17,
                    faux_bold=0.8, stroke_width=0.6, outer_stroke_width=1.5,
                    text_color="#39223BFF", stroke_color="#39223BFF",
                    outer_stroke_color="#FFFFFFFF", background_color="#FFF5DAFF",
                    shadow_color="#F59EC5FF", shadow_x=7, shadow_y=8)
    elif name == "electric":
        base.update(font_size=55, center_y=0.79, text_color="#78F5FFFF",
                    stroke_color="#11284CFF", outer_stroke_color="#FFFFFFFF",
                    shadow_color="#113B77FF", shadow_x=6, shadow_y=8,
                    accent_color="#FFAA43FF")
    return base


def transcribe(video, job, args):
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("自动识别需要安装 requirements-asr.txt；也可用 --srt 提供已有字幕。") from exc
    print(f"识别完整原片：faster-whisper / {args.asr_model} / CPU", flush=True)
    model = WhisperModel(args.asr_model, device="cpu", compute_type="int8",
                         cpu_threads=4, download_root=str(ROOT / ".cache/whisper"))
    # Pass samples instead of a filename: recent PyAV versions removed an
    # av.open keyword still used by faster-whisper's file decoder. FFmpeg is
    # already required by this project and gives us a stable decode interface.
    import numpy as np
    decoded = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-i", str(video), "-map", "0:a:0",
        "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-c:a", "pcm_f32le", "-",
    ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    audio = np.frombuffer(decoded.stdout, dtype="<f4")
    if not audio.size:
        raise ValueError("原片没有可识别的音频")
    segments, info = model.transcribe(audio, language="zh", word_timestamps=True,
                                      beam_size=5, vad_filter=True,
                                      condition_on_previous_text=False,
                                      initial_prompt=args.prompt or None)
    raw = []
    for s in segments:
        raw.append({"start": s.start, "end": s.end, "text": s.text,
                    "words": [{"start": w.start, "end": w.end, "word": w.word,
                               "probability": w.probability} for w in (s.words or [])]})
    result = {"text": "".join(s["text"] for s in raw), "segments": raw,
              "language": info.language, "model": args.asr_model}
    save(job / "asr.json", result)
    return cues_from_result(result)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("--srt", type=Path, help="原片时间轴的校对字幕；省略时自动识别")
    p.add_argument("--output-dir", type=Path, required=True, help="必须为新的目录")
    p.add_argument("--mode", choices=["preview", "full", "subtitles"], default="preview")
    p.add_argument("--seconds", type=float, default=8, help="预览的原片秒数（5–10）")
    p.add_argument("--background", default="none", help="none、office、study、plants 或图片路径")
    p.add_argument("--speed", type=float, default=0.93)
    p.add_argument("--mirror", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--style", choices=["plain", "comic", "bubble", "electric"], default="comic")
    p.add_argument("--style-json", type=Path, help="覆盖字幕样式；如 highlight_words 和 font_path")
    p.add_argument("--citations", type=Path, help="原片时间轴的已核实引用说明卡 JSON")
    p.add_argument("--asr-model", default="small", help="faster-whisper 模型名或已下载模型目录")
    p.add_argument("--prompt", default="普通话口播，简体中文。GEO，AI，llms.txt。")
    p.add_argument("--approve-preview", action="store_true", help="已检查换背景预览，允许导出全片")
    return p


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    video = a.input.expanduser().resolve()
    if not video.is_file():
        p.error(f"找不到原视频：{video}")
    if not math.isfinite(a.speed) or not 0.5 <= a.speed <= 2:
        p.error("倍速须在 0.5–2 之间")
    if not math.isfinite(a.seconds) or not 5 <= a.seconds <= 10:
        p.error("预览须为 5–10 秒")
    if a.srt and not a.srt.is_file():
        p.error("找不到字幕文件")
    if a.background != "none" and a.mode == "full" and not a.approve_preview:
        p.error("请先查看预览，确认后增加 --approve-preview 导出全片")
    job = a.output_dir.expanduser().resolve()
    job.mkdir(parents=True, exist_ok=False)
    work = job / ".work"
    work.mkdir()
    report = dict(source=video.name, mode=a.mode, speed=a.speed, mirror=a.mirror,
                  subtitles_timeline="source.srt = original; video.srt = rendered",
                  visual_review="pending")
    with JobState(job, report) as state:
        state.stage("prepare", "检查素材与运行环境")
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise RuntimeError(f"缺少 {tool}，请先运行 bash scripts/setup_cloud.sh")
        _, width, height, duration = render_cards._probe(video, "ffprobe")
        style = style_for(a.style)
        if a.style_json:
            override = json.loads(a.style_json.read_text(encoding="utf-8"))
            if not isinstance(override, dict):
                raise ValueError("style-json 必须是 JSON 对象")
            style.update(override)
        presets = dict(office="现代办公室", study="暖色书房", plants="绿植空间")
        bg = (ROOT / "studio/背景素材" / f"{presets[a.background]}.png"
              if a.background in presets else Path(a.background).expanduser().resolve())
        config = {"background": {"enabled": a.background != "none", "image": str(bg),
                                 "preview_seconds": a.seconds}}
        if a.mode != "subtitles":
            backgrounds.options(config)
            render_cards._font(style)
            if a.background != "none":
                backgrounds.runtime()
        state.stage("subtitles", "读取校对字幕" if a.srt else "识别原片字幕",
                    source_duration=duration, style=style)
        cues = read_srt(a.srt) if a.srt else transcribe(video, job, a)
        cues = [dict(c, end=min(c["end"], duration)) for c in cues if c["start"] < duration]
        if not cues:
            raise ValueError("没有有效字幕；检查原片音轨或提供 --srt")
        write_srt(cues, job / "source.srt")
        write_txt(cues, job / "transcript.txt")
        state.update(source_cues=len(cues), asr="provided_srt" if a.srt else a.asr_model)
        if a.mode != "subtitles":
            source = video
            limit = min(duration, a.seconds) if a.mode == "preview" else duration
            if a.background != "none":
                state.stage("background", "人物抠像与背景合成")
                source = work / "background.mp4"
                background = backgrounds.replace(video, source, config,
                    seconds=a.seconds if a.mode == "preview" else None)
                state.update(background=background)
            elif a.mode == "preview":
                state.stage("trim", "截取预览片段")
                source = work / "preview-source.mp4"
                video_step(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-i", str(video),
                                "-t", str(limit), "-map", "0:v:0", "-map", "0:a?",
                                "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                                "-threads", "2", "-c:a", "aac", "-pix_fmt", "yuv420p", str(source)],
                           "截取预览", work / "trim.log", limit)
            visible = [dict(c, end=min(c["end"], limit)) for c in cues if c["start"] < limit]
            output = job / "video.mp4"
            state.stage("render", "合成字幕、镜像与变速")
            captioned = work / "captioned.mp4" if a.citations else output
            render_cards.render_video(source, visible, captioned, style, "ffmpeg", "ffprobe",
                                      mirror=a.mirror, speed=a.speed)
            if a.citations:
                state.stage("citations", "加入已核实的引用说明卡")
                cited = citation_cards.overlay(captioned, a.citations, output, limit / a.speed, speed=a.speed)
                if cited != output:
                    output.hardlink_to(cited)
                shutil.copyfile(a.citations, job / "citations.json")
            write_srt([dict(c, start=c["start"] / a.speed, end=c["end"] / a.speed)
                       for c in visible], job / "video.srt")
            state.stage("validate", "检查完整成片与音轨")
            video_step(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "2", "-i", str(output),
                        "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"],
                       "成片检查", work / "validation.log", limit / a.speed)
            _, rw, rh, rd = render_cards._probe(output, "ffprobe")
            if (rw, rh) != (width, height) or abs(rd - limit / a.speed) > 0.3:
                raise RuntimeError("成片尺寸或时长校验失败")
            state.update(output="video.mp4", output_duration=rd, decode_passed=True,
                         preview=a.mode == "preview")
        print(f"完成：{job}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except JobInterrupted as exc:
        raise SystemExit(128 + exc.signum)
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
