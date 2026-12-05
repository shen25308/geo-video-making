"""Enhanced presenter compositing over a static background, using a cached RVM alpha.

The accepted baseline (``basic``) merges the original frame with the raw RVM
alpha. Semi-transparent pixels then still carry the colour of the original
wall, which shows as a faint grey halo beside hair, shoulders and arms. The
``enhanced`` route keeps the same alpha, model and timeline, and changes only
how the person is laid over the new background:

1. alpha cleanup: removes the faint low-alpha haze and steadies small
   frame-to-frame flicker. No erosion, so limbs and fingers keep their extent.
2. foreground colour estimation (Forte & Pitie 2021, "Approximate Fast
   Foreground Colour Estimation", blur fusion): edge pixels take the person's
   colour instead of the old background's.
3. colour harmonisation: a fixed, mild white-balance shift of the person
   toward the new background, measured on near-grey pixels of both and
   computed once per video so it cannot flicker.
4. background depth: slight lens blur and a soft contact shadow behind the
   person, as a phone camera at arm's length would record.
5. light wrap: a narrow band of nearby background light on the person's edge.

Pixels with alpha 1 keep the source colour apart from the harmonisation gain.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import subprocess

DEFAULTS = {
    "alpha_floor": 0.03,        # alpha below this becomes 0 (removes haze)
    "alpha_ceiling": 0.97,      # alpha above this becomes 1
    "temporal": 0.5,            # 0–0.9: smoothing weight for small alpha changes
    "temporal_threshold": 0.15,  # larger per-pixel change (motion) is not smoothed
    "decontaminate": True,      # estimate foreground colour at edges
    "harmonize": 0.5,           # 0–1: white-balance shift toward the background
    "harmonize_luma": 0.0,      # 0–1: brightness shift toward the background
    "background_blur": 3.0,     # Gaussian sigma in px at 720 px width; 0 = sharp
    "shadow": 0.16,             # 0–0.6: contact-shadow darkness behind the person
    "shadow_radius": 26.0,      # px at 720 px width
    "shadow_offset_y": 10.0,    # px at 720 px width, positive = downward
    "light_wrap": 0.45,         # 0–1
    "light_wrap_radius": 7.0,   # px at 720 px width
    "sharpen": 0.0,             # 0–1: unsharp mask on the person only
}
LIMITS = {
    "alpha_floor": (0.0, 0.2), "alpha_ceiling": (0.8, 1.0), "temporal": (0.0, 0.9),
    "temporal_threshold": (0.01, 1.0), "harmonize": (0.0, 1.0), "harmonize_luma": (0.0, 1.0),
    "background_blur": (0.0, 20.0), "shadow": (0.0, 0.6), "shadow_radius": (1.0, 120.0),
    "shadow_offset_y": (-60.0, 60.0), "light_wrap": (0.0, 1.0),
    "light_wrap_radius": (1.0, 40.0), "sharpen": (0.0, 1.0),
}
GAIN_RANGE = (0.9, 1.1)
LUMA = (0.299, 0.587, 0.114)


def params(override: dict | None = None) -> dict:
    """Validated parameter set; unknown keys are rejected to catch typos."""
    value = dict(DEFAULTS)
    if override is None:
        return value
    if not isinstance(override, dict):
        raise ValueError("人物合成参数必须是 JSON 对象。")
    unknown = sorted(set(override) - set(DEFAULTS))
    if unknown:
        raise ValueError(f"未知的人物合成参数：{'、'.join(unknown)}")
    for key, item in override.items():
        if key == "decontaminate":
            if not isinstance(item, bool):
                raise ValueError("decontaminate 必须是 true 或 false。")
        else:
            lo, hi = LIMITS[key]
            if isinstance(item, bool) or not isinstance(item, (int, float)) \
                    or not math.isfinite(item) or not lo <= item <= hi:
                raise ValueError(f"{key} 必须是 {lo} 到 {hi} 之间的数值。")
            item = float(item)
        value[key] = item
    if value["alpha_floor"] >= value["alpha_ceiling"]:
        raise ValueError("alpha_floor 必须小于 alpha_ceiling。")
    return value


def _cv2():
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("增强人物合成需要 opencv-python-headless，请重新运行 bash scripts/setup_cloud.sh。") from exc
    return cv2


def _odd(n: float) -> int:
    n = max(1, int(round(n)))
    return n if n % 2 else n + 1


def box_blur(image, radius: float):
    cv2 = _cv2()
    k = _odd(2 * radius + 1)
    return cv2.blur(image, (k, k), borderType=cv2.BORDER_REFLECT)


def gaussian(image, sigma: float):
    if sigma <= 0:
        return image
    cv2 = _cv2()
    return cv2.GaussianBlur(image, (0, 0), sigma, borderType=cv2.BORDER_REFLECT)


def refine_alpha(alpha, previous, p: dict):
    """Clip haze, steady small flicker. ``previous`` is the last refined alpha."""
    import numpy as np
    a = np.clip((alpha - p["alpha_floor"]) / (p["alpha_ceiling"] - p["alpha_floor"]), 0, 1)
    if previous is not None and p["temporal"] > 0:
        diff = np.abs(a - previous)
        weight = p["temporal"] * np.clip(1 - diff / p["temporal_threshold"], 0, 1)
        a = a + weight * (previous - a)
    return a.astype(np.float32)


def _fusion(image, fg, bg, alpha, radius):
    import numpy as np
    a3 = alpha[..., None]
    blurred_alpha = box_blur(alpha, radius)[..., None]
    blurred_f = box_blur(fg * a3, radius) / (blurred_alpha + 1e-5)
    blurred_b = box_blur(bg * (1 - a3), radius) / ((1 - blurred_alpha) + 1e-5)
    f = blurred_f + a3 * (image - a3 * blurred_f - (1 - a3) * blurred_b)
    return np.clip(f, 0, 1), blurred_b


def estimate_foreground(image, alpha):
    """Blur-fusion foreground colour estimate (two passes: radius 90, then 6).

    The wide pass runs at a quarter of the resolution; it only supplies smooth
    average colours, so the result at alpha = 1 is still exactly ``image``.
    """
    import numpy as np
    cv2 = _cv2()
    h, w = alpha.shape
    scale = 4
    sw, sh = max(2, w // scale), max(2, h // scale)
    small_i = cv2.resize(image, (sw, sh), interpolation=cv2.INTER_AREA)
    small_a = cv2.resize(alpha, (sw, sh), interpolation=cv2.INTER_AREA)
    a3 = small_a[..., None]
    radius = 90 * min(w, h) / 720 / scale
    blurred_alpha = box_blur(small_a, radius)[..., None]
    blurred_f = box_blur(small_i * a3, radius) / (blurred_alpha + 1e-5)
    blurred_b = box_blur(small_i * (1 - a3), radius) / ((1 - blurred_alpha) + 1e-5)
    blurred_f = cv2.resize(blurred_f, (w, h), interpolation=cv2.INTER_LINEAR)
    blurred_b = cv2.resize(blurred_b, (w, h), interpolation=cv2.INTER_LINEAR)
    full = alpha[..., None]
    first = np.clip(blurred_f + full * (image - full * blurred_f - (1 - full) * blurred_b), 0, 1)
    second, _ = _fusion(image, first, blurred_b, alpha, max(2.0, 6 * min(w, h) / 720))
    return second.astype(np.float32)


def neutral_mask(image, low: float = 0.15, high: float = 0.97, saturation: float = 0.15):
    """Unclipped, near-grey pixels: white shirts, walls, grey fabric."""
    import numpy as np
    top, bottom = image.max(axis=-1), image.min(axis=-1)
    return (top > low) & (top < high) & ((top - bottom) / np.maximum(top, 1e-4) < saturation)


def harmonize_gains(fg_neutral, bg_neutral, strength: float, luma_strength: float = 0.0):
    """Per-channel gains moving the person's white balance toward the background.

    Inputs are mean colours of near-grey pixels, so the person's own colours
    (skin, a red shirt) do not count as a colour cast. Chromatic gains keep
    the person's luma; ``luma_strength`` then moves brightness. Gains are
    clamped to ±10 % so skin cannot turn an odd colour.
    """
    import numpy as np
    fg = np.maximum(np.asarray(fg_neutral, np.float64), 1e-4)
    bg = np.maximum(np.asarray(bg_neutral, np.float64), 1e-4)
    gains = ((bg / bg.mean()) / (fg / fg.mean())) ** strength
    gains *= float(np.dot(LUMA, fg)) / float(np.dot(LUMA, fg * gains))
    if luma_strength:
        gains *= (float(np.dot(LUMA, bg)) / float(np.dot(LUMA, fg))) ** luma_strength
    return np.clip(gains, *GAIN_RANGE).astype(np.float32)


def prepare_background(path: Path, width: int, height: int):
    """Scale-to-fill and centre-crop, matching the baseline's ffmpeg geometry."""
    import numpy as np
    from PIL import Image
    with Image.open(path) as picture:
        picture = picture.convert("RGB")
        scale = max(width / picture.width, height / picture.height)
        size = (max(width, math.ceil(picture.width * scale)), max(height, math.ceil(picture.height * scale)))
        picture = picture.resize(size, Image.LANCZOS)
        left, top = (size[0] - width) // 2, (size[1] - height) // 2
        picture = picture.crop((left, top, left + width, top + height))
        return np.asarray(picture, np.float32) / 255


