#!/usr/bin/env python3
"""Original V3 score and effects, synthesized from source at 48 kHz."""
from array import array
import math
from pathlib import Path
import random

import film_score_v2 as synth

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"
RATE = 48000
BEAT = 60 / 128
SECONDS = 88 * BEAT
N = round(RATE * SECONDS)
TAU = math.tau
synth.N = N


def pluck(note, level):
    """A struck, inharmonic voice with a short resonant tail."""
    f = synth.hz(note)

    def sample(t, d):
        env = min(1, t / .004) * math.exp(-6.8 * t) * min(1, max(0, (d-t)/.05))
        return level * env * (math.sin(TAU*f*t) + .42*math.sin(TAU*f*2*t)
                              + .20*math.sin(TAU*f*3.01*t) + .10*math.sin(TAU*f*5.03*t))
    return sample


def impact(level):
    rng = random.Random(315)
    state = 0.

    def sample(t, d):
        nonlocal state
        state = .93*state + .07*rng.uniform(-1, 1)
        phase = TAU*(37*t + 65*(1-math.exp(-12*t))/12)
        env = min(1, t/.003)*math.exp(-4.8*t)*min(1, max(0, (d-t)/.12))
        return level*env*(math.sin(phase) + .25*math.sin(2*phase) + .6*state)
    return sample


def main():
    out = ASSETS / "film-audio-v3"
    out.mkdir(parents=True, exist_ok=True)
    music, fx = synth.bus(), synth.bus()

    def hit(bus, beat, duration, pan, voice):
        synth.add(bus, beat*BEAT, duration*BEAT, pan, voice)

    # A two-bar phrase, with the 3+3+2 eighth-note accent cycle varied
    # against the melody. The descending answer is original to this score.
    melody = (62, 69, 65, 64, 62, 57, 60, 65)
    roots = (38, 34, 38, 31, 38, 33, 34, 38, 38, 31, 38)
    for bar in range(22):
        start = bar*4
        root = roots[bar//2]
        quiet = 48 <= start < 64
        build = 64 <= start < 68
        ending = start >= 80
        chord = (root+12, root+19, root+24 if bar%2 == 0 else root+22)
        for j, note in enumerate(chord):
            hit(music, start, 4.2, (-.65, 0, .65)[j], synth.bed(note, .025 if quiet else .033))
        if ending:
            continue
        kicks = (0, 1.5, 3) if bar%2 == 0 else (0, 1, 2.5, 3.5)
        for pos in kicks:
            if quiet and pos != 0:
                continue
            hit(music, start+pos, .75, 0, synth.kick(.24 if pos == 0 else .18))
        for pos in ((0, 1.5, 3) if bar%2 == 0 else (0, 2, 3.5)):
            if quiet and pos != 0:
                continue
            hit(music, start+pos+.05, 1.1, 0, synth.bass(root, .17))
        if not quiet:
            for pos in (1, 3):
                hit(music, start+pos, .65, .08, synth.snare(.16, 4100+bar*4+pos))
        subdivisions = (0, .75, 1.5, 2, 2.75, 3.5) if not quiet else (0, 2.5)
        if build:
            subdivisions = tuple(i/4 for i in range(16))
        for j, pos in enumerate(subdivisions):
            hit(music, start+pos, .24, (-.55, .55)[j%2],
                synth.hat(.044 if not quiet else .024, 5000+bar*20+j))
        for j, pos in enumerate((0, 1.5, 3) if bar%2 == 0 else (.5, 2, 3.5)):
            if quiet and j > 0:
                continue
            n = melody[(bar*3+j) % len(melody)] + (12 if 24 <= start < 40 else 0)
            hit(music, start+pos, .85, (-.42, .42)[j%2], pluck(n, .11))

    for j, beat in enumerate((0, 8, 16, 24, 32, 40, 48, 54, 62, 68, 76, 82, 84)):
        level = .21 if beat in (0, 48, 68, 84) else .11
        hit(fx, beat, 1.5, 0, impact(level))
        if beat in (16, 32, 40, 68, 82):
            hit(fx, beat+.04, .48, .2, synth.snare(.07, 6000+j))
    for j, beat in enumerate((15, 23, 31, 39, 47, 61, 67, 75, 81)):
        hit(fx, beat, 1.0, (-.35, .35)[j%2], synth.sweep(.20, 7000+j))
    # The failed comparison falls by semitone; the repair answers upward.
    for beat, note in ((48, 58), (48.5, 57), (49, 55), (68, 62), (68.75, 65),
                       (69.5, 69), (82, 69), (84, 62)):
        hit(fx, beat, 1.8, .12, pluck(note, .15))
    synth.space(music)
    synth.space(fx)

    raw = tuple(array("f", (a+b for a, b in zip(music[ch], fx[ch]))) for ch in (0, 1))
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
    gain = .76/peak
    synth.write(out/"music.wav", music, gain)
    synth.write(out/"effects.wav", fx, gain)
    synth.write(ASSETS/"transfusion-intro-v3-soundtrack.wav", raw, gain)
    print(f"V3 score: {SECONDS:.2f}s, 128 BPM, 48 kHz stereo")


if __name__ == "__main__":
    main()
