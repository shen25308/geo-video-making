#!/usr/bin/env python3
"""Publish one numbered batch ZIP containing exactly four batch.variant MP4s."""
import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

try:
    from scripts.video_names import archive_name, expected_files, parse_start_number, validate_names
except ModuleNotFoundError:
    from video_names import archive_name, expected_files, parse_start_number, validate_names

LEGACY_ARCHIVE_NAME = "videos.zip"


def command_json(command):
    return json.loads(subprocess.check_output(command, text=True))


def validate_deliverables(directory, start_number):
    """Refuse extras, partial files, missing audio, and decoding failures."""
    start_number = parse_start_number(start_number)
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError(f"成片目录不存在：{directory}")
    names = validate_names([path.name for path in directory.iterdir()], start_number=start_number)
    files = tuple(directory / name for name in names)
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


def validate_archive(archive, start_number=None):
    """Check four numbered names and CRCs; allow exact old names only when reading."""
    with zipfile.ZipFile(archive) as packed:
        entries = packed.infolist()
        names = validate_names([entry.filename for entry in entries], start_number=start_number,
                               allow_legacy=start_number is None)
        if any(entry.is_dir() or entry.file_size <= 0 or entry.flag_bits & 1 for entry in entries):
            raise ValueError("ZIP 内的四个 MP4 必须非空且未加密")
        corrupt = packed.testzip()
        if corrupt:
            raise ValueError(f"ZIP 文件校验失败：{corrupt}")
    return names


def create_archive(files, archive, start_number):
    """Store already-compressed MP4s with fixed metadata and flat names."""
    start_number = parse_start_number(start_number)
    files = tuple(Path(path) for path in files)
    names = validate_names([path.name for path in files], start_number=start_number)
    by_name = {path.name: path for path in files}
    for path in files:
        if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
            raise ValueError(f"成片必须是非空普通文件：{path}")
    archive = Path(archive)
    if archive.name != archive_name(start_number):
        raise ValueError(f"本批 ZIP 必须命名为 {archive_name(start_number)}")
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as packed:
        for name in names:
            path = by_name[name]
            entry = zipfile.ZipInfo(path.name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_STORED
            entry.external_attr = 0o100644 << 16
            entry.file_size = path.stat().st_size
            with path.open("rb") as source, packed.open(entry, "w", force_zip64=True) as dest:
                shutil.copyfileobj(source, dest, length=1024 * 1024)
    validate_archive(archive, start_number=start_number)
    # GitHub accepts individual release assets smaller than 2 GiB.
    if archive.stat().st_size >= 2 * 1024 ** 3:
        raise ValueError("四片 ZIP 超过 GitHub Release 单附件的 2 GiB 上限，未创建 Release")


def validate_remote_assets(info, expected_size, expected_name):
    assets = info.get("assets", [])
    if len(assets) != 1:
        raise ValueError(f"Release 附件必须只有一个 {expected_name}")
    asset = assets[0]
    if (asset.get("name") != expected_name or asset.get("size") != expected_size
            or asset.get("state") != "uploaded"):
        raise ValueError("Release ZIP 的文件名、大小或上传状态不匹配")


def publish(directory, repo, run_id, run_attempt, target, start_number):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("repo 必须是 OWNER/REPOSITORY")
    if run_id <= 0 or run_attempt <= 0:
        raise ValueError("run_id 和 run_attempt 必须是正整数")
    if not re.fullmatch(r"[a-fA-F0-9]{40}", target):
        raise ValueError("target 必须是完整的 40 位提交 SHA")
    start_number = parse_start_number(start_number)
    files = validate_deliverables(directory, start_number)
    tag = f"geo-video-{run_id}-{run_attempt}"
    with tempfile.TemporaryDirectory(prefix="geo-video-release-") as temp:
        archive = Path(temp) / archive_name(start_number)
        create_archive(files, archive, start_number)
        refs = command_json(["gh", "api", f"repos/{repo}/git/matching-refs/tags/{tag}"])
        if any(ref.get("ref") == f"refs/tags/{tag}" for ref in refs):
            raise ValueError(f"标签已存在，拒绝修改先前交付：{tag}")
        subprocess.run([
            "gh", "release", "create", tag, "--repo", repo, "--target", target,
            "--draft", "--title", f"四版视频 · 批次 {start_number} · {run_id} · 第 {run_attempt} 次运行",
            "--notes", "先按输入顺序拼接并修剪停顿，再制作四版全片。"
            f"唯一交付附件 {archive.name} 内只有 {', '.join(expected_files(start_number))}，"
            "依次对应原版、办公室 0.88 倍、"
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
        validate_remote_assets(remote, archive.stat().st_size, archive.name)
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
    parser.add_argument("--start-number", required=True, type=parse_start_number,
                        help="本批的正整数编号，例如 8 得到 8.zip，内含 8.1.mp4 至 8.4.mp4")
    args = parser.parse_args()
    try:
        url = publish(args.directory, args.repo, args.run_id, args.run_attempt, args.target, args.start_number)
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"未完成 Release 发布：{exc}\n若已创建本次草稿，它将保留用于排查，不会删除旧 Release。\n")
    print(f"已发布唯一交付 ZIP：{url}")


if __name__ == "__main__":
    main()
