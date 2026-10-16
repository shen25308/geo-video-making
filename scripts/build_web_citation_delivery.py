#!/usr/bin/env python3
"""Validate and assemble the four videos with user-supplied webpage screenshots.

This creates a fresh delivery folder, without running a render or making a ZIP.
The report stays awaiting_visual_review until the production reviewer records
the new videos' visual review and marks it completed for package_result.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image

from render_prompt_tracking_batch import VARIANTS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studio"))
from captions import read_srt  # noqa: E402

SOURCE_URL = "https://peec.ai/blog/the-key-to-prompt-tracking"
STYLES = {
    "01-original": "原背景 / 白底黑字",
    "02-office-1.06x": "现代办公室 / 黄字漫画",
    "03-study-0.94x": "暖色书房 / 奶油气泡",
    "04-plants-1.12x": "绿植空间 / 青色描边",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_hashes(folder: Path) -> dict[str, str]:
    require(folder.is_dir(), f"Missing directory: {folder}")
    result = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), f"Symlinks are not deliverables: {path}")
        if path.is_file():
            result[path.relative_to(folder).as_posix()] = sha256(path)
    return result


def safe_file(root: Path, relative: str) -> Path:
    name = Path(relative)
    require(not name.is_absolute() and ".." not in name.parts, f"Invalid relative path: {relative}")
    path = root / name
    require(path.resolve().is_relative_to(root.resolve()), f"Path leaves source directory: {relative}")
    require(path.is_file() and not path.is_symlink(), f"Missing regular file: {path}")
    return path


def probe(path: Path) -> dict:
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
    ], text=True))


def compressed_audio_hash(path: Path) -> str:
    """Hash copied compressed audio packets, not decoded PCM or MP4 metadata."""
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
        "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-",
    ], capture_output=True, text=True, check=True)
    require(not result.stderr.strip(), f"Audio hash warnings for {path.name}: {result.stderr}")
    value = result.stdout.strip()
    require(value.startswith("SHA256=") and len(value.removeprefix("SHA256=")) == 64,
            f"Unexpected audio hash output for {path.name}")
    return value.removeprefix("SHA256=")


def check_screenshots(job: Path, duration: float) -> tuple[dict, dict]:
    timeline = read_json(job / "citation-timeline.json")
    provenance = read_json(job / "research/user-screenshot-provenance.json")
    require(timeline["source_kind"] == "user_provided_webpage_screenshot", "Screenshots must be user-provided")
    require(timeline["source_url"] == SOURCE_URL, "Unexpected citation URL")
    require(timeline["entries"] == provenance["entries"], "Timeline and screenshot provenance disagree")
    require(provenance["source_kind"] == timeline["source_kind"], "Screenshot source kinds disagree")
    entries = timeline["entries"]
    require(len(entries) == 5, "Expected five timed screenshot crops")
    originals = job / "research/user-originals"
    manifest = read_json(originals / "manifest.json")
    require(len(manifest) == 4, "Expected four user-supplied original screenshots")
    checked_originals = []
    for item in manifest:
        # The intake manifest records a repository-relative path; only its known
        # basename is used when checking the copied originals directory.
        path = safe_file(originals, Path(item["file"]).name)
        require(sha256(path) == item["sha256"], f"Original screenshot hash mismatch: {path.name}")
        with Image.open(path) as image:
            require(list(image.size) == item["size"], f"Original screenshot size mismatch: {path.name}")
            image.verify()
        checked_originals.append({"file": f"research/user-originals/{path.name}",
                                  "sha256": item["sha256"], "dimensions": item["size"]})
    previous_end = 0.0
    checked_crops = []
    for entry in entries:
        original = safe_file(job, entry["source_file"])
        crop = safe_file(job, entry["image"])
        require(original.parent == originals, "Crop source must be a user original")
        require(crop.parent == job / "research/crops", "Overlay must be a prepared screenshot crop")
        require(sha256(original) == entry["source_sha256"], f"Crop source hash mismatch: {original.name}")
        require(sha256(crop) == entry["sha256"], f"Screenshot crop hash mismatch: {crop.name}")
        start, end = float(entry["start"]), float(entry["end"])
        require(previous_end <= start < end <= duration + 0.001, "Screenshot intervals must be ordered and nonoverlapping")
        previous_end = end
        x, y, width, height = entry["crop_xywh"]
        with Image.open(original) as source_image, Image.open(crop) as cropped_image:
            require(0 <= x < x + width <= source_image.width and
                    0 <= y < y + height <= source_image.height, f"Invalid crop rectangle: {crop.name}")
            require(cropped_image.size == (width, height), f"Crop dimensions differ: {crop.name}")
            expected = source_image.crop((x, y, x + width, y + height)).convert("RGBA")
            require(expected.tobytes() == cropped_image.convert("RGBA").tobytes(),
                    f"Crop pixels differ from original screenshot: {crop.name}")
        checked_crops.append({"file": entry["image"], "sha256": entry["sha256"],
                              "crop_xywh": entry["crop_xywh"], "pixel_identity_passed": True,
                              "source_start": start, "source_end": end})
    used = sorted({entry["source_image_number"] for entry in entries})
    require(used == sorted(timeline["selected_images"]), "Selected screenshot list disagrees with timeline")
    return timeline, {"original_count": len(manifest), "selected_original_count": len(used),
                      "overlay_crop_count": len(entries), "originals": checked_originals,
                      "crops": checked_crops, "pixel_identity_passed": True,
                      "source_kind": timeline["source_kind"], "captured_by_this_task": False}


def check_video(name: str, speed: float, job: Path, source_job: Path,
                old_delivery: Path, source_duration: float) -> dict:
    final = job / "renders" / name / "final.mp4"
    base = source_job / "renders" / name / "video.mp4"
    require(final.is_file() and base.is_file(), f"Missing final or pre-citation source video: {name}")
    info = probe(final)
    videos = [s for s in info["streams"] if s["codec_type"] == "video"]
    audios = [s for s in info["streams"] if s["codec_type"] == "audio"]
    require(len(videos) == len(audios) == 1, f"Expected one video and one audio stream: {name}")
    video, audio = videos[0], audios[0]
    duration, audio_duration = float(video["duration"]), float(audio["duration"])
    require((video["width"], video["height"]) == (720, 1280), f"Wrong video dimensions: {name}")
    require(abs(duration - source_duration / speed) < 0.2, f"Wrong video duration: {name}")
    require(abs(audio_duration - duration) < 0.2, f"Audio/video duration mismatch: {name}")
    decoded = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-i", str(final),
        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
    ], capture_output=True, text=True)
    require(decoded.returncode == 0 and not decoded.stderr.strip(), f"Decode failed for {name}: {decoded.stderr}")
    srt = old_delivery / f"{name}.srt"
    require(srt.read_bytes() == (job / "renders" / name / "video.srt").read_bytes(),
            f"New render's subtitles differ from previous delivery: {name}")
    require((old_delivery / "source.srt").read_bytes() ==
            (job / "renders" / name / "source.srt").read_bytes(), f"Source subtitle mismatch: {name}")
    cues = read_srt(srt)
    require(len(cues) == 40, f"Wrong subtitle count: {name}")
    require(all(0 <= c["start"] < c["end"] <= duration + 0.12 for c in cues), f"Subtitle boundary failure: {name}")
    require(all(a["end"] <= b["start"] for a, b in zip(cues, cues[1:])), f"Overlapping subtitles: {name}")
    source_audio_hash = compressed_audio_hash(base)
    final_audio_hash = compressed_audio_hash(final)
    require(source_audio_hash == final_audio_hash, f"Compressed audio changed: {name}")
    return {"file": f"{name}.mp4", "speed": speed, "style": STYLES[name],
            "width": video["width"], "height": video["height"], "fps": video["avg_frame_rate"],
            "duration": duration, "audio_duration": audio_duration, "audio_codec": audio["codec_name"],
            "full_decode_passed": True, "caption_count": len(cues), "caption_timing_passed": True,
            "subtitle_sha256": sha256(srt), "subtitles_unchanged": True, "mirror": False,
            "sha256": sha256(final), "compressed_audio_unchanged": True,
            "audio_hash_method": "ffmpeg -map 0:a:0 -c:a copy -f hash -hash sha256; compressed audio packets",
            "source_compressed_audio_sha256": source_audio_hash,
            "final_compressed_audio_sha256": final_audio_hash,
            "audio_comparison_source": f"{source_job.name}/renders/{name}/video.mp4"}


def build(source_job: Path, job: Path, old_delivery: Path, output: Path) -> None:
    require(not output.exists(), f"Output already exists; use a fresh directory: {output}")
    old_report = read_json(old_delivery / "report.json")
    plan = read_json(old_delivery / "edit_plan.json")
    source_duration = float(plan["duration"])
    timeline, screenshot_checks = check_screenshots(job, source_duration)
    overlay_report = read_json(job / "renders/overlay-report.json")
    require(overlay_report.get("preview") is False, "Only complete renders can be delivered")
    require(overlay_report.get("source_kind") == "user_provided_webpage_screenshot", "Wrong overlay source")
    require(overlay_report["timeline"]["entries"] == timeline["entries"], "Render report uses a different timeline")
    graphics_source_hashes = file_hashes(old_delivery / "graphics")
    publication_images = [f"video-12/{variant}/{index:02}.png" for variant in "ABCD" for index in range(1, 5)]
    for relative in publication_images:
        with Image.open(old_delivery / "graphics" / relative) as image:
            require(image.size == (1080, 1440), f"Wrong publication image dimensions: {relative}")
            image.verify()
    videos = []
    for name, _, _, speed in VARIANTS:
        print(f"Validating complete video and unchanged audio: {name}", flush=True)
        videos.append(check_video(name, speed, job, source_job, old_delivery, source_duration))

    output.mkdir(parents=True)
    for name, _, _, _ in VARIANTS:
        shutil.copy2(job / "renders" / name / "final.mp4", output / f"{name}.mp4")
        shutil.copy2(old_delivery / f"{name}.srt", output / f"{name}.srt")
    shutil.copytree(old_delivery / "graphics", output / "graphics")
    require(file_hashes(output / "graphics") == graphics_source_hashes, "Copied graphics changed")
    for name in ("source.srt", "subtitle_review.json", "edit_plan.json"):
        shutil.copy2(old_delivery / name, output / name)
    (output / "research").mkdir()
    for directory in ("user-originals", "crops"):
        shutil.copytree(job / "research" / directory, output / "research" / directory)
    shutil.copy2(job / "research/user-screenshot-provenance.json", output / "research/user-screenshot-provenance.json")
    shutil.copy2(job / "citation-timeline.json", output / "citation-timeline.json")
    for name in ("verified_sources.json", "exact_quotes.json"):
        shutil.copy2(old_delivery / "research" / name, output / "research" / name)
    # Deliberately copy no previous video previews, redrawn citation cards, or
    # browser-capture plan/provenance. The unchanged graphics preview is a post preview.
    graphics_check = {"count": 16, "dimensions": [1080, 1440],
                      "publication_files": [f"graphics/{name}" for name in publication_images],
                      "all_files_unchanged": True, "source_file_count": len(graphics_source_hashes),
                      "sha256_by_relative_path": graphics_source_hashes, "passed": True}
    visual_review = {"status": "pending", "new_video_review": "Pending reviewer inspection of this screenshot-overlay render",
                     "continuous_playback_review": False,
                     "graphics": "Unchanged byte-for-byte from the previously reviewed 16-image delivery",
                     "prior_graphics_review": old_report.get("visual_review", {}).get("graphics")}
    technical_checks = {"status": "technical_checks_passed_visual_review_pending", "videos": videos,
                        "graphics": graphics_check, "screenshots": screenshot_checks,
                        "visual_review": visual_review}
    write_json(output / "technical-checks.json", technical_checks)
    readme = """GEO / Prompt tracking — 用户网页截图版：四版视频与四套小红书图文

