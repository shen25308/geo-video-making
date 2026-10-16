#!/usr/bin/env python3
"""Recover finished group-16 ZIPs from Git blobs and publish two verified Releases.

This is a delivery-only bridge: it never fetches or uploads source footage.
Video packaging/publication remains owned by publish_release.py.
"""
import argparse
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

try:
    from scripts import publish_release
except ModuleNotFoundError:
    import publish_release

REPOSITORY = "shen25308/geo-video-making"
MANIFEST_PATH = Path("deliveries/group-16.json")
ARCHIVE_NAMES = {"video": "16.zip", "graphics": "16-小红书四账号.zip"}
GRAPHIC_ASSET_NAME = "16-xiaohongshu-four-accounts.zip"
GRAPHIC_ASSET_LABEL = "第16组 · 小红书四账号图文"
# This exact unpublished asset was renamed by GitHub during its first upload.
# Recovery may change its name/label only after downloading and verifying bytes.
LEGACY_GRAPHIC_DRAFT_ID = 415211936
LEGACY_GRAPHIC_ASSET_ID = 648083495
MAX_ARCHIVE_BYTES = 2 * 1024 ** 3 - 1
MAX_PART_BYTES = 16 * 1024 ** 2
GRAPHIC_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".md", ".txt", ".json", ".csv", ".html", ".pdf", ".srt"}
ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def require_keys(value, expected, label):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError(f"{label}: unexpected or missing fields")


def require_hash(value, length, label):
    if not isinstance(value, str) or not re.fullmatch(rf"[0-9a-f]{{{length}}}", value):
        raise ValueError(f"{label}: invalid lowercase hexadecimal digest")


def positive_size(value, maximum, label):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= maximum:
        raise ValueError(f"{label}: invalid byte count")


def validate_manifest(manifest):
    require_keys(manifest, {"schema_version", "batch", "repository", "raw_sources_included", "video", "graphics"}, "manifest")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("Only schema_version 1 is supported")
    if type(manifest["batch"]) is not int or manifest["batch"] != 16:
        raise ValueError("This workflow only publishes the user-supplied batch 16")
    if manifest["repository"] != REPOSITORY or manifest["raw_sources_included"] is not False:
        raise ValueError("Unexpected repository or source-media declaration")
    for kind, name in ARCHIVE_NAMES.items():
        package = manifest[kind]
        require_keys(package, {"name", "bytes", "sha256", "parts"}, kind)
        if package["name"] != name:
            raise ValueError(f"{kind}: archive must be named {name}")
        positive_size(package["bytes"], MAX_ARCHIVE_BYTES, kind)
        require_hash(package["sha256"], 64, kind)
        parts = package["parts"]
        if not isinstance(parts, list) or not 1 <= len(parts) <= 1024:
            raise ValueError(f"{kind}: expected 1–1024 ordered blob parts")
        for part in parts:
            require_keys(part, {"blob_sha", "bytes", "sha256"}, f"{kind} part")
            require_hash(part["blob_sha"], 40, "Git blob SHA")
            require_hash(part["sha256"], 64, "part SHA-256")
            positive_size(part["bytes"], MAX_PART_BYTES, "part")
        if sum(part["bytes"] for part in parts) != package["bytes"]:
            raise ValueError(f"{kind}: part sizes do not sum to the archive size")
    return manifest


def read_manifest(path):
    path = Path(path)
    if path.is_symlink() or path.resolve() != (ROOT / MANIFEST_PATH).resolve():
        raise ValueError(f"Only {MANIFEST_PATH} in this checkout is accepted")
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("Manifest is too large")
    return validate_manifest(json.loads(path.read_text(encoding="utf-8")))


def gh_json(*args):
    return json.loads(subprocess.check_output(["gh", *args], text=True))


