"""Build one ordered, conservatively trimmed master before rendering variants.

A cut needs both acoustic silence and an empty interval in the reviewed source
SRT. Captioned intervals are never shortened. Intermediate PCM audio avoids AAC
priming at every cut; all captions use the measured lengths of encoded segments.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import subprocess

try:
    from .captions import read_srt
except ImportError:  # The portable CLI also puts studio/ on sys.path.
    from captions import read_srt

FPS = 30
SAMPLE_RATE = 48_000
SILENCE_DB = -40
MIN_SILENCE = 0.8
GUARD = 0.15
FADE = 0.015
_EPS = 1e-6


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"视频拼接失败：{result.stderr[-5000:]}")
    return result


def _probe(path: Path) -> dict:
    return json.loads(_run([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
    ]).stdout)


def _duration(info: dict) -> float:
    durations = []
    for item in [info.get("format", {}), *info.get("streams", [])]:
        try:
            value = float(item.get("duration", 0))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            durations.append(value)
    if not durations:
        raise ValueError("视频时长无效，无法安全拼接。")
    return max(durations)


def _parse_silence(stderr: str, duration: float) -> list[tuple[float, float]]:
    """Parse paired silencedetect events, including silence through EOF."""
    result: list[tuple[float, float]] = []
    start: float | None = None
    for kind, value in re.findall(r"silence_(start|end):\s*(-?[0-9]+(?:\.[0-9]+)?)", stderr):
        timestamp = max(0.0, min(duration, float(value)))
        if kind == "start":
            start = timestamp
        elif start is not None:
            if timestamp > start:
                result.append((start, timestamp))
            start = None
    if start is not None and start < duration:
        result.append((start, duration))
    return result


def _detect_silence(source: Path, duration: float) -> list[tuple[float, float]]:
    result = _run([
        "ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-i", str(source),
        "-map", "0:a:0", "-vn", "-af", f"silencedetect=noise={SILENCE_DB}dB:d={MIN_SILENCE}",
        "-f", "null", "-",
    ])
    return _parse_silence(result.stderr, duration)


def _keep_intervals(
    duration: float, cues: list[dict], silence: list[tuple[float, float]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Remove only long intersections of detected silence and subtitle gaps."""
    gaps = []
    previous = 0.0
    for cue in cues:
        if cue["start"] > previous:
            gaps.append((previous, cue["start"]))
        previous = cue["end"]
    if previous < duration:
        gaps.append((previous, duration))
    removed = []
    for silent_start, silent_end in silence:
        for gap_start, gap_end in gaps:
            left, right = max(silent_start, gap_start), min(silent_end, gap_end)
            if right - left < MIN_SILENCE - _EPS:
                continue
            # No need to retain a dead lead-in/tail. Interior boundaries keep
            # breathing room on both sides of every real spoken interval.
            cut_start = 0.0 if left <= _EPS else left + GUARD
            cut_end = duration if right >= duration - _EPS else right - GUARD
            if cut_end - cut_start > _EPS:
                removed.append((cut_start, cut_end))
    merged: list[tuple[float, float]] = []
    for left, right in sorted(removed):
        if merged and left <= merged[-1][1] + _EPS:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    kept = []
    previous = 0.0
    for left, right in merged:
        if left > previous + _EPS:
            kept.append((previous, left))
        previous = right
    if previous < duration - _EPS:
        kept.append((previous, duration))
    if not kept:
        raise ValueError("素材全为无字幕静音，无法生成口播成片。")
    for cue in cues:
        if not any(left <= cue["start"] + _EPS and right >= cue["end"] - _EPS for left, right in kept):
            raise RuntimeError("静音裁切碰到了字幕时段，已停止以保护原声。")
    return kept, merged


def _silent_fade(
    boundary: float, direction: int, silence: list[tuple[float, float]], cues: list[dict],
) -> float:
    """Fade only when the entire small edge is silent and outside a cue."""
    left, right = sorted((boundary, boundary + direction * FADE))
    if any(cue["start"] < right and cue["end"] > left for cue in cues):
        return 0.0
    return FADE if any(a <= left + _EPS and b >= right - _EPS for a, b in silence) else 0.0


