#!/usr/bin/env python3
"""Restore burned-in caption boxes from the source over a lip-synced render.

Lip-sync models (MuseTalk, HeyGen, ...) can extend the regenerated jaw into a
white caption box that sits just under the chin. This tool finds the caption
boxes in every *source* frame (near-pure-white, almost perfectly rectangular
regions such as subtitle cards and code cards) and copies those source pixels
back onto the generated frame. Everything else stays as generated.

Requirements: numpy, opencv-python-headless, ffmpeg/ffprobe on PATH.
Both videos must have the same size, frame rate and frame count (for HeyGen,
request keep_the_same_format). Output is video only; mux the audio afterwards.

Example:
  python scripts/restore_caption_boxes.py source.mp4 lipsync.mp4 fixed.mp4
"""
import argparse
import json
import subprocess
import sys

import cv2
import numpy as np


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                          "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames", "-of", "json", path],
                         check=True, capture_output=True, text=True).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], s["r_frame_rate"], int(s["nb_read_frames"])


def frames(path, w, h):
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                            stdout=subprocess.PIPE)
    size = w * h * 3
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    proc.wait()


def caption_mask(src, thr, kernel):
    white = (src.min(2) >= thr).astype(np.uint8)
    closed = cv2.morphologyEx(white, cv2.MORPH_CLOSE, kernel)
    n, lab, st, _ = cv2.connectedComponentsWithStats(closed)
    mask = np.zeros(white.shape, np.uint8)
    boxes = []
    for k in range(1, n):
        x, y, bw, bh, area = st[k]
        if area > 4000 and bw > 120 and 40 <= bh <= 400 and area / (bw * bh) > 0.93:
            mask[lab == k] = 1
            boxes.append((int(x), int(y), int(bw), int(bh)))
    return cv2.dilate(mask, np.ones((5, 5), np.uint8)), boxes


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source")
    p.add_argument("generated")
    p.add_argument("out")
    p.add_argument("--thr", type=int, default=245, help="min channel value counted as caption white")
    p.add_argument("--crf", type=int, default=14)
    a = p.parse_args()

    sw, sh, sfps, sn = probe(a.source)
    gw, gh, gfps, gn = probe(a.generated)
    if (sw, sh, sfps) != (gw, gh, gfps) or abs(sn - gn) > 1:
        sys.exit(f"mismatch: source {sw}x{sh}@{sfps} {sn}f vs generated {gw}x{gh}@{gfps} {gn}f")

    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{sw}x{sh}",
                            "-r", sfps, "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", str(a.crf),
                            "-pix_fmt", "yuv420p", a.out], stdin=subprocess.PIPE)
    kernel = np.ones((25, 25), np.uint8)
    changed = []
    for i, (src, gen) in enumerate(zip(frames(a.source, sw, sh), frames(a.generated, gw, gh))):
        mask, boxes = caption_mask(src, a.thr, kernel)
        out = gen
        if boxes:
            m = mask.astype(bool)
            diff = np.abs(gen.astype(np.int16) - src.astype(np.int16)).max(2)[m]
            # re-encoding noise touches text edges only; count clearly repainted caption pixels
            altered = float((diff > 40).mean()) if diff.size else 0.0
            if altered > 0.005:
                num, den = (int(v) for v in sfps.split("/"))
                changed.append({"frame": i, "time_s": round(i * den / num, 3), "altered_pct": round(altered * 100, 2),
                                "boxes": boxes})
            out = np.where(m[:, :, None], src, gen)
        enc.stdin.write(np.ascontiguousarray(out).tobytes())
    enc.stdin.close()
    enc.wait()
    print(json.dumps({"frames": sn, "frames_where_caption_was_altered": len(changed),
                      "worst": sorted(changed, key=lambda c: -c["altered_pct"])[:5]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
