#!/usr/bin/env python3
"""Render narration-aware original stems. Human VO is deliberately absent."""
from array import array
import json
import math
from pathlib import Path
import random
import wave
import sys

import film_score_v2 as synth
from film_score_v3 import N, RATE, BEAT, impact, pluck
from film_score_v31 import rise, tick

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'docs/assets/audio'
WINDOWS = [(0.35,3.35),(4.05,7.10),(7.85,10.70),(11.65,14.25),
           (15.35,18.15),(18.95,21.85),(22.85,25.00),(25.65,28.80),
           (29.35,31.35),(32.20,35.05),(35.95,37.95)]


def speech_envelope(t):
    # Smooth anticipation and release keep the bed continuous.
    value = 0.
    for start, end in WINDOWS:
        a = max(0., min(1., (t-start+.22)/.22, (end+.48-t)/.48))
        value = max(value, a*a*(3-2*a))
    return value


def air(seed):
    rng = random.Random(seed)
    state = 0.
    def sample(t, d):
        nonlocal state
        state = .997*state + .003*rng.uniform(-1, 1)
        return .10*state*math.sin(math.pi*t/d)**2
    return sample


def cue_texture(kind, seed):
    """Original short sound-design voices with distinct envelopes."""
    rng = random.Random(seed)
    state = 0.
    def sample(t, d):
        nonlocal state
        state = .84*state + .16*rng.uniform(-1, 1)
        q = t/d
        if kind == 'scan':
            phase = math.tau*(280*t+600*t*t)
            env = math.sin(math.pi*q)**2
        elif kind == 'probe':
            phase = math.tau*720*t
            env = min(1,t/.003)*math.exp(-18*t)*min(1,(d-t)/.03)
        else:
            phase = math.tau*(180*t-65*t*t/max(d,.01))
            env = min(1,t/.008)*math.exp(-5*t)*min(1,(d-t)/.06)
        return .10*env*(.45*math.sin(phase)+state)
    return sample


def save_cue(path, voice, duration, pan):
    samples = array('h')
    left, right = math.sqrt((1-pan)/2), math.sqrt((1+pan)/2)
    for i in range(round(duration*RATE)):
        v = voice(i/RATE, duration)
        samples.extend((round(v*left*32767), round(v*right*32767)))
    if sys.byteorder != 'little':
        samples.byteswap()
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
        f.writeframes(samples.tobytes())


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    timeline = json.loads((ROOT/'docs/film/sync-v31.json').read_text(encoding='utf-8'))
    music, effects, ambience = synth.bus(), synth.bus(), synth.bus()
    for i, e in enumerate(timeline['events']):
        k, n, v = e['kind'], e['note'], e['level']
        t = e['beat']*BEAT
        under = speech_envelope(t)
        # Thin upper-register melody and percussion during spoken phrases.
        if not e['label'] and k == 'pluck' and under > .5:
            if i % 3 != 0:
                continue
            n -= 12
        v *= (1-.35*under) if not e['label'] else (1-.30*under)
        voices = {'bed': lambda: synth.bed(n,v), 'kick': lambda: synth.kick(v),
                  'bass': lambda: synth.bass(n,v), 'snare': lambda: synth.snare(v,4000+i),
                  'hat': lambda: synth.hat(v,4000+i), 'pluck': lambda: pluck(n,v),
                  'impact': lambda: impact(v), 'rise': lambda: rise(v,7000+i),
                  'tick': lambda: tick(v), 'tone': lambda: pluck(n,v)}
        synth.add(effects if e['label'] else music,t,e['duration']*BEAT,e['pan'],voices[k]())
    # A sustained answering phrase emerges in the final speech gap.
    for b, n in [(79, 57),(80.5, 62),(82, 69),(84, 62)]:
        synth.add(music,b*BEAT,1.0,0,pluck(n,.055))
    # A slower answering melody creates distinct phrases across the acts.
    # Keep the middle register clear while speech is expected.
    for b, n, length in [(3.5, 57, 1.1),(12, 62, 1.4),(22.5, 65, .8),
                         (27, 64, 1.5),(38, 57, .9),(46, 60, .7),
                         (50, 58, 1.2),(58, 55, 1.2),(66, 60, .7),
                         (72, 65, .8),(76, 69, 1.4)]:
        level = .05*(1-.45*speech_envelope(b*BEAT))
        synth.add(music,b*BEAT,length*BEAT,-.18,pluck(n,level))
    library = OUT/'v3.2-cue-library'
    library.mkdir(exist_ok=True)
    for i, (t, kind, dur, pan) in enumerate([
        (3.61,'scan',.14,-.3),(7.30,'scan',.20,.3),
        (10.55,'probe',.12,.2),(16.17,'probe',.12,0),
        (22.50,'fall',.45,-.15),(25.31,'probe',.14,-.2),
        (29.06,'probe',.12,.2),(31.74,'scan',.13,.3),
        (35.45,'scan',.18,-.2),(38.28,'scan',.16,0)]):
        name = f'{i:02d}-{kind}.wav'
        save_cue(library/name, cue_texture(kind, 810+i), dur, pan)
        synth.add(effects,t,dur,pan,cue_texture(kind,810+i))
    for i, t in enumerate((0, 7.5, 18.75, 22.5, 25.3, 31.875, 38.4)):
        synth.add(ambience,t, min(4.5,41.25-t),(-.35,.35)[i%2],air(320+i))
    for bus in (music,effects,ambience):
        synth.space(bus)
    # Sample-level smooth automation also controls sustained notes and tails.
    for i in range(N):
        duck = speech_envelope(i/RATE)
        for ch in (0,1):
            music[ch][i] *= .78*(1-.28*duck)
            effects[ch][i] *= .70
            ambience[ch][i] *= .65
            fade = min(1.,(N-i)/(RATE*.3))
            for bus in (music,effects,ambience):
                bus[ch][i] *= fade
    # Fixed shared gain preserves stem balance. Final dialogue mix needs a new pass.
    raw = tuple(array('f',(a+b+c for a,b,c in zip(music[ch],effects[ch],ambience[ch])))
                for ch in (0,1))
    gain = .60/max(abs(x) for ch in raw for x in ch)
    for name, bus in [('music',music),('sound-effects',effects),('ambience',ambience),
                      ('instrumental-premix',raw)]:
        suffix = '' if name == 'instrumental-premix' else '-final'
        synth.write(OUT/f'v3.2-{name}{suffix}.wav',bus,gain)
    print('V3.2 stems rendered. No narration or final mix has been fabricated.')


if __name__ == '__main__':
    main()