视频：
01-original.mp4：原背景、原速、白底黑字，字幕位于嘴巴下方。
02-office-1.06x.mp4：现代办公室、1.06倍、黄色漫画字幕。
03-study-0.94x.mp4：暖色书房、0.94倍、奶油色气泡字幕。
04-plants-1.12x.mp4：绿植空间、1.12倍、青色描边字幕。

8段素材按观点开场→研究→方法对照→结论→误差说明→结尾拼接，删除约1.07秒明确静音，原速约49.13秒。保留人物与声音，未镜像。截图替换阶段直接复制对应变速版本的压缩音轨；逐个SHA-256核对一致。

本版引用素材来自用户提供的“归档.zip”内4张Peec AI原网页截图，本任务没有用浏览器截取这些图片。实际采用其中第1、2、4张，作5处矩形原像素裁切，再等比缩放、分时叠加到人物和字幕下方（画面x=20..700、y=900..1250内）；不将人物替换为全屏图片，不改写截图文字或网页排版。第3张含与本论述无关的12-prompts悬浮提示，未用于视频；原截图全部保存在research/user-originals。

5个截图区域分别对应研究样本、50个问题的测试设定、月度±6.1个百分点、问题覆盖面与重复次数、50次/日设定下12.4个百分点的日间波动。用户截图未展示±13.2个百分点，因此该句没有插入不对应的截图。完整原图、裁切图、SHA-256与时间轴分别见research/user-originals、research/crops、research/user-screenshot-provenance.json和citation-timeline.json。时间轴采用原速拼接片时间；各版本按其倍速换算显示区间。

