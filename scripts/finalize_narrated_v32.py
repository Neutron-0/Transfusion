#!/usr/bin/env python3
"""Assemble the committed generated takes, master the mix and mux clean picture."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import wave
import sys

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT/'docs/assets'
OUT = ASSETS/'audio'
CLIPS = OUT/'v3.2-voice-clips'


def ff(*args):
    return subprocess.run(['ffmpeg','-hide_banner','-y',*map(str,args)],
                          capture_output=True,check=True)


def main():
    take = json.loads((CLIPS/'take.json').read_text(encoding='utf-8'))
    rate = 24000
    data = bytearray(round(41.25*rate)*3)
    previous = 0
    for row in take['lines']:
        with wave.open(str(CLIPS/f"{row['line']:02d}.wav")) as f:
            if (f.getnchannels(),f.getsampwidth(),f.getframerate()) != (1,3,rate):
                raise ValueError('Unexpected clip format')
            clip = f.readframes(f.getnframes())
        start = round(row['start']*rate)*3
        if start < previous or start+len(clip) > len(data):
            raise ValueError('Overlapping or out-of-range dialogue')
        data[start:start+len(clip)] = clip
        previous = start+len(clip)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        raw = tmp/'raw.wav'
        with wave.open(str(raw),'wb') as f:
            f.setparams((1,3,rate,0,'NONE','not compressed'))
            f.writeframes(data)
        voice = OUT/'v3.2-narration.wav'
        ff('-i',raw,'-af','highpass=f=75,lowpass=f=16000,'
           'acompressor=threshold=0.16:ratio=2:attack=15:release=120,'
           'deesser=i=0.15,volume=7dB','-ar','48000','-c:a','pcm_s24le',voice)
        mix = tmp/'mix.wav'
        subprocess.run([sys.executable,str(ROOT/'scripts/mix_film_v32.py'),
                        '--aligned-voice',str(voice),'--generated-preset',
                        '--processed','--output',str(mix)],check=True)
        # The mixer accepts an aligned mono voice. This project uses a generated
        # preset, documented in the provenance file, with no performer release.
        result = ff('-i',mix,'-af','loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json',
                    '-f','null','-').stderr.decode(errors='replace')
        stats = json.loads(re.search(r'\{\s*"input_i".*?\}',result,re.S).group())
        filt = ('loudnorm=I=-14:TP=-1.5:LRA=11:linear=true:'
                f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
                f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
                f"offset={stats['target_offset']}")
        master = OUT/'v3.2-final-mix.wav'
        ff('-i',mix,'-af',filt,'-ar','48000','-ac','2','-c:a','pcm_s24le',master)
        ff('-i',ASSETS/'transfusion-intro-v3.1.mp4','-i',master,
           '-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','256k',
           '-ar','48000','-ac','2','-t','41.25','-movflags','+faststart',
           ASSETS/'transfusion-intro-v3.2.mp4')
    for suffix in ('.webp','-poster.png','-thumbnail.png'):
        shutil.copyfile(ASSETS/f'transfusion-intro-v3.1{suffix}',
                        ASSETS/f'transfusion-intro-v3.2{suffix}')


if __name__ == '__main__':
    main()
