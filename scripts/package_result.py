#!/usr/bin/env python3
"""Create a downloadable ZIP containing the deliverables, without intermediates."""
import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


GRAPHIC_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".md", ".txt", ".json", ".csv", ".pdf", ".html", ".srt",
}


def listed_deliverables(folder, report, allowed_suffixes):
    """Use an explicit manifest so recursive packaging never sweeps up caches."""
    names = report.get("deliverables")
    if not isinstance(names, list) or not names:
        raise ValueError("报告必须列出非空 deliverables 交付文件清单")
    if any(not isinstance(name, str) or not name for name in names):
        raise ValueError("deliverables 的每一项必须是非空相对文件路径")
    if len(set(names)) != len(names):
        raise ValueError("deliverables 中存在重复路径")
    for name in sorted(set(names) | {"report.json"}):
        relative = Path(name)
        if (relative.is_absolute() or "\\" in name or ":" in name
                or any(part in {"", ".", ".."} or part.startswith(".")
                       for part in name.split("/"))):
            raise ValueError(f"交付路径必须位于输出目录内且不得是隐藏文件：{name}")
        file = folder / relative
        if relative.suffix.lower() not in allowed_suffixes:
            raise ValueError(f"不支持的交付文件类型：{name}")
        if any((folder / Path(*relative.parts[:i])).is_symlink()
               for i in range(1, len(relative.parts) + 1)):
            raise ValueError(f"交付文件不得使用符号链接：{name}")
        if not file.resolve().is_relative_to(folder) or not file.is_file():
            raise ValueError(f"交付文件缺失或越出输出目录：{name}")
        yield file


def graphic_deliverables(folder, report):
    return listed_deliverables(folder, report, GRAPHIC_SUFFIXES)


def package_result(folder):
    folder = folder.resolve()
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    if report.get("status") != "completed":
        raise ValueError("制作尚未成功，不能打包为成品")
    if report.get("kind") == "graphic_posts":
        files = list(graphic_deliverables(folder, report))
    elif report.get("kind") == "production_batch":
        files = list(listed_deliverables(folder, report, GRAPHIC_SUFFIXES | {".mp4"}))
    else:
        # Preserve the original video behavior: only top-level deliverables.
        files = [file for file in sorted(folder.iterdir())
                 if file.is_file() and file.suffix in {".mp4", ".srt", ".json", ".txt"}]
    target = folder.with_suffix(".zip")
    with ZipFile(target, "x", compression=ZIP_DEFLATED, compresslevel=1) as archive:
        for file in files:
            archive.write(file, arcname=f"{folder.name}/{file.relative_to(folder).as_posix()}")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        target = package_result(args.folder)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(target)


if __name__ == "__main__":
    main()