来源：Peec AI，The key to prompt tracking，2026-09-29。
https://peec.ai/blog/the-key-to-prompt-tracking
保留口播原声；原文的±6.1、±13.2和12.4均为百分点，12.4只对应50次/日的设定。口播中的百分比说法不能替代原文口径。

图文：graphics/index.html可浏览四套内容，A、B、C、D分别为研究读数、周报写作、异常排查、执行模板。每套4张1080×1440图片，共16张发布图，另有标题、正文、话题、置顶评论和来源文件。所有图文文件与上一版逐文件SHA-256一致，没有自动发布小红书。

字幕：每个MP4有同名SRT；source.srt使用原速拼接片时间轴。字幕经small/medium多模型交叉识别和资料校订，未做人工逐字听审。字幕和图文均沿用上一版。

技术检查：4个完整视频解码通过；尺寸、时长、字幕数量/边界/不重叠、压缩音轨哈希及16张发布图尺寸均已核对。裁切图与对应原截图的像素区域逐个核对一致。新视频视觉检查状态以report.json和technical-checks.json为准；构建时为pending，须完成本版抽帧检查并记录后才可作为成品打包。抽帧检查不等同连续播放人工验收。
"""
    (output / "README.txt").write_text(readme, encoding="utf-8")
    summary = {"status": "awaiting_visual_review", "kind": "production_batch",
               "batch": "prompt-tracking-four-20261016-web-citations",
               "counts": {"videos": 4, "graphic_sets": 4, "publication_images": 16,
                          "user_original_screenshots": screenshot_checks["original_count"],
                          "selected_original_screenshots": screenshot_checks["selected_original_count"],
                          "timed_screenshot_overlays": screenshot_checks["overlay_crop_count"]},
               "original_uploads": 8, "input_seconds": plan["original_duration"],
               "edited_seconds": source_duration, "removed_silence_seconds": plan["removed_duration"],
               "order": plan["order"], "variants": videos,
               "subtitles_review": old_report["subtitles_review"], "visual_review": visual_review,
               "source_url": SOURCE_URL, "source_kind": "user_provided_webpage_screenshot",
               "source_provenance": "Four user-supplied Peec AI webpage screenshots from 归档.zip; not captured by this task",
               "citation_note": "Five pixel-exact screenshot crops from three originals, proportionally scaled and overlaid below the speaker/captions at separate times; no full-screen replacement",
               "screenshot_omissions": timeline["omissions"],
               "raw_sources_included": {"original_upload_videos": False, "user_webpage_screenshots": True},
               "audio_preservation": "All four copied compressed audio tracks match the corresponding pre-citation renders/video.mp4 SHA-256",
               "graphics_unchanged": True, "old_video_previews_included": False,
               "redrawn_video_citation_cards_included": False,
               "technical_checks_passed": True}
    summary["deliverables"] = sorted([str(p.relative_to(output)) for p in output.rglob("*") if p.is_file()] + ["report.json"])
    write_json(output / "report.json", summary)
    print(json.dumps({"delivery": str(output), "status": summary["status"],
                      "files": len(summary["deliverables"]), "counts": summary["counts"]}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-job", type=Path, default=ROOT / "outputs/20261016-four-versions")
    parser.add_argument("--job", type=Path, default=ROOT / "outputs/20261016-web-citations")
    parser.add_argument("--old-delivery", type=Path, help="Defaults to SOURCE_JOB/delivery")
    parser.add_argument("--output-dir", type=Path, help="Defaults to JOB/delivery")
    args = parser.parse_args()
    source_job, job = args.source_job.resolve(), args.job.resolve()
    old_delivery = (args.old_delivery or source_job / "delivery").resolve()
    output = (args.output_dir or job / "delivery").resolve()
    build(source_job, job, old_delivery, output)


if __name__ == "__main__":
    main()
