from pathlib import Path
import json
import subprocess
import sys
import time
import numpy as np
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1];JOB=ROOT/'outputs/video-08-revision-20261011';WORK=JOB/'work';OUT=JOB/'交付视频'
SETTINGS=json.loads((ROOT/'examples/video-08/edits/render-settings.json').read_text())
sys.path.insert(0,str(ROOT/'studio'))
from captions import read_srt

def probe(p):
 return json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(p)],stderr=subprocess.PIPE))
def audiohash(p):
 return subprocess.check_output(['ffmpeg','-v','error','-i',str(p),'-map','0:a:0','-c:a','copy','-f','hash','-hash','sha256','-']).decode().strip()
def frame(p,t):
 raw=subprocess.check_output(['ffmpeg','-v','error','-ss',str(t),'-i',str(p),'-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])
 return np.frombuffer(raw,np.uint8).reshape(1280,720,3)

source=WORK/'joined-source.mp4'
source_cues=read_srt(WORK/'reviewed-source.srt')
srcframe=frame(source,4.5)
specs=[('original',1.0,'01',source),('white',1.0,'02',JOB/'white-full/video.mp4'),('office',.96,'03',JOB/'full-office/video.mp4'),('plants',.88,'04',JOB/'full-plants/video.mp4'),('study',.93,'05',JOB/'full-study/video.mp4')]
checks=[];contact=Image.new('RGB',(216*6,407*5),'#eeeeee');draw=ImageDraw.Draw(contact)
for row,(name,speed,prefix,rawvideo) in enumerate(specs):
 deadline=time.monotonic()+900
 while True:
  try:
   p=next(OUT.glob(prefix+'*.mp4'));info=probe(p)
   break
  except (StopIteration,subprocess.CalledProcessError):
   if time.monotonic()>deadline: raise RuntimeError('Output did not finish: '+name)
   time.sleep(2)
 video=next(s for s in info['streams'] if s['codec_type']=='video');audio=next(s for s in info['streams'] if s['codec_type']=='audio')
 assert len(info['streams'])==2
 assert (video['width'],video['height'])==(720,1280)
 assert video['codec_name']=='h264' and video['pix_fmt']=='yuv420p' and audio['codec_name']=='aac'
 expected=SETTINGS['duration']/speed
 assert abs(float(video['duration'])-expected)<.12,(name,video['duration'],expected)
 assert abs(float(audio['duration'])-float(video['duration']))<.12
 assert abs(float(video.get('start_time',0)))<.002 and abs(float(audio.get('start_time',0)))<.002
 subprocess.run(['ffmpeg','-v','error','-nostdin','-xerror','-i',str(p),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True)
 assert audiohash(p)==audiohash(rawvideo),name+': evidence pass must preserve audio bitstream'
 if name!='original':
  folder=JOB/('white-full' if name=='white' else 'full-'+name)
  cues=read_srt(folder/'video.srt')
  assert len(cues)==len(source_cues)==32
  for s,c in zip(source_cues,cues):
   assert s['text']==c['text']
   assert abs(c['start']-s['start']/speed)<.002
   assert abs(c['end']-s['end']/speed)<.002
 rendered=frame(p,4.5/speed)
 region=(slice(280,700),slice(170,550))
 originalerr=float(np.abs(rendered[region].astype(float)-srcframe[region].astype(float)).mean())
 mirrorerr=float(np.abs(rendered[region].astype(float)-srcframe[:,::-1][region].astype(float)).mean())
 if speed!=1: assert mirrorerr<originalerr*.65,(name,mirrorerr,originalerr)
 else: assert originalerr<mirrorerr*.65,(name,mirrorerr,originalerr)
 # The lower panel must leave the entire face visible during every evidence range.
 for t in [6.,15.,23.]:
  final=frame(p,t/speed);raw=frame(rawvideo,t/speed)
  face=(slice(110,740),slice(120,600))
  assert float(np.abs(final[face].astype(float)-raw[face].astype(float)).mean())<6,name+': evidence must preserve the face'
 for col,t in enumerate([4.5,6.,15.,23.,33.,43.5]):
  f=WORK/f'final-{name}-{t}.jpg';im=Image.fromarray(frame(p,t/speed));im.save(f,quality=92)
  im.thumbnail((216,384));x=col*216;y=row*407;contact.paste(im,(x,y));draw.text((x+4,y+388),f'{name} | {t/speed:.2f}s',fill='black')
 checks.append(dict(file=p.name,duration=float(info['format']['duration']),speed=speed,width=720,height=1280,audio_duration=float(audio['duration']),decode_passed=True,audio_bitstream_preserved_after_evidence=True,mirror_verified=speed!=1,subtitle_cues=32 if name!='original' else 0,facial_region_error=dict(unmirrored=originalerr,mirrored=mirrorerr),bytes=p.stat().st_size))
 print(name,round(float(info['format']['duration']),3),'seconds: decode, audio, timing and orientation passed',flush=True)
contact.save(WORK/'final-contact.jpg',quality=92)
report=dict(status='completed',output_count=5,outputs=checks,visual_review='Technical checks complete; local revised previews inspected before Actions',evidence_source_times=dict(quote=SETTINGS['quote_intervals'],chart=SETTINGS['chart_intervals']),removed_silence_seconds=SETTINGS['removed_seconds'],evidence_layout='below-mouth captions and face retained; lower panel only')
(OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print('Technical verification complete',flush=True)
