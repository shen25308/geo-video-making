#!/usr/bin/env python3
"""Replace the compact table in the recovered four-video delivery.

The input image is the earlier delivery's screenshot-style reconstruction,
not the unavailable original attachment. Audio and existing subtitle files are
preserved. This script never modifies the inputs.
"""
import argparse
import concurrent.futures
import hashlib
import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path


VARIANTS = (
    "01_original_1.00x",
    "02_office_0.88x",
    "03_study_0.93x",
    "04_plants_0.95x",
)
# All inputs have 1226 frames. The existing compact table occupies frames
# 428..716, with a one-frame difference between speed variants. One guard
# frame on each side prevents the old table flashing at a boundary.
FIRST_FRAME, LAST_FRAME = 426, 718
IMAGE_NOTE = (
    "Screenshot-style image recovered from the earlier delivery; recreated "
    "from the user's screenshot, not original attachment bytes."
)


def run(command):
    return subprocess.run(command, check=True, capture_output=True).stdout


def probe(path):
    return json.loads(run([
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(path),
    ]))


def video_stream(info):
    return next(s for s in info["streams"] if s["codec_type"] == "video")


def frame_times(path):
    data = json.loads(run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "frame=pts_time", "-of", "json", str(path),
    ]))
    return [float(frame["pts_time"]) for frame in data["frames"]]


def audio_hash(path):
    return run([
        "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
        "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-",
    ]).decode().strip()


def file_hash(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def render_variant(stem, source_dir, image, output_dir):
    source = source_dir / f"{stem}.mp4"
    target = output_dir / source.name
    source_info = probe(source)
    source_video = video_stream(source_info)
    if (source_video["width"], source_video["height"]) != (544, 960):
        raise ValueError(f"Unexpected source dimensions: {source}")
    source_times = frame_times(source)
    if len(source_times) != 1226:
        raise ValueError(f"Unexpected frame count: {source}")
    timescale = Fraction(source_video["time_base"]).denominator
    filters = (
        "[1:v]scale=528:240:flags=lanczos,"
        "pad=528:266:0:13:color=white,setsar=1[table];"
        "[0:v][table]overlay=x=8:y=686:eof_action=repeat:"
        f"enable='between(n,{FIRST_FRAME},{LAST_FRAME})'[video]"
    )
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-copyts", "-i", str(source), "-i", str(image),
        "-filter_complex_threads", "1", "-filter_complex", filters,
        "-map", "[video]", "-map", "0:a:0", "-map_metadata", "0",
        "-c:v", "libx264", "-preset", "fast", "-crf", "17",
        "-threads", "2", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
        "-enc_time_base", "-1", "-video_track_timescale", str(timescale),
        "-c:a", "copy", "-avoid_negative_ts", "disabled",
        "-movflags", "+faststart", str(target),
    ])
    run(["ffmpeg", "-v", "error", "-i", str(target), "-f", "null", "-"])
    target_info = probe(target)
    target_video = video_stream(target_info)
    target_times = frame_times(target)
    if len(target_times) != len(source_times):
        raise ValueError(f"Frame count changed: {stem}")
    max_pts_delta = max(abs(a - b) for a, b in zip(source_times, target_times))
    if max_pts_delta > 0.001:
        raise ValueError(f"Frame timestamps changed: {stem}: {max_pts_delta}")
    source_audio_hash = audio_hash(source)
    if audio_hash(target) != source_audio_hash:
        raise ValueError(f"Audio packet payload changed: {stem}")
    subtitle = source.with_suffix(".srt")
    shutil.copy2(subtitle, target.with_suffix(".srt"))
    if file_hash(subtitle) != file_hash(target.with_suffix(".srt")):
        raise ValueError(f"Subtitles changed: {stem}")
    metadata = json.loads(source.with_suffix(".json").read_text())
    revision = {
        "change": "Replaced compact table with full screenshot-style landscape table",
        "image_provenance": IMAGE_NOTE,
        "image_sha256": file_hash(image),
        "source_video_sha256": file_hash(source),
        "panel_xywh": [8, 686, 528, 266],
        "image_xywh": [8, 699, 528, 240],
        "guard_frame_interval": [FIRST_FRAME, LAST_FRAME],
        "overlay_approx_seconds": [source_times[FIRST_FRAME], source_times[LAST_FRAME]],
        "audio_packet_sha256": source_audio_hash,
        "audio_bitstream_preserved": True,
        "subtitle_sha256": file_hash(subtitle),
        "subtitle_bytes_preserved": True,
        "frame_count_preserved": True,
        "maximum_frame_timestamp_difference_seconds": max_pts_delta,
        "decode_passed": True,
    }
    metadata.update({
        "output": target.name,
        "output_duration": float(target_info["format"]["duration"]),
        "evidence_table": IMAGE_NOTE,
        "table_revision": revision,
        "decode_passed": True,
    })
    write_json(target.with_suffix(".json"), metadata)
    result = {
        "file": target.name,
        "speed": metadata["speed"],
        "duration": float(target_info["format"]["duration"]),
        "width": target_video["width"], "height": target_video["height"],
        "frames": len(target_times),
        "size": target.stat().st_size,
        "sha256": file_hash(target),
        "table_revision": revision,
    }
    print(f"Validated {target.name}: {result['duration']:.3f}s, audio/subtitles preserved", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    source_dir, image, output_dir = (
        args.input_dir.resolve(), args.image.resolve(), args.output_dir.resolve()
    )
    for stem in VARIANTS:
        for suffix in (".mp4", ".json", ".srt"):
            if not (source_dir / f"{stem}{suffix}").is_file():
                parser.error(f"Missing input: {stem}{suffix}")
    if not image.is_file():
        parser.error("Missing screenshot-style image")
    output_dir.mkdir(parents=True, exist_ok=False)
    write_json(output_dir / "report.json", {"status": "in_progress"})
    (output_dir / "images").mkdir()
    shutil.copy2(image, output_dir / "images" / "data_collected_recreated.png")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(render_variant, stem, source_dir, image, output_dir) for stem in VARIANTS]
        records = [future.result() for future in futures]
    old_report = json.loads((source_dir / "report.json").read_text())
    write_json(output_dir / "report.json", {
        "status": "completed", "source_clips": old_report["source_clips"],
        "source_order": old_report["source_order"], "files": records,
        "evidence_table": IMAGE_NOTE,
        "visual_review": "Technical validation completed; see delivery review for sampled frames.",
    })
    (output_dir / "说明.txt").write_text(
        "九段完整口播 · 四版横版数据表修订\n\n"
        "已将原视频约14.27–23.87秒（其他版本按倍速换算）的紧凑重排表，"
        "替换为接近用户截图布局的完整横版数据表。全表保留在字幕下方，未裁切。\n"
        "表图取自较早交付包中的按截图重绘版本；文字和数字与用户截图一致，"
        "但不是原始PNG附件，字体及细节可能略有差异。高清表图随包附在images目录。\n\n"
        "01：原背景，1.00倍速；02：办公室，0.88倍速；"
        "03：书房，0.93倍速；04：绿植，0.95倍速。\n"
        "九段顺序、完整时长、字幕文件及原声保持原成片设置。"
        "检查已覆盖完整解码、全部帧时间戳、音频数据及字幕文件一致性。\n"
    )


if __name__ == "__main__":
    main()
