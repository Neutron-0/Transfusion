# V3.1 synchronization map

The authoritative beat positions live in [sync-v31.json](../film/sync-v31.json). Beat 0 is the first frame. One beat is 0.46875 s at 128 BPM. Regenerate with python scripts/film_timeline_v31.py followed by python scripts/write_film_sync_v31.py. Frame placement rounds to 24 fps.

## Scene boundaries

| Beat | Seconds | Edit | Window in seconds | Camera |
| ---: | ---: | --- | --- | --- |
| 0 | 0.000 | open | 0.000–0.000 | push |
| 8 | 3.750 | trace | 3.609–3.928 | track |
| 16 | 7.500 | scan | 7.303–7.697 | push |
| 24 | 11.250 | match | instant match cut | pull |
| 32 | 15.000 | gate | 14.878–15.159 | track |
| 40 | 18.750 | split | 18.562–18.914 | settle |
| 48 | 22.500 | cut | 22.500–22.500 | impact |
| 54 | 25.312 | converge | 25.153–25.500 | track |
| 62 | 29.062 | match | instant match cut | push |
| 68 | 31.875 | gate | 31.744–32.034 | track |
| 76 | 35.625 | converge | 35.447–35.822 | pull |
| 82 | 38.438 | title | 38.278–38.681 | settle |

## Visual cues

| Cue | Beat | Seconds |
| --- | ---: | ---: |
| question | 1 | 0.469 |
| question complete | 2.5 | 1.172 |
| source | 9 | 4.219 |
| operator | 12 | 5.625 |
| scan start | 16.5 | 7.734 |
| scan end | 22.5 | 10.547 |
| blood | 25 | 11.719 |
| expression | 26.5 | 12.422 |
| check | 33 | 15.469 |
| test | 34.5 | 16.172 |
| result | 36 | 16.875 |
| compare | 41 | 19.219 |
| compare end | 46.75 | 21.914 |
| mismatch | 48 | 22.500 |
| reduce | 54.5 | 25.547 |
| zero | 56 | 26.250 |
| reduced | 59 | 27.656 |
| probe | 63 | 29.531 |
| repair | 68.5 | 32.109 |
| recheck | 70.5 | 33.047 |
| pass result | 73 | 34.219 |
| verified | 76 | 35.625 |
| title lead | 81.66 | 38.278 |
| title | 82 | 38.438 |
| title hit | 84 | 39.375 |
| tagline | 84.75 | 39.727 |
| measure | 86 | 40.312 |
| end | 88 | 41.250 |

## Score and effects

The music uses an original four-bar melodic phrase, alternating bass and kick figures, stereo plucks and sustained harmony. The backbeat drops out at 22.5 s. The repair rebuilds the subdivisions from 30 s; the final root lands at 39.375 s. The table lists designed effects and accents. The bar table describes the underlying musical attacks, with all individual notes in the JSON.

| Beat | Seconds | Sound |
| ---: | ---: | --- |
| 0 | 0.000 | opening · impact |
| 2.5 | 1.172 | question complete · tone |
| 7.7 | 3.609 | source trace · rise |
| 15.58 | 7.303 | scan entry · rise |
| 22.5 | 10.547 | scan completion · tick |
| 24 | 11.250 | generated expression · tone |
| 26.5 | 12.422 | expression settles · tick |
| 32 | 15.000 | execution · impact |
| 34.5 | 16.172 | test starts · tick |
| 36 | 16.875 | execution result · tone |
| 39.6 | 18.562 | comparison entry · rise |
| 48 | 22.500 | mismatch · impact |
| 48 | 22.500 | mismatch fall · tone |
| 48.5 | 22.734 | mismatch answer · tone |
| 54 | 25.312 | reduction entry · tick |
| 56 | 26.250 | zero probe · tone |
| 59 | 27.656 | reduced probe · tone |
| 62 | 29.062 | probe entry · tick |
| 67.72 | 31.744 | repair entry · rise |
| 68 | 31.875 | repair · impact |
| 70.5 | 33.047 | recheck · tick |
| 73 | 34.219 | passing result · tone |
| 75.62 | 35.447 | verification entry · rise |
| 76 | 35.625 | verified · tone |
| 81.66 | 38.278 | title entry · rise |
| 82 | 38.438 | title begins · tone |
| 84 | 39.375 | logo resolution · impact |
| 84 | 39.375 | logo root · tone |

## Musical attacks by bar

| Start (s) | Beat | Kick / snare / pluck offsets in beats |
| ---: | ---: | --- |
| 0.000 | 0 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.75, 3.5 |
| 1.875 | 4 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0.5, 1.75, 3 |
| 3.750 | 8 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.5, 3.5 |
| 5.625 | 12 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0, 2, 3.25 |
| 7.500 | 16 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.75, 3.5 |
| 9.375 | 20 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0.5, 1.75, 3 |
| 11.250 | 24 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.5, 3.5 |
| 13.125 | 28 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0, 2, 3.25 |
| 15.000 | 32 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.75, 3.5 |
| 16.875 | 36 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0.5, 1.75, 3 |
| 18.750 | 40 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.5, 3.5 |
| 20.625 | 44 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0, 2, 3.25 |
| 22.500 | 48 | kick: 0 / snare: — / pluck: 0 |
| 24.375 | 52 | kick: 0 / snare: — / pluck: 0.5 |
| 26.250 | 56 | kick: 0 / snare: — / pluck: 0 |
| 28.125 | 60 | kick: 0 / snare: — / pluck: 0 |
| 30.000 | 64 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.75, 3.5 |
| 31.875 | 68 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0.5, 1.75, 3 |
| 33.750 | 72 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.5, 3.5 |
| 35.625 | 76 | kick: 0, 1, 2.5, 3.5 / snare: 1, 3 / pluck: 0, 2, 3.25 |
| 37.500 | 80 | kick: 0, 1.5, 3 / snare: 1, 3 / pluck: 0, 1.5, 2.75, 3.5 |
| 39.375 | 84 | kick: — / snare: — / pluck: — |

The complete hat, bass, harmony, pan, duration and level data remain editable in the JSON and its authoring script.
