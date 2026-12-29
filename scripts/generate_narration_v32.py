#!/usr/bin/env python3
"""Generate original Kokoro preset takes and place them on the V3.2 timeline."""
import argparse
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT/'docs/design/transfusion-film-v3.2-narration-script.md'
RATE = 24000


def lines():
    rows = []
    for line in SCRIPT.read_text(encoding='utf-8').splitlines():
        m = re.match(r'\| (\d+\.\d+)–(\d+\.\d+) \| (.*?) \|', line)
        if m and '[No speech]' not in m[3]:
            rows.append((float(m[1]), float(m[2]), m[3]))
    return rows


def main():
    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro
    p = argparse.ArgumentParser()
    p.add_argument('--model', type=Path, required=True)
    p.add_argument('--voices', type=Path, required=True)
    p.add_argument('--voice', default='am_michael')
    p.add_argument('--speed', type=float, default=1.0)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    model = Kokoro(str(args.model),str(args.voices))
    timeline = np.zeros(round(41.25*RATE), dtype=np.float32)
    report = []
    for i,(start,end,text) in enumerate(lines()):
        lang = 'en-gb' if args.voice.startswith(('bm_', 'bf_')) else 'en-us'
        audio, rate = model.create(text, voice=args.voice, speed=args.speed, lang=lang)
        if rate != RATE:
            raise ValueError(f'Unexpected sample rate {rate}')
        # Preserve the generated speech rate. Report overruns for editorial review.
        audio = np.asarray(audio,dtype=np.float32)
        sf.write(args.out/f'{i:02d}.wav',audio,rate,subtype='PCM_24')
        first = round(start*rate)
        last = min(len(timeline),first+len(audio))
        timeline[first:last] += audio[:last-first]
        report.append(dict(line=i,text=text,start=start,target_end=end,
                           actual_end=round(start+len(audio)/rate,3),
                           overrun=round(max(0,start+len(audio)/rate-end),3)))
    sf.write(args.out/'timeline.wav',timeline,rate,subtype='PCM_24')
    (args.out/'take.json').write_text(json.dumps(dict(voice=args.voice,speed=args.speed,
                                      lines=report),indent=2),encoding='utf-8')


if __name__ == '__main__':
    main()
