#!/usr/bin/env python3
"""Publish the selected generated take's actual timing."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
take = json.loads((ROOT/'docs/assets/audio/v3.2-voice-clips/take.json').read_text(encoding='utf-8'))
roles = ['Opening impact and tonal answer','Source trace rise','Translation scan and tick',
         'Generated expression tone','Execution impact and test tick','Comparison entry rise',
         'Failure impact and descending tones','Reduction probe ticks','Reduced probe tick',
         'Repair rise, impact and result','Verification rise and tone']
rows = ['# V3.2 final audio cue sheet', '',
        'Times follow the selected generated take. The score retains the 128 BPM clock. '
        'Speech windows drive smooth music attenuation and a dialogue sidechain. '
        'Effects and ambience retain independent stereo stems.', '',
        '| Speech start–end | Spoken text | Performance / picture | Audio |',
        '| --- | --- | --- | --- |']
for row, role in zip(take['lines'],roles):
    rows.append(f"| {row['start']:.3f}–{row['actual_end']:.3f} | {row['text']} | "
                f"Scene {row['line']+1}, measured delivery | {role} |")
rows += ['', 'Gaps between the listed windows are intentional. The final line ends '
         'at 37.827 s. The identity stays speech-free. The title rise starts at '
         '38.278 s, title at 38.438 s and resolution at 39.375 s.', '',
         'The [instrumental cue sheet](transfusion-film-v3.2-audio-cue-sheet.md) '
         'lists effect durations and ambience events. The '
         '[score source](../../scripts/film_audio_v32.py) defines individual cues. '
         'The final mix adds a gentle voice-keyed music compressor.', '']
(ROOT/'docs/design/transfusion-film-v3.2-final-audio-cue-sheet.md').write_text(
    '\n'.join(rows),encoding='utf-8')
