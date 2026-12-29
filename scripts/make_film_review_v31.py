#!/usr/bin/env python3
"""Generate review images from the final V3.1 export."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FILM = ROOT/'docs/assets/transfusion-intro-v3.1.mp4'
OUT = ROOT/'docs/design/review'


def run(*args):
    subprocess.run(['ffmpeg', '-y', '-v', 'error', *map(str, args)], check=True)


def main():
    data = json.loads((ROOT/'docs/film/sync-v31.json').read_text(encoding='utf-8'))
    run('-i', FILM, '-vf', 'fps=2,scale=240:135,tile=8x11', '-frames:v', 1,
        OUT/'transfusion-v31-frames.png')
    # Six frames around each boundary, ordered left to right. One row per edit.
    boundaries = [s['at'] for s in data['shots'][1:]]
    frames = [round(b*60/data['bpm']*24)+d for b in boundaries for d in (-5,-2,0,2,5,8)]
    selection = "+".join(f'eq(n\\,{n})' for n in frames)
    run('-i', FILM, '-vf', f"select='{selection}',scale=240:135,tile=6x{len(boundaries)}",
        '-frames:v', 1, OUT/'transfusion-v31-joins.png')
    with TemporaryDirectory() as tmp:
        wav = Path(tmp)/'decoded.wav'
        run('-i', FILM, '-map', '0:a:0', '-c:a', 'pcm_s24le', wav)
        run('-i', wav, '-filter_complex', 'aformat=channel_layouts=mono,showwavespic=s=1200x220:colors=0xff514b',
            '-frames:v', 1, OUT/'transfusion-v31-waveform.png')
        run('-i', wav, '-lavfi', 'showspectrumpic=s=1200x320:legend=1:scale=log:color=fire',
            '-frames:v', 1, OUT/'transfusion-v31-spectrum.png')


if __name__ == '__main__':
    main()