def _segment_cues(cues: list[dict], start: float, end: float, offset: float) -> list[dict]:
    result = []
    for cue in cues:
        if cue["start"] >= start - _EPS and cue["end"] <= end + _EPS:
            result.append(dict(cue, start=offset + cue["start"] - start, end=offset + cue["end"] - start))
        elif cue["end"] > start + _EPS and cue["start"] < end - _EPS:
            raise RuntimeError("字幕跨越裁切边界，已停止以保护完整语句。")
    return result


def _geometry(video: dict) -> tuple[int, int]:
    width, height = int(video["width"]), int(video["height"])
    rotation = float(video.get("tags", {}).get("rotate", 0))
    for item in video.get("side_data_list", []):
        rotation = float(item.get("rotation", rotation))
    if abs(rotation) % 180 == 90:
        width, height = height, width
    if min(width, height) < 2:
        raise ValueError("视频画面尺寸无效。")
    return width + width % 2, height + height % 2


def _encode_segment(
    source: Path, output: Path, start: float, end: float, width: int, height: int,
    fade_in: float, fade_out: float,
) -> float:
    length = end - start
    # Pad by at most one output frame. Never shorten a source span to make it
    # fit the frame grid: that would gradually clip speech at clip boundaries.
    frames = math.ceil(length * FPS - _EPS)
    target = frames / FPS
    # Input seeking already subtracts one common clip origin from both streams.
    # Resetting each stream to its own STARTPTS would erase a real audio/video
    # offset (for example a microphone starting 800 ms after the camera).
    video_filter = (
        f"trim=start=0:end={length:.9f},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=fps={FPS}:start_time=0,"
        f"tpad=stop_mode=clone:stop_duration={target:.9f},trim=duration={target:.9f}"
    )
    audio_filter = (
        f"atrim=start=0:end={length:.9f},"
        f"aresample={SAMPLE_RATE}:async=1:first_pts=0,aformat=sample_fmts=s16:channel_layouts=stereo"
    )
    if fade_in:
        audio_filter += f",afade=t=in:st=0:d={fade_in:.9f}"
    if fade_out:
        audio_filter += f",afade=t=out:st={max(0, length - fade_out):.9f}:d={fade_out:.9f}"
    audio_filter += f",apad,atrim=duration={target:.9f}"
    _run([
        "ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-ss", f"{start:.9f}",
        "-i", str(source), "-map", "0:v:0", "-map", "0:a:0", "-vf", video_filter,
        "-af", audio_filter, "-filter_threads", "1", "-c:v", "libx264", "-threads", "2",
        "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le",
        "-ar", str(SAMPLE_RATE), "-ac", "2", "-map_metadata", "-1", "-map_chapters", "-1",
        "-t", f"{target:.9f}", str(output),
    ])
    info = _probe(output)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    video_length, audio_length = float(video["duration"]), float(audio["duration"])
    if abs(video_length - target) > 0.001 or abs(audio_length - target) > 0.001:
        raise RuntimeError("拼接片段的音画时长不一致，已停止以避免字幕漂移。")
    # Stream timestamps have finer precision than the MOV format duration.
    return max(video_length, audio_length)


