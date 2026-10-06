#!/usr/bin/env python3
"""Collect one source's full MP4 variants, with no extra files."""

import argparse
import json
from pathlib import Path
from shutil import copyfile
from zipfile import ZIP_STORED, ZipFile


VARIANTS = ("office-comic-097", "study-bubble-093", "plants-electric-088")
ADDITIONAL_VARIANTS = ("blue-neon-095", "cafe-sticker-090")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video_id", choices=tuple(f"video-{i:02}" for i in range(2, 9)))
    parser.add_argument("--batch", choices=("original", "additional"), default="original",
                        help="original：原三版；additional：本次新增两版")
    parser.add_argument("--outputs-root", type=Path, default=Path("outputs"))
    parser.add_argument("--stage-dir", type=Path, help="Folder uploaded directly as an Actions artifact")
    parser.add_argument("--zip", type=Path, help="Local ZIP containing only the selected MP4s")
    args = parser.parse_args()
    if args.stage_dir is None and args.zip is None:
        parser.error("请指定 --stage-dir、--zip 或两者")
    if args.stage_dir and args.zip and args.stage_dir.resolve() in args.zip.resolve().parents:
        parser.error("ZIP 不能放在上传目录中，否则下载产物会出现嵌套 ZIP")

    videos = []
    variants = ADDITIONAL_VARIANTS if args.batch == "additional" else VARIANTS
    for variant in variants:
        folder = args.outputs_root / args.video_id / f"{variant}-full"
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        if (report.get("status") != "completed" or report.get("mode") != "full"
                or report.get("preview") is not False or report.get("decode_passed") is not True):
            parser.error(f"不是已验证的完整成片：{folder}")
        video = folder / "video.mp4"
        if not video.is_file() or video.stat().st_size == 0:
            parser.error(f"成片缺失或为空：{video}")
        videos.append((video, f"{variant}.mp4"))

    if args.stage_dir:
        args.stage_dir.mkdir(parents=True, exist_ok=False)
        for source, name in videos:
            copyfile(source, args.stage_dir / name)
        print(args.stage_dir)

    if args.zip:
        args.zip.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(args.zip, "x", compression=ZIP_STORED) as archive:
            for source, name in videos:
                archive.write(source, arcname=name)
        print(args.zip)


if __name__ == "__main__":
    main()
