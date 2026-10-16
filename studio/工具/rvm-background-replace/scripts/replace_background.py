#!/usr/bin/env python3
"""RVM person matting, reusable alpha cache, static background composition."""
import argparse
import hashlib
import json
import signal
import shutil
import subprocess as sp
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from process_control import run_logged, stop_process

MODEL_SHA = '88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828'


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def progress_lines(label):
    stamp = None

    def report(line):
        nonlocal stamp
        if line.startswith('out_time='):
            stamp = line.partition('=')[2]
        elif line.startswith('progress=') and stamp is not None:
            print(f'进度：{label} {stamp}', flush=True)
            stamp = None
    return report


def probe(path):
    try:
        return json.loads(sp.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                         '-show_format', '-of', 'json', str(path)], timeout=30))
    except sp.TimeoutExpired as exc:
        raise RuntimeError('Video inspection did not finish within 30 seconds') from exc


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', type=Path)
    p.add_argument('--background', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument('--work-dir', required=True, type=Path, help='New directory; or valid cache with --reuse-matte')
    p.add_argument('--model', type=Path, default=Path.home()/'.codex/models/rvm/rvm_mobilenetv3_fp32.onnx')
    p.add_argument('--seconds', type=float, help='Test the beginning; omit for full video')
    p.add_argument('--reuse-matte', action='store_true')
    a = p.parse_args()
    start = time.perf_counter()
    for tool in ('ffmpeg', 'ffprobe'):
        if not shutil.which(tool):
            p.error(f'Missing {tool}')
    for path in (a.input, a.background, a.model):
        if not path.is_file():
            p.error(f'File missing: {path}')
    report = a.output.with_suffix('.timing.json')
    if a.output.suffix.lower() != '.mp4' or a.output.exists() or report.exists():
        p.error('Choose a new .mp4 output and timing report')
    if a.seconds is not None and a.seconds <= 0:
        p.error('--seconds must be positive')
    if digest(a.model) != MODEL_SHA:
        p.error('Model SHA-256 mismatch; use the documented official FP32 MobileNetV3 model')
    info = probe(a.input)
    v = next(s for s in info['streams'] if s.get('codec_type') == 'video'
             and not s.get('disposition', {}).get('attached_pic'))
    rotation = float(v.get('tags', {}).get('rotate', 0))
    for side in v.get('side_data_list', []):
        rotation = float(side.get('rotation', rotation))
    if rotation % 360 or v.get('color_transfer') in ('smpte2084', 'arib-std-b67'):
        p.error('Normalize rotation/HDR to upright SDR and inspect before using this script')
    audio = [s for s in info['streams'] if s.get('codec_type') == 'audio']
    if any(s.get('codec_name') != 'aac' for s in audio):
        p.error('Lossless audio-copy route requires AAC or no audio; normalize other codecs explicitly')
    if any(abs(float(s.get('start_time', 0))) > 0.001 for s in [v] + audio):
        p.error('Nonzero stream start timestamps: normalize and check sync before processing')
    w, h = v['width'], v['height']
    if w % 2 or h % 2 or v.get('sample_aspect_ratio', '1:1') not in ('1:1', 'N/A'):
        p.error('Requires even dimensions and square pixels')
    duration = min(float(v.get('duration') or info['format']['duration']), a.seconds or float('inf'))
    scale = min(1, 1280 / max(w, h))
    iw, ih = max(2, round(w * scale / 2) * 2), max(2, round(h * scale / 2) * 2)
    config = dict(source_sha256=digest(a.input), model_sha256=MODEL_SHA,
                  duration=duration, fps=30, width=w, height=h, inference_width=iw,
                  inference_height=ih, downsample_ratio=0.375, threads=4, schema=1)
    manifest = a.work_dir / 'matte.json'
    mask = a.work_dir / 'alpha.mkv'
    if a.reuse_matte:
        cached = json.loads(manifest.read_text())
        if cached['config'] != config or digest(mask) != cached['alpha_sha256']:
            p.error('Cache does not match source, model, settings, or alpha file')
    elif a.work_dir.exists():
        p.error('Work directory exists; use a new one or --reuse-matte for a completed cache')
    a.work_dir.mkdir(parents=True, exist_ok=a.reuse_matte)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    preflight = time.perf_counter() - start
    processing = time.perf_counter()
    mask_seconds = 0
    if not a.reuse_matte:
        import numpy as np
        import onnxruntime as ort
        tick = time.perf_counter()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        sess = ort.InferenceSession(str(a.model), sess_options=opts, providers=['CPUExecutionProvider'])
        rec = [np.zeros((1, 1, 1, 1), np.float32) for _ in range(4)]
        reader = writer = None
        frames = 0
        try:
            reader = sp.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2',
                               '-filter_threads', '2', '-i', str(a.input),
                               '-t', str(duration), '-vf', f'fps=30,scale={iw}:{ih}',
                               '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-threads', '2', '-'], stdout=sp.PIPE)
            writer = sp.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'rawvideo',
                               '-pix_fmt', 'gray', '-s', f'{iw}x{ih}', '-r', '30', '-i', '-',
                               '-c:v', 'ffv1', '-threads', '2', '-filter_threads', '2',
                               '-n', str(mask)], stdin=sp.PIPE)
            while True:
                b = reader.stdout.read(iw * ih * 3)
                if not b:
                    break
                if len(b) != iw * ih * 3:
                    raise RuntimeError('Partial decoded frame')
                arr = np.frombuffer(b, np.uint8).reshape(ih, iw, 3).transpose(2, 0, 1)[None].astype(np.float32) / 255
                _, alpha, *rec = sess.run(None, dict(src=arr, r1i=rec[0], r2i=rec[1],
                    r3i=rec[2], r4i=rec[3], downsample_ratio=np.array([0.375], np.float32)))
                writer.stdin.write((np.clip(alpha[0, 0], 0, 1) * 255).astype(np.uint8).tobytes())
                frames += 1
                if frames % 60 == 0:
                    print(f'{frames} frames', flush=True)
            writer.stdin.close()
            try:
                writer_status = writer.wait(timeout=30)
                reader_status = reader.wait(timeout=30)
            except sp.TimeoutExpired as exc:
                raise RuntimeError('Decode/mask encoder did not finish within 30 seconds') from exc
            if writer_status or reader_status or not frames:
                raise RuntimeError('Decode/mask encoding failed or empty input')
        finally:
            for proc in (reader, writer):
                stop_process(proc)
        mask_seconds = time.perf_counter() - tick
        cached = dict(config=config, frames=frames, alpha_sha256=digest(mask),
                      original_mask_seconds=mask_seconds)
        manifest.write_text(json.dumps(cached, indent=2))
    # Both foreground and mask use exactly the same 30fps timeline.
    print('阶段：背景合成', flush=True)
    tick = time.perf_counter()
    graph = (f'[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},'
             'setsar=1,format=gbrp,settb=1/30,setpts=N[bg];'
             '[1:v]fps=30,format=gbrp,settb=1/30,setpts=N[fg];'
             f'[2:v]scale={w}:{h}:flags=lanczos,format=gbrp,settb=1/30,setpts=N[mask];'
             '[bg][fg][mask]maskedmerge,format=yuv420p[out]')
    run_logged(['ffmpeg', '-nostdin', '-v', 'error', '-nostats',
         '-progress', 'pipe:1', '-stats_period', '5', '-filter_complex_threads', '2',
         '-loop', '1', '-framerate', '30', '-threads', '2',
         '-i', str(a.background), '-threads', '2', '-i', str(a.input),
         '-threads', '2', '-i', str(mask), '-filter_complex', graph,
         '-map', '[out]', '-map', '1:a?', '-t', str(duration), '-frames:v', str(cached['frames']),
         '-c:v', 'libx264', '-threads', '2', '-crf', '18', '-preset', 'fast', '-c:a', 'copy',
         '-map_metadata', '-1', '-movflags', '+faststart', '-n', str(a.output)],
         '背景合成', a.output.with_suffix('.composite.log'),
         timeout=max(300, duration * 60), on_line=progress_lines('背景合成'),
         start_new_session=False)
    composite_seconds = time.perf_counter() - tick
    total = time.perf_counter() - processing
    print('阶段：检查换背景视频', flush=True)
    tick = time.perf_counter()
    run_logged(['ffmpeg', '-nostdin', '-v', 'error', '-nostats',
                     '-progress', 'pipe:1', '-stats_period', '5', '-threads', '2',
                     '-filter_threads', '2', '-xerror', '-i', str(a.output),
                     '-map', '0:v:0', '-an', '-vsync', '0', '-enc_time_base', '-1',
                     '-threads', '2', '-f', 'null', '-'],
                     '换背景解码检查', a.output.with_suffix('.validation.log'),
                     timeout=max(300, duration * 20), on_line=progress_lines('换背景检查'),
                     start_new_session=False)
    metadata = probe(a.output)
    ov = next(s for s in metadata['streams'] if s.get('codec_type') == 'video')
    if int(ov.get('nb_frames', -1)) != cached['frames']:
        raise RuntimeError('Frame count mismatch')
    if abs(float(metadata['format']['duration']) - duration) > 0.12:
        raise RuntimeError('Duration mismatch')
    if sum(s.get('codec_type') == 'audio' for s in metadata['streams']) != len(audio):
        raise RuntimeError('Audio stream count mismatch')
    data = dict(backend='RVM MobileNetV3 FP32 ONNX CPU', input=str(a.input.resolve()),
                output=str(a.output.resolve()), background=str(a.background.resolve()),
                config=config, frames=cached['frames'], reused_matte=a.reuse_matte,
                preflight_seconds=preflight, mask_seconds=mask_seconds,
                composite_seconds=composite_seconds, processing_seconds=total,
                validation_seconds=time.perf_counter()-tick, wall_seconds=time.perf_counter()-start,
                audio='original AAC copied', fps_policy='resampled to 30fps; original duration and speech speed',
                decode_passed=True, visual_qc='not performed by script', background_type='static image')
    with report.open('x') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    def interrupted(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, sp.CalledProcessError, ImportError) as e:
        sys.exit(str(e))