def fetch_package(package, directory):
    destination = Path(directory) / package["name"]
    with destination.open("xb") as output:
        for part in package["parts"]:
            response = gh_json("api", f"repos/{REPOSITORY}/git/blobs/{part['blob_sha']}")
            if (response.get("sha") != part["blob_sha"] or response.get("encoding") != "base64"
                    or response.get("size") != part["bytes"]):
                raise ValueError("GitHub blob metadata differs from the manifest")
            encoded = response.get("content")
            if not isinstance(encoded, str):
                raise ValueError("GitHub blob does not contain base64 data")
            data = base64.b64decode("".join(encoded.split()), validate=True)
            git_sha = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            if (len(data) != part["bytes"] or hashlib.sha256(data).hexdigest() != part["sha256"]
                    or git_sha != part["blob_sha"]):
                raise ValueError("Git blob content failed its byte count or digest check")
            output.write(data)
    verify_package(destination, package)
    return destination


def verify_package(path, package):
    if Path(path).stat().st_size != package["bytes"] or digest(path) != package["sha256"]:
        raise ValueError(f"Archive failed its byte count or SHA-256 check: {package['name']}")


def validate_graphics(archive):
    """Only ordinary graphic/copy deliverables; no raw media or path traversal."""
    with zipfile.ZipFile(archive) as packed:
        entries = packed.infolist()
        if not entries or len(entries) > 5000 or sum(entry.file_size for entry in entries) > 512 * 1024 ** 2:
            raise ValueError("Graphic ZIP has an invalid entry count or expanded size")
        seen, accounts = set(), set()
        for entry in entries:
            name = entry.filename
            path = PurePosixPath(name)
            mode = entry.external_attr >> 16
            if (name in seen or not name or "\\" in name or path.is_absolute()
                    or any(part in {"", ".", ".."} or ":" in part for part in name.rstrip("/").split("/"))
                    or any(part.lower() in {"raw", "input", "inputs", ".git", ".venv"} for part in path.parts)
                    or entry.flag_bits & 1 or stat.S_ISLNK(mode)):
                raise ValueError(f"Unsafe graphic ZIP entry: {name}")
            seen.add(name)
            if entry.is_dir():
                continue
            if entry.file_size <= 0 or path.suffix.lower() not in GRAPHIC_EXTENSIONS:
                raise ValueError(f"Not a finished graphic/copy file: {name}")
            accounts.update(part for part in path.parts[:-1] if part in {"A", "B", "C", "D"})
        if accounts != {"A", "B", "C", "D"}:
            raise ValueError("Graphic ZIP must contain the four account directories A, B, C and D")
        if packed.testzip():
            raise ValueError("Graphic ZIP CRC verification failed")


def prepare_video(archive, directory, package):
    names = publish_release.validate_archive(archive, start_number=16)
    directory.mkdir()
    with zipfile.ZipFile(archive) as packed:
        for name in names:
            entry = packed.getinfo(name)
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Video ZIP cannot contain symbolic links")
            with packed.open(entry) as source, (directory / name).open("xb") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)
    # The standard publisher rebuilds this deterministic ZIP. Require that the
    # uploaded input already has that representation, so its hash is reusable.
    canonical_dir = directory.parent / "canonical"
    canonical_dir.mkdir()
    canonical = canonical_dir / "16.zip"
    publish_release.create_archive([directory / name for name in names], canonical, 16)
    verify_package(canonical, package)
    return canonical


def release_list():
    pages = gh_json("api", "--paginate", "--slurp", f"repos/{REPOSITORY}/releases?per_page=100")
    return [release for page in pages for release in page]


def read_release(tag):
    # A newly created draft may not have a Git tag yet. GitHub's get-by-tag
    # endpoint can return 404 for it, while the authenticated release listing
    # includes drafts and their requested tag_name.
    for release in release_list():
        if release.get("tag_name") == tag:
            return release
    raise ValueError(f"Release is not visible in this repository: {tag}")


def release_asset_name(package):
    return GRAPHIC_ASSET_NAME if package["name"] == ARCHIVE_NAMES["graphics"] else package["name"]


def asset_content_matches(asset, package):
    if (type(asset.get("id")) is not int or asset["id"] <= 0 or asset.get("size") != package["bytes"]
            or asset.get("state") != "uploaded"):
        return False
    if asset.get("digest") and asset["digest"] != f"sha256:{package['sha256']}":
        return False
    with tempfile.TemporaryDirectory(prefix="group16-verify-") as temporary:
        downloaded = Path(temporary) / "asset.zip"
        with downloaded.open("xb") as output:
            subprocess.run(["gh", "api", f"repos/{REPOSITORY}/releases/assets/{asset['id']}",
                            "--header", "Accept: application/octet-stream"], stdout=output, check=True)
        return downloaded.stat().st_size == package["bytes"] and digest(downloaded) == package["sha256"]


