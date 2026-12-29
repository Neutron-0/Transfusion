#!/usr/bin/env python3
"""Measure pre-narration stems and decoded preview without claiming listening QA."""
from array import array
import json
import math
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'docs/assets/audio'
RATE = 48000


def run(*args):
    return subprocess.run(['ffmpeg','-hide_banner',*map(str,args)], capture_output=True, check=True)


def pcm(path, filters=None, channels=2):
    args = ['-v','error','-i',path,'-map','0:a:0']
    if filters:
        args += ['-af',filters]
    raw = run(*args,'-ar',RATE,'-ac',channels,'-f','f32le','-').stdout
    a = array('f')
    a.frombytes(raw)
    if sys.byteorder != 'little':
        a.byteswap()
    return a


def db(x):
    return round(20*math.log10(max(x,1e-12)),2)


def measure(path):
    a = pcm(path)
    l, r = a[::2], a[1::2]
    ll, rr = sum(x*x for x in l), sum(x*x for x in r)
    cross = sum(x*y for x,y in zip(l,r))
    log = run('-i',path,'-af','ebur128=peak=true,silencedetect=noise=-45dB:d=0.3',
              '-f','null','-').stderr.decode(errors='replace')
    summary = log.rsplit('Summary:',1)[-1]
    def field(pattern):
        return float(re.search(pattern,summary).group(1))
    bands = {}
    for name, filt in [('low','lowpass=f=150'),('mid','highpass=f=150,lowpass=f=2000'),
                       ('high','highpass=f=2000')]:
        b = pcm(path,filt,1)
        bands[name] = db(math.sqrt(sum(x*x for x in b)/len(b)))
    return dict(seconds=round(len(l)/RATE,4),sample_peak_db=db(max(map(abs,a))),
                rms_db=[db(math.sqrt(ll/len(l))),db(math.sqrt(rr/len(r)))],
                stereo_correlation=round(cross/math.sqrt(max(ll*rr,1e-30)),5),
                integrated_lufs=field(r'I:\s*(-?[\d.]+) LUFS'),
                lra=field(r'LRA:\s*([\d.]+) LU'),
                true_peak_db=field(r'Peak:\s*(-?[\d.]+) dBFS'),
                silence_starts=re.findall(r'silence_start: ([\d.]+)',log),
                band_rms_db=bands)


if __name__ == '__main__':
    paths = [OUT/f'v3.2-{n}.wav' for n in
             ('music-final','sound-effects-final','ambience-final','instrumental-premix')]
    paths.append(ROOT/'docs/assets/transfusion-intro-v3.2-pre-narration.mp4')
    report = {p.name:measure(p) for p in paths}
    (ROOT/'docs/design/review/transfusion-v3.2-pre-narration-audio.json').write_text(
        json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))
