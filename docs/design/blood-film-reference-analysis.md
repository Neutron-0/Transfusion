# Blood film reference analysis

## Status

Reference analysis is incomplete. The [official README](https://github.com/anomalyco/blood) contains the [official introduction](https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681). The README and embed were verified through the repository connector. The external video and its soundtrack have not been retrieved or inspected.

Direct visual and audio comparison requires an authorized copy supplied by the user. The external soundtrack cannot be fetched for this analysis. No official shot timings, typography, tempo, instrumentation or mixing characteristics have been inferred from the README.

The requested redesign is on hold until the reference analysis is complete. The observations below cover the local Transfusion film only.

## Local baseline

The local [film](../assets/transfusion-film.mp4) is the 48-second version at local commit `a7774c5`. PR #1 currently points to the earlier 31-second version at `53fcc67`.

[Frame review](review/previous-film-frames.png) · [Full-resolution frame at 9 seconds](review/previous-film-frame.png) · [Waveform](review/previous-film-waveform.png) · [Spectrogram](review/previous-film-spectrum.png)

### Visual timeline

| Time | Observed content | Review |
| --- | --- | --- |
| 00:00–00:06 | Dark field, large question and a comparison line | The question establishes the problem. The small labels have little visual weight at preview size. |
| 00:06–00:14 | Light field, source and generated code revealed vertically | Code is readable at full resolution. The reveal clips lines mid-glyph during the animation. |
| 00:14–00:22 | Compiler output and paired input tracks | The tracks convey agreement. The layout holds in place for much of the scene. |
| 00:22–00:29 | Changed operator and mismatch | The crimson accent directs attention to the mutation. The scene uses the same header and footer as the preceding scenes. |
| 00:29–00:35 | Counterexample and expected/actual values | The failure is isolated, with a long hold and little change in framing. |
| 00:35–00:42 | Restored expression, build and recheck | The sequence reads clearly. It repeats the earlier compiler treatment. |
| 00:42–00:48 | Mark, wordmark and taglines | The mark resolves into a squared aperture. The identity depends heavily on the separate symbol and conventional bold lettering. |

The scene source uses a fixed 960 × 540 coordinate system scaled to 1080p, Arial and a monospace fallback, charcoal and warm paper fields, and crimson rules. Motion uses eased reveals, animated rules and a clipped wordmark reveal. The limited camera variation, repeated framing and largely stationary holds are the main weaknesses to investigate in the redesign.

### Audio measurements and production

FFprobe reports H.264 at 1920 × 1080 and 30 fps, with stereo AAC at 48 kHz. FFmpeg measured −17.2 LUFS integrated, 8.6 LU loudness range and −2.9 dBFS true peak. Full decoding passed.

The [synthesis source](../../scripts/produce_film_audio.py) uses a four-note oscillator cell, a half-second pulse during translation and verification, short noise-and-tone ticks, low accents, and a thinner failure passage. The score resumes at 35 seconds and the closing notes begin at 42 seconds. The waveform and spectrogram show concentrated low-frequency tones and brief broadband transients at the programmed accents.

At a −50 dB threshold, FFmpeg detected quiet intervals at 28.86–30.01, 32.96–35.00, 41.69–42.00 and 47.57–48.00 seconds. These measurements describe the encoded signal. Listening judgments about timbre, balance, space and speaker compatibility remain unverified.

### Reference comparison pending

The official film has no verified timecodes or audio measurements in this review. Once an authorized reference is available, inspect its full visual timeline and compare framing, type, cuts, movement and sound against the local baseline. Record listening observations separately from waveform and loudness measurements. Direct comparison and the final listening gate remain open.
