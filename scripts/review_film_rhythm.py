#!/usr/bin/env python3
"""Measure decoded energy and onset candidates in memory. Never writes reference audio."""
from array import array
import argparse
import json
import math
import subprocess
import sys


def measure(path):
    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                                   '-ac', '1', '-ar', '8000', '-f', 'f32le', '-'])
    samples = array('f')
    samples.frombytes(raw)
    if sys.byteorder != 'little':
        samples.byteswap()
    energy = [math.sqrt(sum(x*x for x in samples[i:i+80])/80)
              for i in range(0, len(samples)-79, 80)]
    # Broadband log-energy differences provide onset candidates at 10 ms resolution.
    flux = [0.] + [max(0., math.log(1+1000*energy[i])-math.log(1+1000*energy[i-1]))
                   for i in range(1, len(energy))]
    mean = sum(flux)/len(flux)
    peaks = [i for i in range(2, len(flux)-2)
             if flux[i] > max(mean*3, .12) and flux[i] == max(flux[i-2:i+3])]
    scores = []
    for bpm in range(70, 181):
        lag = round(6000/bpm)
        scores.append((sum(flux[i]*flux[i-lag] for i in range(lag, len(flux))), bpm))
    return dict(seconds=round(len(samples)/8000, 3),
                peak_rms_db=round(20*math.log10(max(energy)), 2),
                onset_candidates=len(peaks),
                tempo_lag_candidates=[b for _,b in sorted(scores, reverse=True)[:5]],
                first_onsets_seconds=[round(i*.01, 2) for i in peaks[:32]],
                rms_db_per_second=[round(20*math.log10(max(1e-8, math.sqrt(
                    sum(v*v for v in energy[i:i+100])/len(energy[i:i+100])))), 2)
                    for i in range(0, len(energy), 100)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media')
    args = parser.parse_args()
    print(json.dumps(measure(args.media), indent=2))