def remote_hash_matches(release, package):
    assets = release.get("assets", [])
    return (len(assets) == 1 and assets[0].get("name") == release_asset_name(package)
            and asset_content_matches(assets[0], package))


def recover_sanitized_graphic_name(release, package):
    """Repair only the known unfinished group-16 asset, never published work."""
    assets = release.get("assets", [])
    if (package["name"] != ARCHIVE_NAMES["graphics"] or len(assets) != 1
            or assets[0].get("name") != "16-.zip"):
        return release
    asset = assets[0]
    if (release.get("draft") is not True or release.get("id") != LEGACY_GRAPHIC_DRAFT_ID
            or asset.get("id") != LEGACY_GRAPHIC_ASSET_ID
            or release.get("tag_name") != f"group-16-graphics-{package['sha256']}"
            or asset.get("digest") != f"sha256:{package['sha256']}"
            or not asset_content_matches(asset, package)):
        raise ValueError("Sanitized asset is not the exact verified unfinished group-16 upload")
    # Re-read immediately before mutating metadata; another actor might have
    # published the draft during the download. Asset bytes are never replaced.
    current = read_release(release["tag_name"])
    current_assets = current.get("assets", [])
    identity = ("id", "name", "size", "state", "digest")
    if (current.get("draft") is not True or current.get("id") != release["id"] or len(current_assets) != 1
            or any(current_assets[0].get(key) != asset.get(key) for key in identity)):
        raise ValueError("Draft changed during asset verification; preserved without renaming")
    subprocess.run(["gh", "api", "--method", "PATCH",
                    f"repos/{REPOSITORY}/releases/assets/{asset['id']}",
                    "--raw-field", f"name={GRAPHIC_ASSET_NAME}",
                    "--raw-field", f"label={GRAPHIC_ASSET_LABEL}", "--silent"], check=True)
    return read_release(release["tag_name"])


def finish_draft(release, archive, package):
    if not release.get("draft"):
        raise ValueError("Refusing to change an already-published Release")
    tag = release["tag_name"]
    print(json.dumps({"draft_release_id": release.get("id"), "tag": tag,
                      "assets": [{key: asset.get(key) for key in ("id", "name", "size", "state", "digest")}
                                 for asset in release.get("assets", [])]}, ensure_ascii=False), flush=True)
    if not release.get("assets"):
        upload = archive
        if package["name"] == ARCHIVE_NAMES["graphics"]:
            upload = archive.parent / GRAPHIC_ASSET_NAME
            with archive.open("rb") as source, upload.open("xb") as destination:
                shutil.copyfileobj(source, destination, length=1024 * 1024)
        operand = str(upload)
        if package["name"] == ARCHIVE_NAMES["graphics"]:
            operand += "#" + GRAPHIC_ASSET_LABEL
        subprocess.run(["gh", "release", "upload", tag, operand, "--repo", REPOSITORY], check=True)
        release = read_release(tag)
    release = recover_sanitized_graphic_name(release, package)
    if not remote_hash_matches(release, package):
        raise ValueError(f"Existing draft attachment differs; preserved without overwriting: {tag}")
    subprocess.run(["gh", "release", "edit", tag, "--repo", REPOSITORY, "--draft=false"], check=True)
    published = read_release(tag)
    if published.get("draft") or not remote_hash_matches(published, package):
        raise ValueError(f"Published attachment could not be verified: {tag}")
    return published["html_url"]


