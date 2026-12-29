#!/usr/bin/env python3
"""Render the original V3.1 score and effects from the shared picture timeline."""
from array import array
import json
import math
from pathlib import Path
import random

import film_score_v2 as synth
from film_score_v3 import N, RATE, BEAT, impact, pluck

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'docs/assets'


def rise(level, seed):
    rng = random.Random(seed)
    state = 0.

    def sample(t, d):
        nonlocal state
        state = .92 * state + .08 * rng.uniform(-1, 1)
        q = t / d
        env = math.sin(math.pi * q) ** 2
        phase = math.tau * (125*t + 280*t*t/max(d, .01))
        return level * env * (state + .25*math.sin(phase))
    return sample


def tick(level):
    def sample(t, d):
        p = math.tau * (920*t + 38*(1-math.exp(-90*t))/90)
        env = min(1, t/.0015) * math.exp(-35*t) * min(1, max(0, (d-t)/.02))
        return level * env * (math.sin(p) + .3*math.sin(1.51*p))
    return sample


def main():
    timeline = json.loads((ROOT / 'docs/film/sync-v31.json').read_text(encoding='utf-8'))
    out = ASSETS / 'film-audio-v31'
    out.mkdir(parents=True, exist_ok=True)
    music, fx = synth.bus(), synth.bus()
    for i, e in enumerate(timeline['events']):
        kind, n, v = e['kind'], e['note'], e['level']
        voices = {
            'bed': lambda: synth.bed(n, v), 'kick': lambda: synth.kick(v),
            'bass': lambda: synth.bass(n, v), 'snare': lambda: synth.snare(v, 4000+i),
            'hat': lambda: synth.hat(v, 4000+i), 'pluck': lambda: pluck(n, v),
            'impact': lambda: impact(v), 'rise': lambda: rise(v, 7000+i),
            'tick': lambda: tick(v), 'tone': lambda: pluck(n, v),
        }
        target = fx if e['label'] else music
        synth.add(target, e['beat']*BEAT, e['duration']*BEAT, e['pan'], voices[kind]())
    synth.space(music)
    synth.space(fx)
    raw = tuple(array('f', (a+b for a,b in zip(music[ch], fx[ch]))) for ch in (0, 1))
    peak = max(max(abs(v) for v in ch) for ch in raw)
    threshold, release, env = peak*.28, math.exp(-1/(RATE*.075)), 0.
    for i in range(N):
        env = max(abs(raw[0][i]), abs(raw[1][i]), env*release)
        gain = (threshold+(env-threshold)/4)/env if env > threshold else 1.
        gain *= min(1., (N-i)/(RATE*.30))
        for ch in (0, 1):
            music[ch][i] *= gain
            fx[ch][i] *= gain
            raw[ch][i] *= gain
    peak = max(max(abs(v) for v in ch) for ch in raw)
    gain = .67/peak
    synth.write(out/'music.wav', music, gain)
    synth.write(out/'effects.wav', fx, gain)
    synth.write(ASSETS/'transfusion-intro-v3.1-soundtrack.wav', raw, gain)
    print('V3.1 original score and synchronized effects rendered at 48 kHz stereo')


if __name__ == '__main__':
    main()
