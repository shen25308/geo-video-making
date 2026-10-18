#!/usr/bin/env python3
"""Validate four distinct carousel sets, then publish one graphics ZIP asset."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from fetch_group20_delivery import REPOSITORY, digest, safe_path, validate_manifest
from publish_release import command_json, validate_remote_assets


def validate_graphics(folder):
    from PIL import Image

    reports = []
    for path in folder.glob("*/report.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("kind") == "graphic_posts":
            reports.append((path, report))
    if len(reports) != 1:
        raise ValueError("Expected exactly one graphic_posts report in the ZIP root directory")
    report_path, report = reports[0]
    root = report_path.parent
    if (report.get("status") != "completed"
            or report.get("counts") != {"themes": 1, "variants": 4, "images": 16}):
        raise ValueError("Expected one completed theme, four account sets, and sixteen images")
    declared = report.get("deliverables", [])
    if not isinstance(declared, list) or len(set(declared)) != len(declared):
        raise ValueError("Graphic report deliverables must be a unique list")
    expected = {str(safe_path(name)) for name in declared} | {"report.json"}
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    if expected != actual:
        raise ValueError("Graphics ZIP files differ from the report's explicit deliverables")
    other_files = [path for path in folder.rglob("*") if path.is_file() and not path.is_relative_to(root)]
    if other_files:
        raise ValueError("Unlisted file outside the graphic report root")
    expected_accounts = {"A", "B", "C", "D"}
    theme = root / "video-20"
    if {path.name for path in theme.iterdir()} != expected_accounts:
        raise ValueError("Expected exactly account directories A/B/C/D under video-20")
    image_hashes, titles, bodies = set(), set(), set()
    for account in "ABCD":
        account_dir = root / "video-20" / account
        if {path.name for path in account_dir.glob("*.png")} != {f"{index:02d}.png" for index in range(1, 5)}:
            raise ValueError("Expected exactly four published PNGs per account")
        for index in range(1, 5):
            path = account_dir / f"{index:02d}.png"
            with Image.open(path) as image:
                if image.format != "PNG" or image.size != (1080, 1440):
                    raise ValueError(f"Carousel dimensions or encoding mismatch: {path.name}")
                image.load()
            image_hashes.add(digest(path))
        for name in ("标题.txt", "正文.txt", "置顶评论.txt", "来源.md"):
            text = (account_dir / name).read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError(f"Empty publishing copy: {account}/{name}")
            if name == "标题.txt":
                titles.add(text)
            elif name == "正文.txt":
                bodies.add(text)
    if len(image_hashes) != 16 or len(titles) != 4 or len(bodies) != 4:
        raise ValueError("Images, account titles, and account bodies must each be distinct")
    return {"accounts": 4, "carousel_images": 16, "files": len(actual)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verified-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(manifest)
    archive = args.verified_dir / manifest["archive_name"]
    if (manifest.get("kind") != "graphics" or archive.stat().st_size != manifest["bytes"]
            or digest(archive) != manifest["sha256"]):
        raise ValueError("Graphics archive differs from the verified manifest")
    checks = validate_graphics(args.verified_dir / "files")
    print(json.dumps(checks), flush=True)
    if args.verify_only:
        return
    run_id, attempt, target = (os.environ.get(name, "") for name in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA"))
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY or not run_id.isdigit()
            or not attempt.isdigit() or int(run_id) <= 0 or int(attempt) <= 0
            or not re.fullmatch(r"[0-9a-f]{40}", target)):
        raise ValueError("Expected authorized GitHub Actions publication context")
    tag = f"group-20-graphics-{run_id}-{attempt}"
    refs = command_json(["gh", "api", f"repos/{REPOSITORY}/git/matching-refs/tags/{tag}"])
    if any(ref.get("ref") == f"refs/tags/{tag}" for ref in refs):
        raise ValueError("The release tag already exists; previous deliveries are preserved")
    subprocess.run(["gh", "release", "create", tag, "--repo", REPOSITORY, "--target", target,
                    "--draft", "--title", "第20组 · 四个小红书账号图文",
                    "--notes", "GEO 科普、品牌运营、AI 实测、营销观察四套独立文案与图片。"
                    "每套四张 1080×1440 PNG，标题、正文、置顶评论和来源单独交付。"
                    "此包不含视频成片，也未向小红书发布。"], check=True)
    subprocess.run(["gh", "release", "upload", tag, str(archive), "--repo", REPOSITORY], check=True)
    remote = command_json(["gh", "release", "view", tag, "--repo", REPOSITORY, "--json", "isDraft,assets,url"])
    if remote.get("isDraft") is not True:
        raise ValueError("Release unexpectedly left draft state; publication stopped")
    validate_remote_assets(remote, manifest["bytes"], manifest["archive_name"])
    subprocess.run(["gh", "release", "edit", tag, "--repo", REPOSITORY, "--draft=false", "--latest=false"], check=True)
    print(f"https://github.com/{REPOSITORY}/releases/tag/{tag}")


if __name__ == "__main__":
    main()

