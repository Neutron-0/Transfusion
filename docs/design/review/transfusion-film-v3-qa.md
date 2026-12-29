# Transfusion film V3 QA

## Result

The [V3 film](../../assets/transfusion-intro-v3.mp4) is 41.250 s, 1920 × 1080, 24 fps, H.264 High, yuv420p with a BT.709 matrix. It contains 990 video frames and a default AAC-LC stereo stream at 48 kHz. FFmpeg decoded the complete export with `-xerror`.

The [animated preview](../../assets/transfusion-intro-v3.webp) contains 206 frames. The [poster](../../assets/transfusion-intro-v3-poster.png) and [thumbnail](../../assets/transfusion-intro-v3-thumbnail.png) derive from the closing title. The [complete contact sheet](transfusion-v3-frames.png) samples the export at 2 fps. The [keyframes](transfusion-v3-keyframes.png) show the twelve shot compositions.

## Picture review

The first full render retained too much of V2's repeated framing. The next pass varied the focal positions and camera approach, replaced dissolves with traveling masks, and introduced a distinct mismatch and reduction. A further pass added the moving field of source and target characters during translation and increased the display glow. The final export was sampled throughout and reviewed for framing, transitions and title legibility.

The reference comparison uses local-only pairs at Blood/V3 times 12/1.8, 112/9.4, 95/13.1, 130/20.7, 156/23.3 and 178/40 seconds. The reference uses more luminous fields and rendered character scenes. V3 uses its own source-driven visual space, reflected wordmark and changing scale. The reference sheet can be recreated with the [comparison script](../../../scripts/compare_films.py) and the authorized local reference. Reference frames remain outside the repository.

## Sound

The [decoded PCM report](transfusion-v3-pcm.json) compares the MP4 with the [standalone mix](../../assets/transfusion-intro-v3-soundtrack.wav). Correlation is 0.99837, gain ratio 0.99622 and lag zero samples. Left and right RMS are −14.14 and −14.17 dBFS. Stereo correlation is 0.98333. FFmpeg measured −13.3 LUFS integrated, 4.1 LU range and −2.4 dBFS true peak. Silence detection at −45 dBFS for 0.3 s found no intervals.

The score is original synthesis. The [audio notes](../audio-production-notes.md) describe the composition, timing and rights review. Signal analysis confirms the encoded mix is present and synchronized. Independent subjective listening remains open.

| Time | Listening review |
| --- | --- |
| 0–3.75 s | Does the opening attack feel immediate and comfortable? |
| 7.5–11.25 s | Does the sweep follow the translation scan? |
| 15–22.5 s | Are the technical accents clear over the bass and pulse? |
| 22.5–25.3125 s | Does the drop give the mismatch weight? |
| 25.3125–31.875 s | Does the sparse investigation build naturally? |
| 31.875–35.625 s | Does the groove return with the repair? |
| 38.4375–41.25 s | Does the final accent decay cleanly? Check speakers, headphones and mono. |

## Technical demonstration

The [fresh capture](../../assets/film-v3-vm-evidence.json) records translation, `blood check`, and `blood test --engine vm` against outputs from the Python source. A controlled multiplication-to-addition mutation fails at input 16 with 32 != 256. Transfusion's integer reducer probes 0 and 1, retaining 1. The restored function passes the sampled VM test.

Native compilation was attempted and failed because Clang was unavailable. The film labels the VM execution. A passing sampled test establishes agreement for those inputs.

## Checks

- `python scripts/check_film_v3.py` passed full decode, stream and duration checks, 206-frame WebP validation, stereo PCM comparison, continuity and evidence checks.
- `python scripts/check_docs.py` passed with UTF-8 mode on Windows, checking 316 local links and 33 demo elements.
- FFmpeg freeze detection at −50 dB for 0.5 s reported no freezes.
- `python -m unittest discover -s tests` ran 286 tests, 10 skipped, all remaining tests passed.
- `git diff --check` passed.
