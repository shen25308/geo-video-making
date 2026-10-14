#!/usr/bin/env python3
"""Reproduce the reviewed eight-clip edit and its four complete deliverables."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/multimodal-four-20261014"
sys.path.insert(0, str(ROOT / "studio"))
from captions import read_srt


def run(args):
    subprocess.run([str(a) for a in args], check=True)


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
    ]))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def config():
    return json.loads((INPUT / "recipe.json").read_text(encoding="utf-8"))


def check_captions(path, duration, expected_count):
    cues = read_srt(path)
    if len(cues) != expected_count:
        raise ValueError(f"Unexpected subtitle count: {path}")
    for i, cue in enumerate(cues):
        if not 0 <= cue["start"] < cue["end"] <= duration + 0.03:
            raise ValueError(f"Subtitle outside timeline: {path}, cue {i + 1}")
        if i and cues[i - 1]["end"] > cue["start"]:
            raise ValueError(f"Overlapping subtitles: {path}, cue {i + 1}")


def validate_inputs(recipe):
    for clip in recipe["clips"]:
        path = INPUT / clip["file"]
        if path.stat().st_size != clip["bytes"] or digest(path) != clip["sha256"]:
            raise ValueError(f"Original source checksum mismatch: {path}")
        info = probe(path)
        if not 0 <= clip["start"] < clip["end"] <= float(info["format"]["duration"]) + 0.001:
            raise ValueError(f"Trim outside source: {path}")
    duration = recipe["expected_master_frames"] / recipe["fps"]
    check_captions(INPUT / "source.srt", duration, recipe["caption_count"])
    print("Verified eight original clips and 35 reviewed subtitle cues.", flush=True)


def prepare(output, recipe):
    validate_inputs(recipe)
    output.mkdir(parents=True, exist_ok=False)
    normalized = output / "normalized"
    normalized.mkdir()
    durations = {}
    for clip in recipe["clips"]:
        start, end = clip["start"], clip["end"]
        dest = normalized / f'{clip["index"]:02d}.mp4'
        # Default autorotation is needed for source 08's display matrix.
        vf = (f"trim=start={start}:end={end},setpts=PTS-STARTPTS,"
              "scale=544:960:force_original_aspect_ratio=increase:flags=lanczos,"
              "crop=544:960,setsar=1,fps=30,format=yuv420p")
        af = (f"atrim=start={start}:end={end},asetpts=PTS-STARTPTS,aresample=48000,"
              f"afade=t=in:d=0.005,afade=t=out:st={end-start-.005}:d=0.005")
        run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-i", INPUT / clip["file"],
             "-vf", vf, "-af", af, "-c:v", "libx264", "-threads", "2", "-preset", "fast",
             "-crf", "16", "-c:a", "aac", "-b:a", "192k", "-ac", "1", "-map_metadata", "-1",
             "-metadata:s:v", "rotate=0", "-movflags", "+faststart", dest])
        video = next(s for s in probe(dest)["streams"] if s["codec_type"] == "video")
        if int(video["nb_frames"]) != clip["expected_normalized_frames"]:
            raise ValueError(f"Normalized frame count changed: {dest}")
        durations[clip["index"]] = float(video["duration"])
    overlap = recipe["overlap_frames"] / recipe["fps"]
    filters, inputs, timeline = [], [], []
    offset = 0.0
    for n, clip_id in enumerate(recipe["order"]):
        duration = durations[clip_id]
        inputs += ["-i", normalized / f"{clip_id:02d}.mp4"]
        filters += [f"[{n}:v]setpts=PTS-STARTPTS,fps=30[v{n}]",
                    f"[{n}:a]apad,atrim=duration={duration},asetpts=PTS-STARTPTS[a{n}]"]
        timeline.append(dict(clip=clip_id, offset=offset, duration=duration))
        offset += duration - overlap
    video_label, audio_label = "v0", "a0"
    duration = durations[recipe["order"][0]]
    for n, clip_id in enumerate(recipe["order"][1:], 1):
        filters += [f"[{video_label}][v{n}]xfade=transition=fade:duration={overlap}:"
                    f"offset={duration-overlap},fps=30[vx{n}]",
                    f"[{audio_label}][a{n}]acrossfade=d={overlap}:c1=tri:c2=tri[ax{n}]"]
        video_label, audio_label = f"vx{n}", f"ax{n}"
        duration += durations[clip_id] - overlap
    filters.append(f"[{video_label}]format=yuv420p[outv]")
    filter_path = output / "assembly_filter.txt"
    filter_path.write_text(";\n".join(filters), encoding="utf-8")
    master = output / "master.mp4"
    run(["ffmpeg", "-v", "error", "-nostdin", "-n", *inputs, "-filter_complex_threads", "1",
         "-filter_complex_script", filter_path, "-map", "[outv]", "-map", f"[{audio_label}]",
         "-c:v", "libx264", "-threads", "3", "-preset", "fast", "-crf", "17",
         "-c:a", "aac", "-b:a", "192k", "-r", "30", "-map_metadata", "-1",
         "-movflags", "+faststart", master])
    video = next(s for s in probe(master)["streams"] if s["codec_type"] == "video")
    if int(video["nb_frames"]) != recipe["expected_master_frames"]:
        raise ValueError("Assembled frame count differs from the reviewed master")
    save(output / "timeline.json", dict(order=recipe["order"], overlap=overlap,
                                       timeline=timeline, duration=duration, sha256=digest(master)))
    print(f"Prepared {master}: {video['nb_frames']} frames.", flush=True)


def validate_video(path, srt, variant, recipe, report):
    if (report.get("status") != "completed" or report.get("preview") is not False
            or report.get("mirror") is not False or report.get("decode_passed") is not True
            or report.get("speed") != variant["speed"]):
        raise ValueError(f"Missing successful full-video decode report: {path}")
    info = probe(path)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    expected = recipe["expected_master_frames"] / recipe["fps"] / variant["speed"]
    if (video["width"], video["height"]) != (recipe["width"], recipe["height"]):
        raise ValueError(f"Unexpected dimensions: {path}")
    if abs(float(video["duration"]) - expected) > 0.15:
        raise ValueError(f"Unexpected full-video duration: {path}")
    if abs(float(video["duration"]) - float(audio["duration"])) > 0.12:
        raise ValueError(f"Audio/video duration mismatch: {path}")
    check_captions(srt, float(info["format"]["duration"]), recipe["caption_count"])
    # make_video.py already decodes the entire file. Inspect real packet clocks
    # instead of a null muxer's nominal-FPS rounding for the retimed outputs.
    packets = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_packets", "-show_entries",
        "packet=stream_index,dts_time", "-of", "json", str(path)
    ]))["packets"]
    clocks = {}
    for packet in packets:
        if "dts_time" not in packet:
            continue
        index, timestamp = packet["stream_index"], float(packet["dts_time"])
        if index in clocks and timestamp <= clocks[index]:
            raise ValueError(f"Nonmonotonic packet DTS in {path}, stream {index}")
        clocks[index] = timestamp
    return dict(**variant, duration_seconds=float(info["format"]["duration"]),
                bytes=path.stat().st_size, sha256=digest(path), decode_passed=True,
                packet_dts_monotonic=True)


def render(output, master, variant_id, recipe):
    variant = next(v for v in recipe["variants"] if v["id"] == variant_id)
    output.mkdir(parents=True, exist_ok=False)
    job = output / "render"
    run([sys.executable, ROOT / "make_video.py", master, "--srt", INPUT / "source.srt",
         "--background", variant["background"], "--style", variant["style"],
         "--speed", variant["speed"], "--style-json", INPUT / "styles" / f"{variant_id}.json",
         "--no-mirror", "--mode", "full", "--approve-preview", "--output-dir", job])
    report = json.loads((job / "report.json").read_text(encoding="utf-8"))
    if report["status"] != "completed" or report["preview"] or report["mirror"]:
        raise ValueError("The producer did not finish the requested full, unmirrored video")
    validate_video(job / "video.mp4", job / "video.srt", variant, recipe, report)
    stage = output / "delivery"
    stage.mkdir()
    for source, suffix in [("video.mp4", ".mp4"), ("video.srt", ".srt"), ("report.json", ".json")]:
        shutil.copy2(job / source, stage / (variant["file"] + suffix))


def package(output, stage, recipe):
    if len(list(stage.glob("*.mp4"))) != 4:
        raise ValueError("The release requires exactly four complete MP4 files")
    metrics = []
    for variant in recipe["variants"]:
        report = json.loads((stage / (variant["file"] + ".json")).read_text(encoding="utf-8"))
        metrics.append(validate_video(stage / (variant["file"] + ".mp4"),
                                      stage / (variant["file"] + ".srt"), variant, recipe, report))
    output.mkdir(parents=True, exist_ok=False)
    for variant in recipe["variants"]:
        for suffix in (".mp4", ".srt", ".json"):
            shutil.copy2(stage / (variant["file"] + suffix), output / (variant["file"] + suffix))
    save(output / "report.json", dict(status="completed", preview=False, mirror=False,
         edited_master_seconds=recipe["expected_master_frames"] / recipe["fps"],
         source_clips=8, source_order=recipe["order"], overlap_frames=2,
         subtitle_count=35, variants=metrics,
         review="Uses the locally reviewed edit, subtitles and styles. Decode checks are technical validation."))
    (output / "使用说明.txt").write_text(
        "四个完整成片，均保留原声且不镜像。\n"
        "01 原版：1.00 倍速，原背景，嘴巴稍下方白底黑字。\n"
        "02 办公室：0.88 倍速，漫画黄字。\n"
        "03 暖色书房：0.93 倍速，气泡字幕。\n"
        "04 绿植空间：0.95 倍速，青橙字幕。\n"
        "8 段原始素材经精剪与两帧淡化拼接；原速约 42.3667 秒，35 条烧录字幕。\n"
        "变速保留原声音调。544×960，随包附同步 SRT。细发边缘可能有轻微暖色光晕。\n",
        encoding="utf-8")
    run([sys.executable, ROOT / "scripts/package_result.py", output])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["validate", "prepare", "render", "package"])
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--master", type=Path)
    parser.add_argument("--stage-dir", type=Path)
    parser.add_argument("--variant", choices=[v["id"] for v in config()["variants"]])
    args = parser.parse_args()
    recipe = config()
    if args.mode == "validate":
        validate_inputs(recipe)
    else:
        if not args.output_dir:
            parser.error("--output-dir must be a new directory")
        if args.mode == "prepare":
            prepare(args.output_dir.resolve(), recipe)
        elif args.mode == "render":
            if not args.master or not args.variant:
                parser.error("render requires --master and --variant")
            render(args.output_dir.resolve(), args.master.resolve(), args.variant, recipe)
        else:
            if not args.stage_dir:
                parser.error("package requires --stage-dir")
            package(args.output_dir.resolve(), args.stage_dir.resolve(), recipe)


if __name__ == "__main__":
    main()
