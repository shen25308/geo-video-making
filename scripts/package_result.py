#!/usr/bin/env python3
"""Create a downloadable ZIP containing the deliverables, without intermediates."""
import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("folder", type=Path)
p.add_argument("--videos-only", action="store_true", help="仅打包顶层 MP4，ZIP 内不添加目录前缀")
p.add_argument("--report", type=Path, help="成功报告路径；默认读取 folder/report.json")
a = p.parse_args()
folder = a.folder.resolve()
report_path = a.report.resolve() if a.report else folder / "report.json"
report = json.loads(report_path.read_text(encoding="utf-8"))
if report.get("status") != "completed":
    p.error("制作尚未成功，不能打包为成品")
suffixes = {".mp4"} if a.videos_only else {".mp4", ".srt", ".json", ".txt"}
files = [file for file in sorted(folder.iterdir()) if file.is_file() and file.suffix in suffixes]
if a.videos_only and not files:
    p.error("目录中没有可交付的 MP4 视频")
target = folder.with_suffix(".zip")
with ZipFile(target, "x", compression=ZIP_DEFLATED, compresslevel=1) as archive:
    for file in files:
        archive.write(file, arcname=file.name if a.videos_only else f"{folder.name}/{file.name}")
print(target)
