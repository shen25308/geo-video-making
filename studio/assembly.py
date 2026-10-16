"""Join reviewed source intervals without changing the source media or SRTs."""
from __future__ import annotations

import json
import math
from pathlib import Path

from captions import read_srt, write_srt
from process_control import run_logged
from render_cards import _probe


def remap_cues(cues, start, end, offset):
    return [dict(c, start=offset + max(c["start"], start) - start,
                 end=offset + min(c["end"], end) - start)
            for c in cues if c["start"] < end and c["end"] > start]


def assemble(manifest_path: Path, destination: Path):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    fps = manifest.get("fps", 30)
    width, height = manifest.get("size", [720, 1280])
    if fps != 30 or any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 or x % 2 for x in (width, height)):
        raise ValueError("拼接使用 30 fps，尺寸必须为正偶数")
    segments = manifest.get("segments", [])
    if not segments:
        raise ValueError("清单没有剪辑片段")
    # Validate the entire edit before starting any expensive work.
    prepared = []
    for s in segments:
        video = (manifest_path.parent / s["video"]).resolve()
        subtitles = (manifest_path.parent / s["srt"]).resolve()
        start, end = s["start_frame"], s["end_frame"]
        if any(isinstance(x, bool) or not isinstance(x, int) for x in (start, end)) or not 0 <= start < end:
            raise ValueError("剪辑区间须为递增的整数帧")
        info, _, _, duration = _probe(video, "ffprobe")
        if end / fps > duration + 1 / fps or not any(x.get("codec_type") == "audio" for x in info["streams"]):
            raise ValueError(f"剪辑超出素材或素材缺少音轨：{video.name}")
        prepared.append((video, read_srt(subtitles), start / fps, end / fps))
    destination.mkdir(parents=True, exist_ok=False)
    work = destination / ".work"
    work.mkdir()
    cues, timeline, parts, offset = [], [], [], 0.0
    for i, (video, source_cues, start, end) in enumerate(prepared):
        duration = end - start
        part = work / f"part-{i:03d}.mkv"
        print(f"拼接准备：{i + 1}/{len(prepared)}，{video.name} {start:.3f}–{end:.3f}", flush=True)
        command = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-n",
                   "-threads", "2", "-ss", str(start), "-i", str(video), "-t", str(duration),
                   "-map", "0:v:0", "-map", "0:a:0", "-vf",
                   f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},setsar=1,fps=30,setpts=PTS-STARTPTS",
                   "-af", f"asetpts=PTS-STARTPTS,aresample=48000,apad,atrim=duration={duration},afade=t=in:d=0.005,afade=t=out:st={max(0, duration - .005)}:d=0.005",
                   "-filter_threads", "2", "-c:v", "libx264", "-threads", "2", "-preset", "fast",
                   "-crf", "16", "-pix_fmt", "yuv420p", "-color_primaries", "bt709",
                   "-color_trc", "bt709", "-colorspace", "bt709", "-c:a", "pcm_s16le", "-ac", "1", str(part)]
        run_logged(command, "规范化片段", work / f"part-{i:03d}.log", timeout=300, idle_timeout=120)
        cues.extend(remap_cues(source_cues, start, end, offset))
        timeline.append(dict(source=video.name, start=start, end=end, output_start=offset, output_end=offset + duration))
        offset += duration
        parts.append(f"file '{part.name}'\nduration {duration:.9f}")
    concat = work / "parts.ffconcat"
    concat.write_text("ffconcat version 1.0\n" + "\n".join(parts) + "\n", encoding="utf-8")
    output = destination / "source.mp4"
    run_logged(["ffmpeg", "-v", "warning", "-nostdin", "-n", "-threads", "2", "-f", "concat", "-safe", "0",
                "-i", str(concat), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)],
               "拼接主片", work / "concat.log", timeout=300, idle_timeout=120)
    _, rw, rh, actual = _probe(output, "ffprobe")
    if (rw, rh) != (width, height) or not math.isclose(actual, offset, abs_tol=.08):
        raise RuntimeError(f"拼接时长/尺寸不符：{actual}，预期 {offset}")
    write_srt(cues, destination / "source.srt")
    (destination / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output, destination / "source.srt", actual