def publish_video(directory, archive, package, releases, run_id, attempt, target):
    tag = f"geo-video-{run_id}-{attempt}"
    for release in releases:
        if not release.get("tag_name", "").startswith("geo-video-"):
            continue
        if remote_hash_matches(release, package):
            if release.get("draft"):
                # An interrupted standard publisher has already decoded these
                # files, but validate again before resuming publication.
                publish_release.validate_deliverables(directory, 16)
                return finish_draft(release, archive, package)
            return release["html_url"]
        if release.get("tag_name") == tag:
            if release.get("draft") and not release.get("assets"):
                publish_release.validate_deliverables(directory, 16)
                return finish_draft(release, archive, package)
            raise ValueError(f"Run tag already contains different work; not modified: {tag}")
    subprocess.run([sys.executable, str(ROOT / "scripts/publish_release.py"), str(directory),
                    "--repo", REPOSITORY, "--start-number", "16", "--run-id", str(run_id),
                    "--run-attempt", str(attempt), "--target", target], check=True)
    published = read_release(tag)
    if published.get("draft") or not remote_hash_matches(published, package):
        raise ValueError("Video publication completed without a verified downloadable attachment")
    return published["html_url"]


def publish_graphics(archive, package, releases, target, video_url):
    tag = f"group-16-graphics-{package['sha256']}"
    for release in releases:
        if release.get("tag_name") != tag:
            continue
        if release.get("draft"):
            return finish_draft(release, archive, package)
        if not remote_hash_matches(release, package):
            raise ValueError("Existing graphic Release differs; preserved without overwriting")
        return release["html_url"]
    notes = ("第16组小红书四账号图文：A GEO科普、B 品牌运营、C AI实测、D 营销观察。\n\n"
             "唯一附件为四账号图文 ZIP。原始视频素材不在其中；未向小红书自动发布。\n\n"
             f"对应四版视频：{video_url}\n\n附件 SHA-256：{package['sha256']}\n")
    notes_file = archive.parent / "graphics-release-notes.md"
    notes_file.write_text(notes, encoding="utf-8")
    subprocess.run(["gh", "release", "create", tag, "--repo", REPOSITORY, "--target", target,
                    "--draft", "--title", "第16组 · 小红书四账号图文", "--notes-file", str(notes_file)], check=True)
    return finish_draft(read_release(tag), archive, package)


def run_delivery(manifest_path, run_id, attempt, target, receipt_path):
    if not re.fullmatch(r"[0-9a-f]{40}", target) or run_id <= 0 or attempt <= 0:
        raise ValueError("Require the checkout commit SHA and positive Actions run ID/attempt")
    for name, actual in (("GITHUB_RUN_ID", run_id), ("GITHUB_RUN_ATTEMPT", attempt)):
        if name in os.environ and os.environ[name] != str(actual):
            raise ValueError(f"{name} must match the actual GitHub Actions execution")
    if os.environ.get("GITHUB_REPOSITORY", REPOSITORY) != REPOSITORY:
        raise ValueError("Publication is restricted to the source repository")
    manifest = read_manifest(manifest_path)
    with tempfile.TemporaryDirectory(prefix="group16-delivery-") as temporary:
        work = Path(temporary)
        video = fetch_package(manifest["video"], work)
        graphics = fetch_package(manifest["graphics"], work)
        validate_graphics(graphics)
        video_directory = work / "videos"
        canonical_video = prepare_video(video, video_directory, manifest["video"])
        releases = release_list()
        video_url = publish_video(video_directory, canonical_video, manifest["video"], releases,
                                  run_id, attempt, target)
        graphics_url = publish_graphics(graphics, manifest["graphics"], releases, target, video_url)
        receipt = {"batch": 16, "video_release": video_url, "graphics_release": graphics_url,
                   "graphics_asset_name": GRAPHIC_ASSET_NAME,
                   "video_sha256": manifest["video"]["sha256"],
                   "graphics_sha256": manifest["graphics"]["sha256"],
                   "downloaded_assets_verified": True, "raw_sources_included": False}
    receipt_path = Path(receipt_path)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            summary.write(f"第16组已交付并下载校验：\n\n- [四版视频 16.zip]({video_url})\n"
                          f"- [四账号图文 ZIP]({graphics_url})\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--run-attempt", required=True, type=int)
    parser.add_argument("--target", required=True)
    parser.add_argument("--receipt", type=Path, default=Path("outputs/group16-release-receipt.json"))
    args = parser.parse_args()
    try:
        run_delivery(args.manifest, args.run_id, args.run_attempt, args.target, args.receipt)
    except (ValueError, OSError, binascii.Error, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"第16组未完成远端交付校验：{exc}\n已存在的 Release 和资产不会被覆盖。\n")


if __name__ == "__main__":
    main()
