#!/usr/bin/env python3
"""Fetch a successful cloud-video run into a fresh local directory."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REPO = "shen25308/geo-video-making"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run_id", nargs="?", type=int)
    a = p.parse_args()
    run_id = a.run_id
    if run_id is None:
        runs = json.loads(subprocess.check_output([
            "gh", "run", "list", "--repo", REPO, "--workflow", "cloud-video.yml",
            "--status", "success", "--limit", "1", "--json", "databaseId"], text=True))
        if not runs:
            raise SystemExit("尚无成功的云端制作任务。请先在仓库 Actions 运行云端视频制作。")
        run_id = runs[0]["databaseId"]
    if run_id <= 0:
        p.error("run_id 必须是正整数")
    info = json.loads(subprocess.check_output([
        "gh", "run", "view", str(run_id), "--repo", REPO,
        "--json", "status,conclusion,workflowName"], text=True))
    if info["status"] != "completed" or info["conclusion"] != "success":
        raise SystemExit("这次运行尚未成功完成，请查看 Actions 的处理状态。")
    dest = ROOT / "downloads" / f"run-{run_id}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    dest.mkdir(parents=True, exist_ok=False)
    subprocess.run(["gh", "run", "download", str(run_id), "--repo", REPO,
                    "--dir", str(dest)], check=True)
    print(f"已下载到：{dest}")


if __name__ == "__main__":
    main()