def prepare_master(
    sources: list[Path], subtitle_paths: list[Path], work: Path,
) -> tuple[Path, list[dict], dict]:
    """Return (unsubtitled master, remapped reviewed cues, technical report).

    ``work`` must be the caller's new, existing work directory. A fresh child
    directory prevents accidental overwrites and keeps all intermediate files
    outside the final four-MP4 delivery folder.
    """
    if not sources or len(sources) != len(subtitle_paths):
        raise ValueError("请按顺序提供视频及其一一对应的原片时间轴 SRT。")
    if not work.is_dir():
        raise ValueError("拼接工作目录不存在。")
    for executable in ("ffmpeg", "ffprobe"):
        if shutil.which(executable) is None:
            raise RuntimeError(f"找不到 {executable}，请先运行环境安装脚本。")
    inputs = []
    for source, subtitle in zip(sources, subtitle_paths):
        source, subtitle = Path(source).resolve(), Path(subtitle).resolve()
        if not source.is_file() or not subtitle.is_file():
            raise FileNotFoundError(f"原片或字幕不存在：{source} / {subtitle}")
        info = _probe(source)
        video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
        if video is None or not any(s["codec_type"] == "audio" for s in info["streams"]):
            raise ValueError(f"原片需要同时包含画面和原声音轨：{source.name}")
        if video.get("sample_aspect_ratio", "1:1") not in ("1:1", "0:1", "N/A"):
            raise ValueError(f"请先把非方形像素原片转为方形像素：{source.name}")
        duration, cues = _duration(info), read_srt(subtitle)
        if not cues:
            raise ValueError(f"字幕不能为空，请提供校对后的原片时间轴 SRT：{subtitle}")
        if cues[-1]["end"] > duration + _EPS:
            raise ValueError(f"字幕超出原片时长，不能安全裁切：{subtitle}")
        inputs.append((source, subtitle, duration, cues, video))
    width, height = _geometry(inputs[0][4])
    folder = work.resolve() / "stitching"
    folder.mkdir(exist_ok=False)
    report = {
        "silence_threshold_db": SILENCE_DB, "minimum_silence_seconds": MIN_SILENCE,
        "speech_guard_seconds": GUARD, "silent_audio_fade_seconds": FADE,
        "width": width, "height": height, "fps": FPS, "audio_sample_rate": SAMPLE_RATE,
        "audio_channels": 2, "sources": [], "segments": [],
        "visual_qc": "仅完成技术检查；未把成功解码当作人物动作或剪辑观感的人工确认。",
    }
    mapped: list[dict] = []
    files = []
    offset = 0.0
    for source_index, (source, subtitle, duration, cues, _video) in enumerate(inputs):
        silence = _detect_silence(source, duration)
        kept, removed = _keep_intervals(duration, cues, silence)
        report["sources"].append({
            "source": str(source), "subtitle": str(subtitle), "duration": duration,
            "detected_silence": silence, "removed_intervals": removed,
            "removed_seconds": sum(right - left for left, right in removed),
            "cue_count": len(cues),
        })
        for start, end in kept:
            segment = folder / f"segment-{len(files):05d}.mov"
            fade_in = _silent_fade(start, 1, silence, cues)
            fade_out = _silent_fade(end, -1, silence, cues)
            encoded = _encode_segment(source, segment, start, end, width, height, fade_in, fade_out)
            mapped.extend(_segment_cues(cues, start, end, offset))
            report["segments"].append({
                "source_index": source_index, "source_start": start, "source_end": end,
                "master_start": offset, "encoded_duration": encoded,
                "fade_in_seconds": fade_in, "fade_out_seconds": fade_out,
            })
            files.append(segment)
            offset += encoded
    if len(mapped) != sum(len(item[3]) for item in inputs):
        raise RuntimeError("拼接后字幕数量改变，已停止以避免遗漏语句。")
    manifest = folder / "concat.txt"
    manifest.write_text("".join(
        f"file '{path.name}'\nduration {segment['encoded_duration']:.9f}\n"
        for path, segment in zip(files, report["segments"])
    ), encoding="utf-8")
    master = folder / "master.mp4"
    _run([
        "ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "concat", "-safe", "1", "-i", str(manifest),
        "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-ar", str(SAMPLE_RATE), "-ac", "2", "-movflags", "+faststart", str(master),
    ])
    master_info = _probe(master)
    master_duration = _duration(master_info)
    if abs(master_duration - offset) > 1 / FPS + 0.005 or mapped[-1]["end"] > master_duration + _EPS:
        raise RuntimeError("拼接母片时长与字幕时间轴不一致，已停止。")
    _run([
        "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-i", str(master),
        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
    ])
    report.update(
        source_duration=sum(item[2] for item in inputs), master_duration=master_duration,
        removed_seconds=sum(item["removed_seconds"] for item in report["sources"]),
        encoded_padding_seconds=offset - sum(item["source_end"] - item["source_start"] for item in report["segments"]),
        cue_count=len(mapped), technical_decode_check=True,
    )
    return master, mapped, report
