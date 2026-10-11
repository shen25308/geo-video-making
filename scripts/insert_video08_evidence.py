"""Show supplied research evidence below captions while keeping the face visible."""
from pathlib import Path
import argparse
import json
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples/video-08'
SETTINGS = json.loads((SOURCE / 'edits/render-settings.json').read_text())
JOB = ROOT / 'outputs/video-08-revision-20261011'
WORK = JOB / 'work'

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('variant', choices=['original', 'white', 'office', 'plants', 'study'])
p.add_argument('--sample-time', type=float, help='Time in the revised, normal-speed source')
p.add_argument('--source-video', type=Path, help='Use an inspected local preview for a sample')
a = p.parse_args()
config = {
    'original': (1., WORK / 'joined-source.mp4', '01_紧凑拼接原片_下方配图_修改版.mp4'),
    'white': (1., JOB / 'white-full/video.mp4', '02_原片_白底黑字_下方配图_修改版.mp4'),
    'office': (.96, JOB / 'full-office/video.mp4', '03_镜像_096倍速_办公室_漫画字幕_修改版.mp4'),
    'plants': (.88, JOB / 'full-plants/video.mp4', '04_镜像_088倍速_绿植_青橙字幕_修改版.mp4'),
    'study': (.93, JOB / 'full-study/video.mp4', '05_镜像_093倍速_书房_气泡字幕_修改版.mp4'),
}
speed, source, filename = config[a.variant]
if a.source_video is not None:
    source = a.source_video
renderdir = WORK / ('evidence-' + a.variant + ('-sample' if a.sample_time is not None else ''))
renderdir.mkdir(exist_ok=True)
destdir = JOB / '交付视频'
destdir.mkdir(exist_ok=True)
dest = destdir / filename if a.sample_time is None else renderdir / f'sample-{a.sample_time:.3f}.jpg'

def enabled(intervals):
    # End-exclusive intervals avoid drawing both panels on a transition frame.
    return '+'.join(f'gte(t,{start/speed:.9f})*lt(t,{end/speed:.9f})' for start, end in intervals)

q = enabled(SETTINGS['quote_intervals'])
c = enabled(SETTINGS['chart_intervals'])
crop = SETTINGS['chart_crop']
filters = [
    f"[0:v]drawbox=x=16:y={SETTINGS['panel_top']}:w=688:h={SETTINGS['panel_height']}:color=white:t=fill:enable='{q}+{c}'[panel]",
    '[1:v]scale=660:-2:flags=lanczos[quoteimg]',
    f"[panel][quoteimg]overlay=30:1002:enable='{q}':eof_action=repeat[quoted]",
    f"[2:v]crop={crop['width']}:{crop['height']}:{crop['x']}:{crop['y']},scale=660:-2:flags=lanczos[chartimg]",
    f"[quoted][chartimg]overlay=30:1005:enable='{c}':eof_action=repeat[illustrated]",
]
labels = [
    ('research', 'Semrush × Kevin Indig', 32, '#252A31', '(w-tw)/2', 950, q),
    ('overlap', '引用域名重合 25.6%', 40, '#252A31', '(w-tw)/2', 1128, q),
    ('different', '近四分之三的来源不同', 28, '#4C535C', '(w-tw)/2', 1194, q),
    ('reddit', 'Reddit 引用占比', 32, '#252A31', '(w-tw)/2', 948, c),
    ('instant', 'Instant', 27, '#985FD4', '115', 984, c),
    ('arrow', '→', 27, '#4C535C', '(w-tw)/2', 982, c),
    ('thinking', 'Thinking', 27, '#287D35', '447', 984, c),
]
font = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
chain = []
for name, text, size, color, x, y, enable in labels:
    file = renderdir / (name + '.txt')
    file.write_text(text, encoding='utf8')
    chain.append(f"drawtext=fontfile='{font}':textfile='{file}':expansion=none:fontsize={size}:fontcolor={color}:x={x}:y={y}:enable='{enable}'")
filters.append('[illustrated]' + ','.join(chain) + ',format=yuv420p[v]')
cmd = ['ffmpeg', '-v', 'warning', '-nostdin', '-n', '-threads', '2', '-i', str(source),
       '-i', str(SOURCE / 'assets/quote.jpg'), '-i', str(SOURCE / 'assets/chart.jpg'),
       '-filter_complex_threads', '2', '-filter_complex', ';'.join(filters), '-map', '[v]']
if a.sample_time is not None:
    cmd += ['-ss', str(a.sample_time / speed), '-frames:v', '1', '-an', str(dest)]
else:
    # Use stream EOF instead of a theoretical -t limit, retaining all AAC packets.
    cmd += ['-map', '0:a:0', '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-threads', '2',
            '-pix_fmt', 'yuv420p', '-fps_mode', 'passthrough', '-enc_time_base:v', '1:90000',
            '-c:a', 'copy', '-map_metadata', '-1', '-movflags', '+faststart', str(dest)]
subprocess.run(cmd, check=True)
print(dest, flush=True)
