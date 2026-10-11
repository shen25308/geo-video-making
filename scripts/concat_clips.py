#!/usr/bin/env python3
"""Join ordered clips without dropping their original audio or changing speed."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    clips = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(clips, list) or not clips:
        parser.error("素材清单必须是非空列表")
    if args.output.exists():
        parser.error("输出已存在，请使用新目录")
    inputs, filters, labels, timeline = [], [], [], []
    elapsed = 0.0
    for index, item in enumerate(clips):
        path = (args.manifest.parent / item["file"]).resolve()
        if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            parser.error(f"原片校验不符：{path.name}")
        info = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]))
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        if (video["width"], video["height"]) != (720, 1280):
            parser.error("拼接素材须为已转正的 720×1280 视频")
        if not any(s["codec_type"] == "audio" for s in info["streams"]):
            parser.error(f"原片缺少音轨：{path.name}")
        duration = round(float(video["duration"]) * 30) / 30
        inputs += ["-i", str(path)]
        filters += [
            f"[{index}:v:0]setpts=PTS-STARTPTS,fps=30,setsar=1,format=yuv420p,"
            f"tpad=stop_mode=clone:stop_duration=0.1,trim=duration={duration:.9f}[v{index}]",
            f"[{index}:a:0]aresample=48000,asetpts=PTS-STARTPTS,"
            f"apad,atrim=duration={duration:.9f}[a{index}]",
        ]
        labels.append(f"[v{index}][a{index}]")
        timeline.append({"file": path.name, "start": elapsed, "duration": duration})
        elapsed += duration
    filters.append("".join(labels) + f"concat=n={len(clips)}:v=1:a=1[v][a]")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-v", "warning", "-nostdin", "-n", *inputs,
        "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
        "-map_metadata", "-1", "-c:v", "libx264", "-preset", "medium", "-crf", "17",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(args.output),
    ], check=True)
    result = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_format", "-of", "json", str(args.output)]))
    duration = float(result["format"]["duration"])
    if abs(duration - elapsed) > 0.1:
        raise RuntimeError("拼接时长与七段原片总时长不符")
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-i", str(args.output),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], check=True)
    args.output.with_suffix(".timeline.json").write_text(json.dumps({
        "duration": duration, "clips": timeline, "decode_passed": True,
        "source_sha256": hashlib.sha256(args.output.read_bytes()).hexdigest(),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"拼接完成：{len(clips)} 段，{duration:.3f} 秒 → {args.output}")


if __name__ == "__main__":
    main()
