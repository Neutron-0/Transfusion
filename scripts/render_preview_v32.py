#!/usr/bin/env python3
"""Render the labeled instrumental preview from the approved V3.1 picture."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT/'docs/assets'
if __name__ == '__main__':
    subprocess.run([
        'ffmpeg','-y','-v','error','-i',str(ASSETS/'transfusion-intro-v3.1.mp4'),
        '-i',str(ASSETS/'audio/v3.2-instrumental-premix.wav'),
        '-map','0:v:0','-map','1:a:0','-vf',
        "drawtext=text='PRE-NARRATION PREVIEW':fontsize=22:fontcolor=white:"
        "box=1:boxcolor=black@0.65:boxborderw=10:x=32:y=1020:enable='lt(t,2.5)'",
        '-c:v','libx264','-preset','fast','-threads','6','-crf','20','-pix_fmt','yuv420p',
        '-c:a','aac','-b:a','256k','-ar','48000','-ac','2','-t','41.25',
        '-movflags','+faststart','-metadata','title=Transfusion V3.2 pre-narration preview',
        str(ASSETS/'transfusion-intro-v3.2-pre-narration.mp4')
    ],check=True)
