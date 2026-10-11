"""Insert supplied research screenshots into a rendered talking-head video."""
from pathlib import Path
import argparse
import json
import subprocess
import sys
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
JOB=ROOT/'outputs/video-08-delivery'
WORK=JOB/'work'
UPLOAD=ROOT/'examples/video-08/assets'
sys.path.insert(0,str(ROOT))
import make_video
import render_cards

p=argparse.ArgumentParser()
p.add_argument('variant',choices=['original','white','office','plants','study'])
p.add_argument('--sample-time',type=float)
a=p.parse_args()
config={
 'original':(1.0,WORK/'joined-source.mp4','01_拼接原片_含配图.mp4','plain'),
 'white':(1.0,JOB/'white-full/video.mp4','02_原片字幕_白底黑字.mp4','plain'),
 'office':(.96,JOB/'full-office/video.mp4','03_镜像_096倍速_办公室_漫画强调字幕.mp4','comic'),
 'plants':(.88,JOB/'full-plants/video.mp4','04_镜像_088倍速_绿植_青橙强调字幕.mp4','electric'),
 'study':(.93,JOB/'full-study/video.mp4','05_镜像_093倍速_书房_气泡强调字幕.mp4','bubble'),
}
speed,source,filename,mode=config[a.variant]
renderdir=WORK/('evidence-'+a.variant+('-sample' if a.sample_time is not None else ''))
renderdir.mkdir(exist_ok=True)
destdir=JOB/'交付视频'
destdir.mkdir(exist_ok=True)
dest=destdir/filename if a.sample_time is None else renderdir/'sample.jpg'
quote=(18.68/speed,23.60/speed)
chart=(26.653333333/speed,32.733333333/speed)
def between(interval):
 return f'between(t,{interval[0]:.6f},{interval[1]:.6f})'
q=between(quote); c=between(chart)
filters=[
 f'[0:v:0]drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable=\'{q}+{c}\'[paper]',
 '[1:v]scale=680:-2:flags=lanczos[quoteimg]',
 f'[paper][quoteimg]overlay=20:568:enable=\'{q}\':eof_action=repeat[quoted]',
 '[2:v]scale=684:-2:flags=lanczos[chartimg]',
 f'[quoted][chartimg]overlay=18:112:enable=\'{c}\':eof_action=repeat[illustrated]',
]
labels=[
 ('same-question','同一问题 · 不同推理模式',36,'#30343B',206,q),
 ('overlap-number','25.6%',124,'#243A34',292,q),
 ('overlap-explanation','引用域名重合',38,'#30343B',447,q),
 ('quote-description','近四分之三的引用来源不同',35,'#30343B',775,q),
 ('reddit-comparison','Reddit: 15% → 7%',42,'#30343B',957,c),
]
font='/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
chain=[]
for name,text,size,color,y,enable in labels:
 file=renderdir/(name+'.txt');file.write_text(text,encoding='utf8')
 chain.append(f"drawtext=fontfile='{font}':textfile='{file}':expansion=none:fontsize={size}:fontcolor={color}:x=(w-tw)/2:y={y}:enable='{enable}'")
filters.append('[illustrated]'+','.join(chain)+'[titled]')
cmd=['ffmpeg','-v','warning','-nostdin','-n','-threads','2','-i',str(source),'-i',str(UPLOAD/'quote.jpg'),'-i',str(UPLOAD/'chart.jpg')]
if a.variant!='original':
 style={**render_cards.DEFAULTS,**make_video.style_for(mode),**json.loads((WORK/(a.variant+'-style.json')).read_text())}
 style.update(center_y=.879,max_width=.94)
 fontpath,fontindex=render_cards._font(style)
 cues=json.loads((WORK/'reviewed-cues.json').read_text())
 duration=48.133333333/speed
 intervals=[];position=0
 Image.new('RGBA',(720,1280),(0,0,0,0)).save(renderdir/'blank.png')
 visible=[]
 for cue in cues:
  for begin,end in [quote,chart]:
   start=max(cue['start']/speed,begin);stop=min(cue['end']/speed,end)
   if stop>start: visible.append((start,stop,cue['text']))
 visible.sort()
 for i,(start,stop,text) in enumerate(visible):
  if start>position: intervals.append(('blank.png',start-position))
  card=f'card-{i:03d}.png'
  render_cards._card(text,720,1280,style,fontpath,fontindex).save(renderdir/card)
  intervals.append((card,stop-start));position=stop
 if position<duration: intervals.append(('blank.png',duration-position))
 lines=['ffconcat version 1.0']
 for name,seconds in intervals:
  lines += [f"file '{name}'",'option framerate 1000',f'duration {seconds:.9f}']
 lines += ["file 'blank.png'",'option framerate 1000','duration 1.000000',"file 'blank.png'",'option framerate 1000']
 concat=renderdir/'captions.ffconcat';concat.write_text('\n'.join(lines)+'\n')
 cmd += ['-f','concat','-safe','0','-i',str(concat)]
 filters += ['[3:v]settb=AVTB,setpts=PTS-STARTPTS[captions]','[titled][captions]overlay=0:0:format=auto:eof_action=repeat:shortest=1,format=yuv420p[v]']
else: filters += ['[titled]format=yuv420p[v]']
cmd += ['-filter_complex_threads','2','-filter_complex',';'.join(filters),'-map','[v]']
if a.sample_time is not None:
 cmd += ['-ss',str(a.sample_time/speed),'-frames:v','1','-an',str(dest)]
else:
 # Let the original video and audio streams reach EOF. A theoretical -t
 # limit can drop the last AAC packet after atempo on some FFmpeg versions.
 # All screenshot overlays repeat only their secondary input; the caption
 # input extends beyond the main video, so neither extends the main stream.
 cmd += ['-map','0:a:0','-c:v','libx264','-preset','fast','-crf','18','-threads','2','-pix_fmt','yuv420p','-fps_mode','passthrough','-enc_time_base:v','1:90000','-c:a','copy','-map_metadata','-1','-movflags','+faststart',str(dest)]
subprocess.run(cmd,check=True)
print(dest,flush=True)