def _smooth(image, sigma: float, factor: int):
    """Gaussian blur computed at 1/factor resolution; for wide, smooth fields."""
    cv2 = _cv2()
    h, w = image.shape[:2]
    small = cv2.resize(image, (max(2, w // factor), max(2, h // factor)), interpolation=cv2.INTER_AREA)
    return cv2.resize(gaussian(small, sigma / factor), (w, h), interpolation=cv2.INTER_LINEAR)


class Compositor:
    """Stateful per-frame compositor; frames must arrive in order."""

    def __init__(self, background, p: dict, gains=None):
        import numpy as np
        self.p = p
        h, w, _ = background.shape
        self.unit = w / 720
        self.background = gaussian(background, p["background_blur"] * self.unit).astype(np.float32)
        self.gains = np.ones(3, np.float32) if gains is None else np.asarray(gains, np.float32)
        self.previous = None

    def frame(self, image, alpha):
        """``image`` float32 HxWx3 in [0, 1]; ``alpha`` float32 HxW raw RVM alpha."""
        return self.composite(image, self.next_alpha(alpha))

    def next_alpha(self, alpha):
        """Sequential step: refined alpha depends on the previous frame."""
        self.previous = refine_alpha(alpha, self.previous, self.p)
        return self.previous

    def composite(self, image, a):
        """Stateless step for one frame; safe to run in parallel threads."""
        import numpy as np
        p = self.p
        fg = estimate_foreground(image, a) if p["decontaminate"] else image
        if p["sharpen"] > 0:
            fg = np.clip(fg + p["sharpen"] * (fg - gaussian(fg, 1.2 * self.unit)), 0, 1)
        fg = np.clip(fg * self.gains, 0, 1)
        bg = self.background
        if p["shadow"] > 0:
            shadow = _smooth(a, p["shadow_radius"] * self.unit, 4)
            shift = int(round(p["shadow_offset_y"] * self.unit))
            if shift > 0:
                shadow = np.concatenate([np.repeat(shadow[:1], shift, 0), shadow[:-shift]])
            elif shift < 0:
                shadow = np.concatenate([shadow[-shift:], np.repeat(shadow[-1:], -shift, 0)])
            bg = bg * (1 - p["shadow"] * shadow)[..., None]
        a3 = a[..., None]
        out = fg * a3 + bg * (1 - a3)
        if p["light_wrap"] > 0:
            sigma = p["light_wrap_radius"] * self.unit
            around = _smooth(1 - a, sigma, 2)
            light = _smooth(bg * (1 - a3), sigma, 2) / np.maximum(around, 1e-3)[..., None]
            mask = (p["light_wrap"] * a * around)[..., None]
            out = out * (1 - mask) + light * mask
        return np.clip(out, 0, 1)


def _raw(args, frame_bytes):
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            bufsize=frame_bytes * 2)


def _read_exact(stream, size):
    data = stream.read(size)
    if data and len(data) != size:
        raise RuntimeError("解码得到不完整的画面帧。")
    return data


def sample_gains(video: Path, alpha_path: Path, background, width: int, height: int,
                 duration: float, p: dict, samples: int = 8):
    """Person/background mean colours from frames spread over the clip."""
    import numpy as np
    if p["harmonize"] <= 0 and p["harmonize_luma"] <= 0:
        return np.ones(3, np.float32), None
    totals, count, solid_total = np.zeros(3), 0, 0
    for i in range(samples):
        t = duration * (i + 0.5) / samples
        rgb = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(video),
                              "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             check=True, capture_output=True).stdout
        mask = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(alpha_path),
                               "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=lanczos",
                               "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                              check=True, capture_output=True).stdout
        if len(rgb) != width * height * 3 or len(mask) != width * height:
            continue
        image = np.frombuffer(rgb, np.uint8).reshape(height, width, 3).astype(np.float64) / 255
        solid = np.frombuffer(mask, np.uint8).reshape(height, width) > 242
        grey = solid & neutral_mask(image)
        solid_total += int(solid.sum())
        totals += image[grey].sum(axis=0)
        count += int(grey.sum())
    # Too few grey pixels on the person: no reliable reference, leave colours.
    if count < max(2000, 0.005 * solid_total):
        return np.ones(3, np.float32), {"skipped": "人物缺少中性色参考，未调整色彩"}
    fg_mean = totals / count
    bg_grey = background[neutral_mask(background)]
    if len(bg_grey) < 2000:
        return np.ones(3, np.float32), {"skipped": "背景缺少中性色参考，未调整色彩"}
    bg_mean = bg_grey.mean(axis=0)
    gains = harmonize_gains(fg_mean, bg_mean, p["harmonize"], p["harmonize_luma"])
    return gains, {"person_neutral_rgb": [round(float(x), 4) for x in fg_mean],
                   "background_neutral_rgb": [round(float(x), 4) for x in bg_mean],
                   "person_neutral_fraction": round(count / max(1, solid_total), 4)}


def render(video: Path, alpha_path: Path, background_path: Path, output: Path, *,
           width: int, height: int, duration: float, frames: int, p: dict) -> dict:
    """Write the enhanced composite with the original audio stream copied."""
    import numpy as np
    cv2 = _cv2()
    cv2.setNumThreads(4)
    background = prepare_background(background_path, width, height)
    gains, stats = sample_gains(video, alpha_path, background, width, height, duration, p)
    compositor = Compositor(background, p, gains)
    rgb_bytes, alpha_bytes = width * height * 3, width * height
    source = _raw(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-t", str(duration),
                   "-vf", "fps=30", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], rgb_bytes)
    matte = _raw(["ffmpeg", "-nostdin", "-v", "error", "-i", str(alpha_path),
                  "-vf", f"scale={width}:{height}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                 alpha_bytes)
    writer = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "-s", f"{width}x{height}", "-r", "30", "-i", "-", "-i", str(video),
                               "-map", "0:v", "-map", "1:a?", "-t", str(duration), "-frames:v", str(frames),
                               "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
                               "-c:a", "copy", "-map_metadata", "-1", "-movflags", "+faststart",
                               "-n", str(output)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    written = 0

    def work(rgb, a):
        image = np.frombuffer(rgb, np.uint8).reshape(height, width, 3).astype(np.float32) / 255
        return (compositor.composite(image, a) * 255 + 0.5).astype(np.uint8).tobytes()

    pending = deque()
    # OpenCV and large NumPy operations release the GIL, so a few threads
    # overlap frames; output order is kept by writing futures first-in first-out.
    pool = ThreadPoolExecutor(max_workers=3)
    try:
        read, exhausted = 0, False
        while True:
            while not exhausted and read < frames and len(pending) < 6:
                rgb = _read_exact(source.stdout, rgb_bytes)
                mask = _read_exact(matte.stdout, alpha_bytes)
                if not rgb or not mask:
                    exhausted = True
                    break
                alpha = np.frombuffer(mask, np.uint8).reshape(height, width).astype(np.float32) / 255
                pending.append(pool.submit(work, rgb, compositor.next_alpha(alpha)))
                read += 1
            if not pending:
                break
            writer.stdin.write(pending.popleft().result())
            written += 1
            if written % 60 == 0:
                print(f"  增强合成进度：{written} 帧", flush=True)
        writer.stdin.close()
        if writer.wait():
            raise RuntimeError("增强合成编码失败：" + writer.stderr.read().decode(errors="replace")[-2000:])
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        for proc in (source, matte, writer):
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
    if written != frames:
        raise RuntimeError(f"增强合成帧数 {written} 与蒙版帧数 {frames} 不一致。")
    return {"frames": written, "gains": [round(float(g), 4) for g in gains], "color_stats": stats}

