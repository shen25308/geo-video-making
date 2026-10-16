#!/usr/bin/env python3
"""Assemble a reviewed edit and render the reusable four-version preset."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "studio"))
from assembly import assemble
from job_state import JobState, JobInterrupted
from process_control import run_logged


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="已校对字幕和剪辑区间的 JSON 清单；源文件无需进入 Git")
    parser.add_argument("--profile", type=Path, default=ROOT / "profiles/four-versions.json")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--mode", choices=["preview", "full"], default="preview")
    parser.add_argument("--approve-preview", action="store_true")
    a = parser.parse_args(argv)
    if a.mode == "full" and not a.approve_preview:
        parser.error("先检查预览，再使用 --approve-preview")
    manifest = a.manifest.resolve()
    profile = json.loads(a.profile.read_text(encoding="utf-8"))
    if len(profile.get("variants", [])) != 4:
        parser.error("四版配置须包含四个版本")
    ids = [v["id"] for v in profile["variants"]]
    if len(set(ids)) != 4 or any(not s or Path(s).name != s or s in {".", ".."} for s in ids):
        parser.error("版本 ID 必须为不重复的目录名")
    job = a.output_dir.resolve()
    job.mkdir(parents=True, exist_ok=False)
    report = dict(mode=a.mode, profile=profile["name"], outputs=[], visual_review="pending")
    with JobState(job, report) as state:
        state.stage("assemble", "按校对清单剪辑拼接")
        video, srt, duration = assemble(manifest, job / "assembly")
        state.update(source_duration=duration)
        data = json.loads(manifest.read_text(encoding="utf-8"))
        citation_file = (manifest.parent / data["citations"]).resolve() if data.get("citations") else None
        for variant in profile["variants"]:
            name = variant["id"]
            state.stage(name, f"制作{variant['label']}版本")
            style = job / f"{name}-style.json"
            style.write_text(json.dumps(variant["subtitle"], ensure_ascii=False), encoding="utf-8")
            args = [sys.executable, "-u", str(ROOT / "make_video.py"), str(video), "--srt", str(srt),
                    "--output-dir", str(job / name), "--mode", a.mode, "--speed", str(variant["speed"]),
                    "--background", variant["background"], "--style", variant["style"], "--style-json", str(style),
                    "--mirror" if profile.get("mirror") else "--no-mirror"]
            if a.approve_preview:
                args.append("--approve-preview")
            if citation_file:
                args += ["--citations", str(citation_file)]
            run_logged(args, variant["label"], job / f"{name}.log", timeout=max(900, duration * 180), idle_timeout=300,
                       on_line=lambda line: print(line, flush=True))
            child = json.loads((job / name / "report.json").read_text(encoding="utf-8"))
            if child.get("status") != "completed" or not child.get("decode_passed"):
                raise RuntimeError(f"{name} 未完整完成")
            run_logged([sys.executable, str(ROOT / "scripts/package_result.py"), str(job / name)],
                       "打包单版", job / f"{name}-package.log", timeout=120, idle_timeout=60)
            report["outputs"].append(dict(id=name, duration=child["output_duration"], speed=variant["speed"], decode_passed=True))
            state.update(outputs=report["outputs"])
        state.stage("package", "打包四版成片与字幕")
        with ZipFile(job / "four-videos.zip", "x", compression=ZIP_DEFLATED, compresslevel=1) as archive:
            for variant in profile["variants"]:
                name = variant["id"]
                for filename in ("video.mp4", "video.srt", "transcript.txt", "report.json"):
                    archive.write(job / name / filename, f"{name}/{filename}")
            if citation_file:
                archive.write(citation_file, "citations.json")
        state.update(package="four-videos.zip", decode_passed=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except JobInterrupted as exc:
        raise SystemExit(128 + exc.signum)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
