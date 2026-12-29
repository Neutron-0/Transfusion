# Transfusion film V3.1 QA

## Export

The [film](../../assets/transfusion-intro-v3.1.mp4) is 41.250 s, 990 frames,
1920 × 1080 at 24 fps. FFprobe reports H.264 High, yuv420p, BT.709 and
AAC-LC stereo at 48 kHz. The [animated preview](../../assets/transfusion-intro-v3.1.webp)
contains 206 frames. The [poster](../../assets/transfusion-intro-v3.1-poster.png)
and [thumbnail](../../assets/transfusion-intro-v3.1-thumbnail.png) use the
closing identity.

The complete MP4 decoded with FFmpeg `-xerror`. The
[full contact sheet](transfusion-v31-frames.png) samples the entire export at
2 fps. The [join strips](transfusion-v31-joins.png) show frames −5, −2, 0,
+2, +5 and +8 around each boundary, in scene order. Review covered the title,
translation scan, test sequence, failure flash, reduction, repair and closing
reveal. The first pass exposed weak joins at the expression, probe and title.
The second pass shortened the first two to match cuts, advanced the title
lead-in and reduced the flash. The final pass refined text and probe motion.
The scenes retain the established V3 framing and typography.

The [audit](transfusion-film-v3.1-refinement-audit.md) and
[sync map](../transfusion-film-v3.1-sync-map.md) describe the cue relationships.
For a local side-by-side comparison, the [comparison script](../../../scripts/compare_films.py)
uses Blood/Transfusion pairs 12/1.8, 112/9.4, 95/13.1, 130/20.7, 156/23.3
and 178/40 seconds. The reference sheet stays outside the repository.
The reference has more varied rendered imagery and larger changes in scale.
V3.1 retains its source-driven compositions.

## Decoded audio

The [PCM report](transfusion-v31-pcm.json) compares the complete decoded MP4
with the [standalone mix](../../assets/transfusion-intro-v3.1-soundtrack.wav).
Both contain 1,980,000 stereo frames. Correlation is 0.99856, gain ratio
0.99691, and lag zero samples. Channel RMS is −15.02 dBFS on both channels,
with stereo correlation 0.97984. FFmpeg measured −14.0 LUFS integrated,
4.7 LU range and −3.4 dBFS true peak. The −45 dB, 0.3 s silence detector
reported no intervals. The first render measured −12.9 LUFS, so the score
gain was reduced before the final render.

The [waveform](transfusion-v31-waveform.png) and
[spectrum](transfusion-v31-spectrum.png) show the complete decoded signal.
The music thins at 22.5 s, with distinct failure and probe accents, then
rebuilds into repair at 31.875 s. The logo root lands at 39.375 s and decays
through the ending. The source and effects are original synthesis.
The encoded signal and cue positions were checked. Subjective listening and
real-time audiovisual playback remain unverified in this environment.

## Listening review

| Time | Check on speakers and headphones |
| --- | --- |
| 0–3.75 s | Does the opening attack feel immediate, with a clear melodic pulse? |
| 3.75–11.25 s | Do the trace and scan accents follow the movement without masking the music? |
| 11.25–18.75 s | Do the expression and test accents land naturally with the type? |
| 18.75–22.5 s | Does the paired comparison maintain a clear rhythmic pace? |
| 22.5–25.31 s | Does the failure feel distinct without an uncomfortable flash or bass hit? |
| 25.31–31.875 s | Can the probe tones be heard through the quieter passage? |
| 31.875–38.44 s | Does the repair build resolve with the verification word? |
| 38.44–41.25 s | Does the logo hit land on completion and decay cleanly? Check mono too. |

## Reproduction and checks

`python scripts/check_film_v31.py` passed full video/audio decoding,
format and duration checks, audio correlation and continuity checks, animated
WebP validation and captured VM evidence checks. The
[production guide](../../demo-video.md#v31) contains the render commands.

The documentation check passed 348 local links, 33 demo elements and SVG/version
checks. The project suite passed 286 tests with 12 skipped when run outside the
sandbox. The sandbox denied Windows hard-link creation in temporary directories,
including a workspace-local retry. The host run completed successfully.
