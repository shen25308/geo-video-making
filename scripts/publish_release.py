#!/usr/bin/env python3
"""Publish one ZIP containing exactly the four fixed, validated MP4 videos."""
import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile


EXPECTED_FILES = (
    "01-original.mp4",
    "02-office-comic-088.mp4",
    "03-study-bubble-093.mp4",
    "04-plants-electric-096.mp4",
)
ARCHIVE_NAME = "videos.zip"


def command_json(command):
    return json.loads(subprocess.check_output(command, text=True))


def validate_deliverables(directory):
    """Refuse extras, partial files, missing audio, and decoding failures."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError(f"成片目录不存在：{directory}")
    actual = {path.name for path in directory.iterdir()}
    if actual != set(EXPECTED_FILES):
        raise ValueError(
            f"成片目录必须只有固定四个 MP4；缺少 {sorted(set(EXPECTED_FILES) - actual)}；"
            f"多出 {sorted(actual - set(EXPECTED_FILES))}")
    files = tuple(directory / name for name in EXPECTED_FILES)
    for path in files:
        if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
            raise ValueError(f"成片必须是非空普通文件：{path}")
        info = command_json([
            "ffprobe", "-v", "error", "-show_streams", "-show_format",
            "-of", "json", str(path),
        ])
        kinds = {stream.get("codec_type") for stream in info.get("streams", [])}
        if not {"video", "audio"} <= kinds:
            raise ValueError(f"成片必须同时包含视频和原声音轨：{path}")
        duration = float(info.get("format", {}).get("duration", 0))
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError(f"成片时长无效：{path}")
        subprocess.run([
            "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(path),
            "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
        ], check=True)
    return files


def validate_archive(archive):
    """Inspect the flat whitelist and CRCs; no reports or directory entries."""
    with zipfile.ZipFile(archive) as packed:
        entries = packed.infolist()
        if len(entries) != len(EXPECTED_FILES) or {entry.filename for entry in entries} != set(EXPECTED_FILES):
            raise ValueError("ZIP 内必须只有固定四个 MP4，且不能包含子目录或重复文件")
        if any(entry.is_dir() or entry.file_size <= 0 or entry.flag_bits & 1 for entry in entries):
            raise ValueError("ZIP 内的四个 MP4 必须非空且未加密")
        corrupt = packed.testzip()
        if corrupt:
            raise ValueError(f"ZIP 文件校验失败：{corrupt}")


def create_archive(files, archive):
    """Store already-compressed MP4s with fixed metadata and flat names."""
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as packed:
        for path in files:
            entry = zipfile.ZipInfo(path.name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_STORED
            entry.external_attr = 0o100644 << 16
            entry.file_size = path.stat().st_size
            with path.open("rb") as source, packed.open(entry, "w", force_zip64=True) as dest:
                shutil.copyfileobj(source, dest, length=1024 * 1024)
    validate_archive(archive)
    # GitHub accepts individual release assets smaller than 2 GiB.
    if archive.stat().st_size >= 2 * 1024 ** 3:
        raise ValueError("四片 ZIP 超过 GitHub Release 单附件的 2 GiB 上限，未创建 Release")


def validate_remote_assets(info, expected_size):
    assets = info.get("assets", [])
    if len(assets) != 1:
        raise ValueError("Release 附件必须只有一个 videos.zip")
    asset = assets[0]
    if (asset.get("name") != ARCHIVE_NAME or asset.get("size") != expected_size
            or asset.get("state") != "uploaded"):
        raise ValueError("Release ZIP 的文件名、大小或上传状态不匹配")


def publish(directory, repo, run_id, run_attempt, target):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("repo 必须是 OWNER/REPOSITORY")
    if run_id <= 0 or run_attempt <= 0:
        raise ValueError("run_id 和 run_attempt 必须是正整数")
    if not re.fullmatch(r"[a-fA-F0-9]{40}", target):
        raise ValueError("target 必须是完整的 40 位提交 SHA")
    files = validate_deliverables(directory)
    tag = f"geo-video-{run_id}-{run_attempt}"
    with tempfile.TemporaryDirectory(prefix="geo-video-release-") as temp:
        archive = Path(temp) / ARCHIVE_NAME
        create_archive(files, archive)
        refs = command_json(["gh", "api", f"repos/{repo}/git/matching-refs/tags/{tag}"])
        if any(ref.get("ref") == f"refs/tags/{tag}" for ref in refs):
            raise ValueError(f"标签已存在，拒绝修改先前交付：{tag}")
        subprocess.run([
            "gh", "release", "create", tag, "--repo", repo, "--target", target,
            "--draft", "--title", f"四版视频 · {run_id} · 第 {run_attempt} 次运行",
            "--notes", "先按输入顺序拼接并修剪停顿，再制作四版全片。"
            "唯一交付附件 videos.zip 内只有四个 MP4：原版、办公室 0.88 倍、"
            "书房 0.93 倍、绿植 0.96 倍。",
        ], check=True)
        subprocess.run([
            "gh", "release", "upload", tag, str(archive), "--repo", repo,
        ], check=True)
        remote = command_json([
            "gh", "release", "view", tag, "--repo", repo, "--json", "isDraft,assets,url",
        ])
        if remote.get("isDraft") is not True:
            raise ValueError("本次 Release 不再是草稿，停止发布")
        validate_remote_assets(remote, archive.stat().st_size)
        subprocess.run([
            "gh", "release", "edit", tag, "--repo", repo, "--draft=false", "--latest",
        ], check=True)
    return f"https://github.com/{repo}/releases/tag/{tag}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--run-attempt", required=True, type=int)
    parser.add_argument("--target", required=True, help="Full commit SHA for the new tag")
    args = parser.parse_args()
    try:
        url = publish(args.directory, args.repo, args.run_id, args.run_attempt, args.target)
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"未完成 Release 发布：{exc}\n若已创建本次草稿，它将保留用于排查，不会删除旧 Release。\n")
    print(f"已发布唯一交付 ZIP：{url}")


if __name__ == "__main__":
    main()
