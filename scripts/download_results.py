#!/usr/bin/env python3
"""Download a four-video ZIP, retaining numeric or original legacy names unchanged."""
import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import zipfile

try:
    from scripts.publish_release import LEGACY_ARCHIVE_NAME, command_json, validate_archive, validate_remote_assets
    from scripts.video_names import LEGACY_FILES, archive_name, parse_start_number
except ModuleNotFoundError:
    from publish_release import LEGACY_ARCHIVE_NAME, command_json, validate_archive, validate_remote_assets
    from video_names import LEGACY_FILES, archive_name, parse_start_number

ROOT = Path(__file__).resolve().parents[1]
REPO = "shen25308/geo-video-making"


def download(run_id=None, repo=REPO):
    if run_id is None:
        runs = command_json([
            "gh", "run", "list", "--repo", repo, "--workflow", "cloud-video.yml",
            "--status", "success", "--limit", "1", "--json", "databaseId",
        ])
        if not runs:
            raise ValueError("尚无成功的云端制作任务。请先在 Actions 运行云端四版视频制作。")
        run_id = runs[0]["databaseId"]
    if run_id <= 0:
        raise ValueError("run_id 必须是正整数")
    info = command_json(["gh", "api", f"repos/{repo}/actions/runs/{run_id}"])
    if (info.get("status") != "completed" or info.get("conclusion") != "success"
            or info.get("path", "").split("@", 1)[0] != ".github/workflows/cloud-video.yml"):
        raise ValueError("指定任务不是成功完成的四版视频工作流，请查看 Actions 状态。")
    tag = f"geo-video-{run_id}-{info['run_attempt']}"
    release = command_json([
        "gh", "release", "view", tag, "--repo", repo, "--json", "isDraft,assets",
    ])
    if release.get("isDraft") is not False:
        raise ValueError("本次 Release 尚未通过检查并正式发布")
    assets = release.get("assets", [])
    size = assets[0].get("size", 0) if assets else 0
    if not isinstance(size, int) or size <= 0:
        raise ValueError("Release ZIP 附件为空或缺失")
    name = assets[0].get("name", "")
    if name == LEGACY_ARCHIVE_NAME:
        batch_number = None
    else:
        if not isinstance(name, str) or not name.endswith(".zip"):
            raise ValueError("Release 附件必须以批次正整数命名，例如 8.zip")
        batch_number = parse_start_number(name[:-4])
        if name != archive_name(batch_number):
            raise ValueError("Release ZIP 文件名必须与批次编号一致")
    validate_remote_assets(release, size, name)
    dest = ROOT / "downloads" / f"run-{run_id}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    dest.mkdir(parents=True, exist_ok=False)
    subprocess.run([
        "gh", "release", "download", tag, "--repo", repo,
        "--pattern", name, "--dir", str(dest),
    ], check=True)
    archive = dest / name
    if archive.stat().st_size != size:
        raise ValueError(f"下载大小不匹配，请重新下载：{archive}")
    # Infer numbered batches; accept the exact original whitelist for old Releases.
    # Reading never renames, extracts, or rewrites a previously delivered archive.
    names = validate_archive(archive, start_number=batch_number)
    if batch_number is None and names != LEGACY_FILES:
        raise ValueError("旧 videos.zip 只接受原有四个文件名；新批次必须使用编号 ZIP")
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", nargs="?", type=int)
    args = parser.parse_args()
    try:
        archive = download(args.run_id)
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"未完成下载：{exc}\n")
    print(f"已下载（ZIP 内只有四个 MP4）：{archive}")


if __name__ == "__main__":
    main()
