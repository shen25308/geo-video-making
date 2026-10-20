#!/usr/bin/env python3
"""Create a downloadable ZIP containing the deliverables, without intermediates."""
import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("folder", type=Path)
a = p.parse_args()
folder = a.folder.resolve()
report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
if report.get("status") != "completed":
    p.error("制作尚未成功，不能打包为成品")
target = folder.with_name(folder.name + ".zip")
with ZipFile(target, "x", compression=ZIP_DEFLATED, compresslevel=1) as archive:
    for file in sorted(folder.iterdir()):
        if file.is_file() and file.suffix in {".mp4", ".srt", ".json", ".txt"}:
            archive.write(file, arcname=f"{folder.name}/{file.name}")
print(target)
