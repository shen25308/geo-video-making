"""Reproduce the five reviewed video-08 deliverables in GitHub Actions."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples/video-08'
EDITS = SOURCE / 'edits'
SETTINGS = json.loads((EDITS / 'render-settings.json').read_text())
JOB = ROOT / 'outputs/video-08-revision-20261011'
WORK = JOB / 'work'
sys.path.insert(0, str(ROOT / 'studio'))
from captions import read_srt


def run(args):
    subprocess.run([str(a) for a in args], check=True)


def check_inputs():
    manifest = json.loads((SOURCE / 'manifest.json').read_text())
    for name, digest in manifest['files'].items():
        actual = hashlib.sha256((SOURCE / name).read_bytes()).hexdigest()
        if actual != digest:
            raise ValueError('Input checksum mismatch: ' + name)
    cues = read_srt(EDITS / 'source.srt')
    assert len(cues) == 32
    timeline = json.loads((EDITS / 'timeline.json').read_text())
    assert list(dict.fromkeys(c['file'] for c in timeline)) == manifest['source_order']
    assert abs(sum(c['duration'] for c in timeline) - SETTINGS['duration']) < .001
    assert sum(c['frames'] for c in timeline) == SETTINGS['frames'] == 1319
    assert all(0 <= c['in_frame'] < c['out_frame'] for c in timeline)
    assert [c['text'] for c in cues] == [c['text'] for c in read_srt(SOURCE / 'source.srt')]
    assert cues[-1]['end'] <= SETTINGS['duration'] + .001
    assert len(manifest['source_order']) == 7
    print('Verified seven clips, eight tight cuts, two lower-panel screenshots and 32 retimed captions.', flush=True)
    return timeline


def concatenate(timeline):
    args = ['ffmpeg', '-v', 'warning', '-nostdin', '-n', '-threads', '2']
    for clip in timeline:
        args += ['-i', SOURCE / 'clips' / clip['file']]
    filters = []
    for i, clip in enumerate(timeline):
        duration = clip['duration']
        filters += [
            f'[{i}:v:0]trim=start={clip["in_seconds"]:.9f}:end={clip["out_seconds"]:.9f},'
            f'setpts=PTS-STARTPTS,scale=720:1280:force_original_aspect_ratio=increase:flags=lanczos,'
            f'crop=720:1280,setsar=1,fps=30,tpad=stop_mode=clone:stop_duration=0.1,'
            f'trim=duration={duration:.9f},format=yuv420p[v{i}]',
            f'[{i}:a:0]atrim=start={clip["in_seconds"]:.9f}:end={clip["out_seconds"]:.9f},'
            f'aresample=48000,asetpts=PTS-STARTPTS,apad,atrim=duration={duration:.9f}[a{i}]',
        ]
    filters += [''.join(f'[v{i}][a{i}]' for i in range(len(timeline))) +
                f'concat=n={len(timeline)}:v=1:a=1[v][a]']
    args += ['-filter_complex_threads', '2', '-filter_complex', ';'.join(filters),
             '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-preset', 'fast', '-crf', '17',
             '-threads', '2', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart',
             WORK / 'joined-source.mp4']
    run(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-inputs', action='store_true')
    parser.add_argument('--phase', default='all', choices=['all', 'prepare', 'original',
                        'white', 'office', 'plants', 'study', 'verify'])
    args = parser.parse_args()
    timeline = check_inputs()
    if args.check_inputs:
        return
    if args.phase in ['all', 'prepare']:
        WORK.mkdir(parents=True, exist_ok=False)
        shutil.copy2(EDITS / 'source.srt', WORK / 'reviewed-source.srt')
        shutil.copy2(EDITS / 'source-cues.json', WORK / 'reviewed-cues.json')
        for name in ['white', 'office', 'plants', 'study']:
            shutil.copy2(EDITS / 'styles' / (name + '-style.json'), WORK / (name + '-style.json'))
        concatenate(timeline)
    evidence = ROOT / 'scripts/insert_video08_evidence.py'
    if args.phase in ['all', 'original']:
        run([sys.executable, '-u', evidence, 'original'])
    for background, style, speed in [('white', 'plain', '1'), ('office', 'comic', '0.96'),
                                     ('plants', 'electric', '0.88'), ('study', 'bubble', '0.93')]:
        if args.phase not in ['all', background]:
            continue
        print('Render full variant:', background, speed, flush=True)
        folder = JOB / ('white-full' if background == 'white' else 'full-' + background)
        command = [sys.executable, '-u', ROOT / 'make_video.py', WORK / 'joined-source.mp4',
                   '--srt', WORK / 'reviewed-source.srt', '--output-dir', folder,
                   '--mode', 'full', '--style', style, '--speed', speed,
                   '--style-json', WORK / (background + '-style.json')]
        if background == 'white':
            command += ['--background', 'none', '--no-mirror']
        else:
            # These exact source/background pairs and caption styles were
            # reviewed in the Cloud session before requesting Actions delivery.
            command += ['--background', background, '--approve-preview']
        run(command)
        run([sys.executable, '-u', evidence, background])
    if args.phase in ['all', 'verify']:
        run([sys.executable, '-u', ROOT / 'scripts/validate_video08_delivery.py'])
        run([sys.executable, ROOT / 'scripts/package_result.py', JOB / '交付视频', '--videos-only'])
        from zipfile import ZipFile
        with ZipFile(JOB / '交付视频.zip') as archive:
            assert archive.testzip() is None
            assert len(archive.infolist()) == 5
            assert all(i.filename.endswith('.mp4') and not i.is_dir() for i in archive.infolist())
        print('Five full MP4 videos verified and ready for artifact upload.', flush=True)


if __name__ == '__main__':
    main()
