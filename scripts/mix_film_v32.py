#!/usr/bin/env python3
"""Mix a supplied, human-edited, timeline-aligned voice WAV with V3.2 stems."""
import argparse
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'docs/assets/audio'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--aligned-human-voice', type=Path, required=True,
                   help='Approved human recording edited to the 0–41.25 s picture timeline')
    p.add_argument('--release-confirmed', action='store_true', required=True)
    p.add_argument('--voice-gain', type=float, default=0,
                   help='Dialogue trim in dB after listening')
    p.add_argument('--output', type=Path, required=True,
                   help='New review WAV path; select level and EQ after listening')
    a = p.parse_args()
    if not a.aligned_human_voice.is_file() or a.output.exists():
        p.error('Provide an existing voice file and a new output path')
    # Center mono dialogue. Gentle filtering and compression are starting values.
    graph = (f'[0:a]highpass=f=75,lowpass=f=16000,'
             f'acompressor=threshold=0.16:ratio=2:attack=15:release=120,'
             f'deesser=i=0.15,volume={a.voice_gain}dB,pan=stereo|c0=c0|c1=c0[vo];'
             '[vo][1:a][2:a][3:a]amix=inputs=4:normalize=0:duration=longest,'
             'alimiter=limit=0.89:level=false:latency=true[mix]')
    subprocess.run(['ffmpeg','-v','error','-n','-i',str(a.aligned_human_voice),
                    '-i',str(OUT/'v3.2-music-final.wav'),'-i',str(OUT/'v3.2-sound-effects-final.wav'),
                    '-i',str(OUT/'v3.2-ambience-final.wav'),'-filter_complex',graph,
                    '-map','[mix]','-t','41.25','-ar','48000','-ac','2',
                    '-c:a','pcm_s24le',str(a.output)],check=True)
    print('Review the mix for clipping, intelligibility, timing and loudness before export.')


if __name__ == '__main__':
    main()
