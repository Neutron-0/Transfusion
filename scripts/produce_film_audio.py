#!/usr/bin/env python3
"""Synthesize the original Transfusion score and effects. No external samples."""
from array import array
import math
from pathlib import Path
import random
import wave

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/assets/film-audio"
RATE, SECONDS = 48000, 48
N = RATE * SECONDS
TAU = 2 * math.pi


def stereo():
    return array("f", [0]) * N, array("f", [0]) * N


def add(bus, start, duration, pan, voice):
    first = int(start * RATE)
    count = min(int(duration * RATE), N - first)
    left, right = math.sqrt((1-pan)/2), math.sqrt((1+pan)/2)
    for i in range(max(0, count)):
        value = voice(i / RATE, duration)
        bus[0][first+i] += value * left
        bus[1][first+i] += value * right


def tone(note, level, attack=.02, decay=2.0, partial=.18):
    f = 440 * 2 ** ((note-69)/12)
    def voice(t, dur):
        env = min(1, t/attack) * min(1, max(0, (dur-t)/.16)) * math.exp(-decay*t)
        return level * env * (math.sin(TAU*f*t) + partial*math.sin(TAU*f*2*t)
                              + .06*math.sin(TAU*f*3*t))
    return voice


def tick(level, seed):
    rng = random.Random(seed)
    def voice(t, dur):
        return level * math.exp(-t*85) * min(1, t*1800) * (
            .55 * (rng.random()*2-1) + .45*math.sin(TAU*1750*t))
    return voice


def sweep(t, dur):
    env = math.sin(math.pi*t/dur)**2
    return .035*env*math.sin(TAU*(180*t + 120*t*t))


def write(path, bus, gain):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        for offset in range(0, N, 4096):
            pcm = array("h")
            for i in range(offset, min(N, offset+4096)):
                for channel in bus:
                    pcm.append(round(max(-1, min(1, channel[i]*gain))*32767))
            if __import__("sys").byteorder != "little":
                pcm.byteswap()
            f.writeframesraw(pcm.tobytes())


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    music, effects = stereo(), stereo()
    # A four-note cell, displaced over the edit. The pulse enters with translation.
    cell = (50, 57, 60, 64)
    for start, note in [(0, 50), (1.8, 57), (3.4, 60), (5, 64)]:
        add(music, start, 2.2, -.15, tone(note, .055, .3, 1.1, .12))
    for i in range(38):
        t = 6 + i * .5
        if t >= 25:
            break
        add(music, t, .43, (-.35, .25)[i % 2], tone(cell[i % 4], .075, .012, 5))
        if i % 4 == 0:
            add(music, t, 1.7, 0, tone(38, .065, .07, 1.8, .12))
    # Narrow the harmony at failure, then leave space for the counterexample.
    for t, note in [(22, 61), (23, 60), (24.5, 56), (26, 55), (27.5, 54)]:
        add(music, t, 1.4, .1, tone(note, .065, .03, 2.2))
    add(music, 30, 3.0, 0, tone(38, .035, .5, .8))
    for i, note in enumerate((50, 57, 62, 66, 57, 62, 66, 69)):
        add(music, 35+i*.75, 1.5, (-.25, .25)[i % 2], tone(note, .07, .025, 2.6))
    for t, note in [(42, 50), (42.6, 57), (43.2, 62), (44.2, 66), (45, 62)]:
        add(music, t, min(2.7, 47.9-t), 0, tone(note, .075, .08, 1.7))
    for i, t in enumerate((6.2, 8.1, 9.3, 14.2, 17.0, 18.2, 19.4, 20.6, 22.4, 25.1, 35.3, 39.1)):
        add(effects, t, .09, (-.25, .25)[i % 2], tick(.045, 900+i))
    for t in (6, 14, 35, 42):
        add(effects, t, .65, 0, sweep)
    add(effects, 22.05, .32, 0, tone(38, .075, .012, 12, .32))
    add(effects, 42.1, .45, 0, tick(.035, 402))
    peak = max(abs(a+b) for ca, cb in zip(music, effects) for a, b in zip(ca, cb))
    gain = min(6, .72 / peak)
    mixed = tuple(array("f", (a+b for a, b in zip(ca, cb))) for ca, cb in zip(music, effects))
    for name, bus in (("music", music), ("effects", effects), ("mix", mixed)):
        write(OUT / f"{name}.wav", bus, gain)
    print(f"48 s / 48 kHz stereo; pre-encode sample peak {20*math.log10(peak*gain):.2f} dBFS")


if __name__ == "__main__":
    main()
