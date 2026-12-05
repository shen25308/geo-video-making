"""Local RVM adapter. Source videos and original-timeline subtitles stay separate."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

BASE = Path(__file__).resolve().parent
MODEL_SHA = "88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828"
PRESETS = ("现代办公室", "暖色书房", "绿植空间")
# basic: the user-accepted RVM maskedmerge baseline, byte-identical to before.
# enhanced: same RVM alpha, composited by person_composite (edges, colour, depth).
PERSON_MODES = ("basic", "enhanced")


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else BASE / path).resolve()


def saved_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(BASE))
    except ValueError:
        return str(path.resolve())


def options(config: dict) -> dict:
    value = config.get("background", {})
    if not isinstance(value, dict) or not isinstance(value.get("enabled", False), bool):
        raise ValueError("background.enabled 必须是 true 或 false。")
    if not value.get("enabled", False):
        return {"enabled": False}
    seconds = value.get("preview_seconds", 8)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 5 <= seconds <= 10:
        raise ValueError("background.preview_seconds 必须是 5 到 10 秒。")
    if not isinstance(value.get("image"), str) or not value["image"].strip():
        raise ValueError("请先选择背景图片。")
    path = resolve_path(value["image"])
    if not path.is_file():
        raise ValueError(f"找不到背景图片：{path}")
    from PIL import Image
    with Image.open(path) as picture:
        if getattr(picture, "n_frames", 1) != 1:
            raise ValueError("背景目前支持静态图片，请选择 PNG、JPEG 或单帧 WebP。")
        picture.verify()
    person = value.get("person", "basic")
    if person not in PERSON_MODES:
        raise ValueError("background.person 必须是 basic（认可基准）或 enhanced（增强合成）。")
    result = {**value, "enabled": True, "image": str(path), "preview_seconds": float(seconds), "person": person}
    if person == "enhanced":
        import person_composite
        result["person_params"] = person_composite.params(value.get("person_params"))
    else:
        result.pop("person_params", None)
    return result


def for_batch(config: dict, index: int) -> dict:
    result = deepcopy(config)
    value = result.get("background", {})
    if value.get("enabled") and value.get("batch_mode") == "cycle":
        images = value.get("batch_images") or [f"背景素材/{name}.png" for name in PRESETS]
        if not isinstance(images, list) or not images or not all(isinstance(p, str) and p for p in images):
            raise ValueError("background.batch_images 必须是背景图片路径列表。")
        value["image"] = images[index % len(images)]
    return result


def snapshot(config: dict, job: Path) -> dict:
    """Copy the chosen image into the job; subsequent edits cannot change a preview."""
    result = deepcopy(config)
    value = options(result)
    if not value["enabled"]:
        result["background"] = value
        return result
    source = Path(value["image"])
    folder = job / "背景素材"
    folder.mkdir(exist_ok=True)
    destination = folder / f"{source.stem[:32]}-{digest(source)[:12]}{source.suffix.lower()}"
    # A previous snapshot need not acquire another suffix on each rerender.
    if source.parent == folder.resolve():
        destination = source
    elif destination.exists():
        if digest(destination) != digest(source):
            raise ValueError("项目中的背景副本已被修改，请更换背景后重新预览。")
    else:
        shutil.copy2(source, destination)
    value["image"] = saved_path(destination)
    result["background"] = value
    return result


def review_key(video: Path, config: dict) -> str:
    value = options(config)
    if not value["enabled"]:
        return ""
    identity = {"source": digest(video), "background": digest(Path(value["image"])),
                "model": MODEL_SHA, "fps": 30, "ratio": 0.375, "threads": 4,
                "inference_long_edge": 1280, "schema": 1}
    if value["person"] != "basic":
        # Existing approvals of the baseline keep their keys; an enhanced look
        # with any different parameter needs its own preview.
        identity["person"] = {"mode": value["person"], "params": value["person_params"]}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def runtime() -> tuple[Path, Path, Path]:
    local_python = BASE / ".rvm-venv/bin/python"
    python = Path(os.environ.get("RVM_PYTHON") or (str(local_python) if local_python.is_file() else sys.executable))
    script = BASE / "工具/rvm-background-replace/scripts/replace_background.py"
    model = Path(os.environ.get("RVM_MODEL", str(BASE / ".models/rvm/rvm_mobilenetv3_fp32.onnx"))).expanduser()
    if not all(p.is_file() for p in (python, script, model)):
        raise RuntimeError("换背景组件不完整，请先运行 python scripts/download_models.py --rvm。")
    if digest(model) != MODEL_SHA:
        raise RuntimeError("RVM 模型校验不通过，请恢复原工作流内的官方模型。")
    return python, script, model


def source_config(video: Path, seconds: float | None) -> dict:
    info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)]))
    v = next(s for s in info["streams"] if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic"))
    duration = min(float(v.get("duration") or info["format"]["duration"]), seconds or float("inf"))
    w, h = v["width"], v["height"]
    factor = min(1, 1280 / max(w, h))
    return dict(source_sha256=digest(video), model_sha256=MODEL_SHA, duration=duration,
                fps=30, width=w, height=h, inference_width=max(2, round(w * factor / 2) * 2),
                inference_height=max(2, round(h * factor / 2) * 2), downsample_ratio=0.375,
                threads=4, schema=1)


def cache_location(expected: dict, preview: bool) -> tuple[Path, bool]:
    # Even if the entire source is eight seconds long, preview and full runs
    # use distinct namespaces. An eight-second cache cannot truncate a full run.
    identity = json.dumps({"mode": "preview" if preview else "full", "config": expected}, sort_keys=True)
    root = BASE / ".cache/rvm" / hashlib.sha256(identity.encode()).hexdigest()[:24]
    root.mkdir(parents=True, exist_ok=True)
    for manifest in sorted(root.glob("*/matte.json")):
        try:
            cached = json.loads(manifest.read_text())
            alpha = manifest.parent / "alpha.mkv"
            if cached["config"] == expected and alpha.is_file() and digest(alpha) == cached["alpha_sha256"]:
                return manifest.parent, True
        except (OSError, ValueError, KeyError):
            pass
    # The upstream tool requires a not-yet-created directory. Incomplete caches
    # remain available for diagnosis and are never mistaken for finished ones.
    return root / uuid.uuid4().hex, False


def _run_tool(args: list[str], log: Path) -> None:
    tail = []
    with log.open("x", encoding="utf-8") as stream:
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for line in process.stdout:
                stream.write(line)
                tail = (tail + [line])[-40:]
                if line.rstrip().endswith(" frames"):
                    print("  人物处理进度：" + line.strip().replace(" frames", " 帧"), flush=True)
            if process.wait():
                detail = "".join(tail)[-3000:]
                raise RuntimeError("换背景未完成。输入需为已转正的 SDR 视频、方形像素、AAC 音轨。\n" + detail + f"\n记录：{log}")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()


def _verify_output(output: Path, frames: int, duration: float, audio_streams: int) -> None:
    result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(output),
                             "-map", "0:v:0", "-an", "-f", "null", "-"], capture_output=True, text=True)
    if result.returncode or result.stderr.strip():
        raise RuntimeError(f"增强合成解码检查失败：{result.stderr[-2000:]}")
    info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                                               "-of", "json", str(output)]))
    video = next(s for s in info["streams"] if s.get("codec_type") == "video")
    if int(video.get("nb_frames", -1)) != frames:
        raise RuntimeError("增强合成帧数与蒙版不一致。")
    if abs(float(info["format"]["duration"]) - duration) > 0.12:
        raise RuntimeError("增强合成时长与原片不一致。")
    if sum(s.get("codec_type") == "audio" for s in info["streams"]) != audio_streams:
        raise RuntimeError("增强合成音轨数量与原片不一致。")


def replace(video: Path, output: Path, config: dict, *, seconds: float | None = None) -> dict:
    value = options(config)
    python, script, model = runtime()
    expected = source_config(video, seconds)
    cache, reuse = cache_location(expected, seconds is not None)
    enhanced = value["person"] == "enhanced"
    args = [str(python), "-u", str(script), str(video), "--work-dir", str(cache), "--model", str(model)]
    args += ["--matte-only"] if enhanced else ["--background", value["image"], "--output", str(output)]
    if seconds is not None:
        args.extend(["--seconds", str(seconds)])
    if reuse:
        args.append("--reuse-matte")
    print("换背景：" + ("复用已校验的人物蒙版…" if reuse else "识别人物并保留动作…"), flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    log = output.with_suffix(".log")
    tick = time.perf_counter()
    _run_tool(args, log)
    if not enhanced:
        report = json.loads(output.with_suffix(".timing.json").read_text(encoding="utf-8"))
        if report["config"] != expected or not report.get("decode_passed"):
            raise RuntimeError("换背景结果与当前视频设置不一致，已停止后续导出。")
        report["person"] = "basic"
    else:
        import person_composite
        manifest = json.loads((cache / "matte.json").read_text(encoding="utf-8"))
        alpha = cache / "alpha.mkv"
        if manifest["config"] != expected or digest(alpha) != manifest["alpha_sha256"]:
            raise RuntimeError("人物蒙版与当前视频设置不一致，已停止后续导出。")
        mask_seconds = time.perf_counter() - tick
        print("增强人物合成：边缘去色溢、光色匹配、背景景深…", flush=True)
        composite_tick = time.perf_counter()
        if output.exists():
            raise FileExistsError(f"输出已存在：{output}")
        result = person_composite.render(video, alpha, Path(value["image"]), output,
                                         width=expected["width"], height=expected["height"],
                                         duration=expected["duration"], frames=manifest["frames"],
                                         p=value["person_params"])
        composite_seconds = time.perf_counter() - composite_tick
        info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)]))
        audio = sum(s.get("codec_type") == "audio" for s in info["streams"])
        _verify_output(output, manifest["frames"], expected["duration"], audio)
        report = dict(backend="RVM MobileNetV3 FP32 ONNX CPU + enhanced person compositing",
                      config=expected, frames=manifest["frames"], reused_matte=reuse,
                      mask_seconds=0 if reuse else mask_seconds, composite_seconds=composite_seconds,
                      person="enhanced", person_params=value["person_params"],
                      color_gains=result["gains"], color_stats=result["color_stats"],
                      audio="original AAC copied", decode_passed=True,
                      visual_qc="not performed by script", background_type="static image")
        save_report = output.with_suffix(".timing.json")
        save_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["matte_cache"] = saved_path(cache)
    report["background_sha256"] = digest(Path(value["image"]))
    return report
