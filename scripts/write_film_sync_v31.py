#!/usr/bin/env python3
"""Publish a human-readable cue sheet from the same data used by the renderer."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
data = json.loads((ROOT/'docs/film/sync-v31.json').read_text(encoding='utf-8'))
unit = 60/data['bpm']
lines = ['# V3.1 synchronization map', '',
         'The authoritative beat positions live in [sync-v31.json](../film/sync-v31.json). '
         'Beat 0 is the first frame. One beat is 0.46875 s at 128 BPM. '
         'Regenerate with python scripts/film_timeline_v31.py followed by '
         'python scripts/write_film_sync_v31.py. Frame placement rounds to 24 fps.', '',
         '## Scene boundaries', '',
         '| Beat | Seconds | Edit | Window in seconds | Camera |',
         '| ---: | ---: | --- | --- | --- |']
for shot in data['shots']:
    at = shot['at']
    window = f"{(at-shot['lead'])*unit:.3f}–{(at+shot['tail'])*unit:.3f}"
    if shot['kind'] == 'match':
        window = 'instant match cut'
    lines.append(f"| {at:g} | {at*unit:.3f} | {shot['kind']} | {window} | {shot['motion']} |")
lines += ['', '## Visual cues', '', '| Cue | Beat | Seconds |', '| --- | ---: | ---: |']
for name, beat in data['cues'].items():
    lines.append(f'| {name.replace("_", " ")} | {beat:g} | {beat*unit:.3f} |')
lines += ['', '## Score and effects', '',
          'The music uses an original four-bar melodic phrase, alternating bass and kick '
          'figures, stereo plucks and sustained harmony. The backbeat drops out at 22.5 s. '
          'The repair rebuilds the subdivisions from 30 s; the final root lands at 39.375 s. '
          'The table lists designed effects and accents. The bar table describes the '
          'underlying musical attacks, with all individual notes in the JSON.', '',
          '| Beat | Seconds | Sound |', '| ---: | ---: | --- |']
for e in data['events']:
    if e['label']:
        lines.append(f"| {e['beat']:g} | {e['seconds']:.3f} | {e['label']} · {e['kind']} |")
lines += ['', '## Musical attacks by bar', '',
          '| Start (s) | Beat | Kick / snare / pluck offsets in beats |',
          '| ---: | ---: | --- |']
for b in range(0, 88, 4):
    attacks = []
    for kind in ('kick', 'snare', 'pluck'):
        offsets = [f"{e['beat']-b:g}" for e in data['events']
                   if b <= e['beat'] < b+4 and e['kind'] == kind and not e['label']]
        attacks.append(f"{kind}: {', '.join(offsets) or '—'}")
    lines.append(f'| {b*unit:.3f} | {b} | {" / ".join(attacks)} |')
lines += ['', 'The complete hat, bass, harmony, pan, duration and level data remain '
          'editable in the JSON and its authoring script.', '']
(ROOT/'docs/design/transfusion-film-v3.1-sync-map.md').write_text('\n'.join(lines), encoding='utf-8')
