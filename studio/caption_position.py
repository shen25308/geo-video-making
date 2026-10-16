"""Place subtitle artwork below a sampled talking head on CPU.

The bundled OpenCV face cascade supplies a conservative lower-face boundary,
not mouth landmarks. The report preserves that distinction. A single stable
caption position avoids subtitle jitter; all rendered cue artwork is measured
so a two-line caption cannot rise over the face. No detector/model download is
performed at runtime.
"""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median

import render_cards


def _sample_times(cues: list[dict], duration: float, limit: int = 32) -> list[float]:
    """Sample speech across the entire joined timeline, including both ends."""
    midpoints = []
    for cue in cues:
        start, end = float(cue["start"]), float(cue["end"])
        if math.isfinite(start) and math.isfinite(end) and 0 <= start < end and start < duration:
            midpoints.append(min((start + end) / 2, max(0, duration - 0.05)))
    if not midpoints:
        raise ValueError("没有有效的字幕时段，无法测量说话时的人脸位置。")
    # Cue quantiles cover short final clips that uniform wall-clock sampling
    # could otherwise miss. Uniform speech-time samples also cover long cues.
    midpoints = sorted(set(midpoints))
    if len(midpoints) > limit // 2:
        midpoints = [midpoints[round(index * (len(midpoints) - 1) / (limit // 2 - 1))]
                     for index in range(limit // 2)]
    first = max(0.0, float(cues[0]["start"]))
    last = min(duration - 0.05, max(float(cue["end"]) for cue in cues))
    if last > first:
        midpoints.extend(first + (last - first) * index / (limit // 2 - 1)
                         for index in range(limit // 2))
    return sorted(set(round(position, 4) for position in midpoints))


def _sample_faces(video: Path, width: int, height: int, cues: list[dict]) -> tuple[list[dict], int]:
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("自动测量字幕位置需要 opencv-python-headless；请运行项目安装脚本。") from exc
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if cascade.empty():
        raise RuntimeError("OpenCV 附带的人脸检测模型不可读取，请重新安装 opencv-python-headless。")
    capture = cv2.VideoCapture(str(video))
    try:
        if not capture.isOpened():
            raise ValueError(f"无法打开视频以测量字幕位置：{video}")
        fps = capture.get(cv2.CAP_PROP_FPS)
        frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if not math.isfinite(fps) or fps <= 0 or not math.isfinite(frames) or frames <= 0:
            raise ValueError("无法读取用于字幕位置测量的视频时长。")
        times = _sample_times(cues, frames / fps)
        samples = []
        for timestamp in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
            ok, frame = capture.read()
            if not ok:
                continue
            frame_height, frame_width = frame.shape[:2]
            if abs((frame_width / frame_height) / (width / height) - 1) > 0.02:
                raise ValueError("自动字幕定位读到的画面方向与成片尺寸不同，请先转正视频。")
            ratio = min(1.0, 800 / max(frame_height, frame_width))
            small = cv2.resize(frame, (round(frame_width * ratio), round(frame_height * ratio)))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            minimum = max(36, round(min(gray.shape) * 0.16))
            faces = cascade.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=6,
                                             minSize=(minimum, minimum))
            faces = sorted(faces, key=lambda face: int(face[2]) * int(face[3]), reverse=True)
            if not faces:
                continue
            x, y, face_width, face_height = [float(value) for value in faces[0]]
            # Do not choose one speaker arbitrarily in a multi-person frame.
            if len(faces) > 1 and faces[1][2] * faces[1][3] >= face_width * face_height * 0.65:
                continue
            scale_x, scale_y = width / gray.shape[1], height / gray.shape[0]
            samples.append({"time": timestamp, "x": x * scale_x, "y": y * scale_y,
                            "width": face_width * scale_x, "height": face_height * scale_y})
        return samples, len(times)
    finally:
        capture.release()


def _artwork_extents(width: int, height: int, cues: list[dict], style: dict) -> tuple[float, float]:
    """Measure actual alpha bounds, including outline, shadow, and bubble tail."""
    settings = {**render_cards.DEFAULTS, **style, "center_y": 0.5}
    font_path, font_index = render_cards._font(settings)
    above = below = 0.0
    texts = {str(cue["text"]).strip() for cue in cues if str(cue.get("text", "")).strip()}
    if not texts:
        raise ValueError("没有非空字幕，无法测量字幕卡片的大小。")
    for text in sorted(texts):
        canvas = render_cards._card(text, width, height, settings, font_path, font_index)
        bounds = canvas.getchannel("A").getbbox()
        if bounds is None:
            raise ValueError("字幕样式完全透明，无法制作可见字幕。")
        if bounds[1] <= 0 or bounds[3] >= height:
            raise ValueError("字幕卡片占满画面高度，请缩小字幕后再定位。")
        above = max(above, height / 2 - bounds[1])
        below = max(below, bounds[3] - height / 2)
    return above, below


def infer_caption_position(
    video: Path, width: int, height: int, cues: list[dict], style: dict,
) -> tuple[dict, dict]:
    """Return ``({"center_y": normalized_y}, measurement_report)``.

    Supply ``style["caption_y_override"]`` only for an explicitly selected
    fallback position. Automatic positioning fails visibly when the face is
    unreliable or insufficient room exists; it never silently guesses 0.63.
    Call this on the stitched original before matting or changing speed.
    """
    video = Path(video)
    if not video.is_file():
        raise FileNotFoundError(f"找不到用于字幕定位的视频：{video}")
    if width <= 0 or height <= 0:
        raise ValueError("字幕定位需要有效的画面宽高。")
    above, below = _artwork_extents(width, height, cues, style)
    bottom_margin = max(8, round(height * 0.012))
    override = style.get("caption_y_override")
    if override is not None:
        if isinstance(override, bool) or not isinstance(override, (int, float)) or not math.isfinite(override) or not 0 < override < 1:
            raise ValueError("caption_y_override 必须是大于 0、小于 1 的有限数字。")
        center = float(override) * height
        if center - above < 0 or center + below > height - bottom_margin:
            raise ValueError("指定的字幕位置会裁切卡片，请调整 --caption-y。")
        return {"center_y": float(override)}, {
            "method": "explicit_center_override", "center_y": float(override),
            "artwork_above_center_px": above, "artwork_below_center_px": below,
            "warning": "使用显式位置；未声称该位置经过人脸或嘴部检测。",
        }

    samples, attempted = _sample_faces(video, width, height, cues)
    required = max(3, math.ceil(attempted * 0.6))
    if len(samples) < required:
        raise ValueError(f"自动字幕定位只在 {len(samples)}/{attempted} 个画面检测到清晰单人脸；"
                         "请检查画面，必要时用 --caption-y 显式指定位置。")
    sizes = [sample["height"] for sample in samples]
    typical_size = median(sizes)
    # A different-sized false positive must not push every caption off screen.
    # Large real changes in framing need an explicit layout decision as well.
    if min(sizes) < typical_size * 0.55 or max(sizes) > typical_size * 1.8:
        raise ValueError("检测到的人脸尺寸变化过大，无法可靠地统一字幕位置；请检查画面或指定 --caption-y。")
    lower_edges = [sample["y"] + sample["height"] for sample in samples]
    if max(lower_edges) - min(lower_edges) > height * 0.22:
        raise ValueError("人物上下移动过大，固定字幕无法持续贴近嘴巴；请检查画面或指定 --caption-y。")
    # In a frontal Haar face box the lower edge is below the lips. Its largest
    # observed value, plus a small gap, protects all sampled speaking positions.
    face_lower_edge = max(lower_edges)
    gap = max(6, round(width * 0.012))
    target_top = math.ceil(face_lower_edge + gap)
    center = math.ceil(target_top + above + 1)
    if center + below > height - bottom_margin:
        raise ValueError("嘴巴下方没有足够空间容纳全部字幕卡片，请缩小字幕或指定 --caption-y。")
    normalized = center / height
    return {"center_y": normalized}, {
        "method": "sampled_face_lower_edge", "center_y": normalized,
        "sample_count": attempted, "detected_face_count": len(samples),
        "face_lower_edge_px": round(face_lower_edge, 2),
        "face_lower_edge_range_px": [round(min(lower_edges), 2), round(max(lower_edges), 2)],
        "caption_top_min_px": target_top, "gap_px": gap,
        "artwork_above_center_px": above, "artwork_below_center_px": below,
        "samples": [{key: round(value, 3) for key, value in sample.items()} for sample in samples],
        "note": "使用抽样人脸下沿估计嘴巴下方位置；这是固定位置，不是逐帧嘴唇关键点跟踪。",
    }
