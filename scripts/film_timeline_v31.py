"""Author the shared V3.1 picture and score timeline. Run from any directory."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEAT = 60 / 128

# Boundary, transition, anticipation and settling lengths in beats, camera move.
SHOTS = [
    (0, 'open', 0, 0, 'push'), (8, 'trace', .30, .38, 'track'),
    (16, 'scan', .42, .42, 'push'), (24, 'match', .16, .24, 'pull'),
    (32, 'gate', .26, .34, 'track'), (40, 'split', .40, .35, 'settle'),
    (48, 'cut', 0, 0, 'impact'), (54, 'converge', .34, .40, 'track'),
    (62, 'match', .17, .25, 'push'), (68, 'gate', .28, .34, 'track'),
    (76, 'converge', .38, .42, 'pull'), (82, 'title', .34, .52, 'settle'),
]
CUES = dict(question=1, question_complete=2.5, source=9, operator=12,
            scan_start=16.5, scan_end=22.5, blood=25, expression=26.5,
            check=33, test=34.5, result=36, compare=41, compare_end=46.75,
            mismatch=48, reduce=54.5, zero=56, reduced=59, probe=63,
            repair=68.5, recheck=70.5, pass_result=73, verified=76,
            title_lead=81.66, title=82, title_hit=84, tagline=84.75, measure=86, end=88)


def build():
    events = []

    def add(beat, kind, note=0, level=1, duration=1, pan=0, label=''):
        events.append(dict(beat=beat, seconds=round(beat * BEAT, 6), kind=kind,
                           note=note, level=level, duration=duration, pan=pan, label=label))

    # Original four-bar harmonic phrases. The investigation removes the backbeat;
    # the repair restores the opening motif in an upper register.
    roots = [38, 38, 34, 31, 38, 41, 34, 33, 38, 34, 31, 38, 38, 36, 34, 33,
             38, 34, 31, 38, 38, 38]
    phrases = [
        [(0, 62), (1.5, 69), (2.75, 65), (3.5, 64)],
        [(.5, 62), (1.75, 57), (3, 60)],
        [(0, 65), (1.5, 62), (2.5, 60), (3.5, 57)],
        [(0, 60), (2, 62), (3.25, 65)],
    ]
    for bar, root in enumerate(roots):
        b = bar * 4
        quiet = 48 <= b < 64
        ending = b >= 84
        for i, n in enumerate((root + 12, root + 19, root + (22 if bar % 2 else 24))):
            add(b, 'bed', n, .022 if quiet else .032, 4.5, (-.65, 0, .65)[i])
        if ending:
            continue
        kicks = (0, 1.5, 3) if bar % 2 == 0 else (0, 1, 2.5, 3.5)
        for pos in ((0,) if quiet else kicks):
            add(b + pos, 'kick', level=.24 if pos == 0 else .17, duration=.72)
            add(b + pos + .035, 'bass', root, .16, .95)
        if not quiet:
            for pos in (1, 3):
                add(b + pos, 'snare', level=.14, duration=.55, pan=.10)
        subs = (0, 1.5, 3) if quiet else (0, .75, 1.5, 2, 2.75, 3.5)
        if 64 <= b < 68 or 72 <= b < 76:
            subs = tuple(i / 4 for i in range(16) if i % 4 != 2)
        for i, pos in enumerate(subs):
            add(b + pos, 'hat', level=.023 if quiet else .038,
                duration=.22, pan=(-.55, .55)[i % 2])
        for i, (pos, n) in enumerate(phrases[bar % 4]):
            if quiet and i > 0:
                continue
            add(b + pos, 'pluck', n + (12 if 24 <= b < 40 else 0),
                .095 if quiet else .12, 1.2, (-.38, .38)[i % 2])

    for i, n in enumerate((50, 57, 62)):
        add(84, 'bed', n, .03, 3.7, (-.65, 0, .65)[i])

    # Sound design follows selected visual accents. Sweeps end at the cut.
    for beat, kind, note, level, dur, pan, label in [
        (0, 'impact', 0, .20, 1.5, 0, 'opening'),
        (2.5, 'tone', 69, .07, .8, .2, 'question complete'),
        (7.7, 'rise', 0, .15, .3, -.35, 'source trace'),
        (15.58, 'rise', 0, .17, .42, .35, 'scan entry'),
        (22.5, 'tick', 0, .08, .22, .4, 'scan completion'),
        (24, 'tone', 74, .11, 1.1, 0, 'generated expression'),
        (26.5, 'tick', 0, .065, .22, .25, 'expression settles'),
        (32, 'impact', 0, .12, .9, 0, 'execution'),
        (34.5, 'tick', 0, .09, .22, .2, 'test starts'),
        (36, 'tone', 69, .08, .8, -.2, 'execution result'),
        (39.6, 'rise', 0, .13, .4, -.3, 'comparison entry'),
        (48, 'impact', 0, .25, 1.6, 0, 'mismatch'),
        (48, 'tone', 58, .14, .85, -.15, 'mismatch fall'),
        (48.5, 'tone', 55, .10, .8, .15, 'mismatch answer'),
        (54, 'tick', 0, .10, .28, -.2, 'reduction entry'),
        (56, 'tone', 62, .09, .75, -.2, 'zero probe'),
        (59, 'tone', 65, .09, .75, .2, 'reduced probe'),
        (62, 'tick', 0, .08, .25, .25, 'probe entry'),
        (67.72, 'rise', 0, .12, .28, .3, 'repair entry'),
        (68, 'impact', 0, .18, 1.1, 0, 'repair'),
        (70.5, 'tick', 0, .09, .25, -.2, 'recheck'),
        (73, 'tone', 69, .12, 1, .15, 'passing result'),
        (75.62, 'rise', 0, .12, .38, -.25, 'verification entry'),
        (76, 'tone', 74, .12, 1.4, 0, 'verified'),
        (81.66, 'rise', 0, .15, .34, .1, 'title entry'),
        (82, 'tone', 69, .10, 1.2, 0, 'title begins'),
        (84, 'impact', 0, .24, 2.2, 0, 'logo resolution'),
        (84, 'tone', 62, .14, 2.5, 0, 'logo root'),
    ]:
        add(beat, kind, note, level, dur, pan, label)
    return dict(bpm=128, duration=41.25, cues=CUES,
                shots=[dict(at=a, kind=k, lead=l, tail=t, motion=m) for a,k,l,t,m in SHOTS],
                events=sorted(events, key=lambda e: e['beat']))


if __name__ == '__main__':
    path = ROOT / 'docs/film/sync-v31.json'
    path.write_text(json.dumps(build(), indent=2) + '\n', encoding='utf-8')
    print(path)
