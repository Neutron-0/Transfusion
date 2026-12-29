# Audio production notes

## V3.1 synchronized score

The [standalone mix](../assets/transfusion-intro-v3.1-soundtrack.wav),
[music](../assets/film-audio-v31/music.wav) and
[effects](../assets/film-audio-v31/effects.wav) are original, sample-free
48 kHz stereo PCM. The [timeline authoring source](../../scripts/film_timeline_v31.py)
defines pitches, dynamics, pan, duration and cue positions. The
[score renderer](../../scripts/film_score_v31.py) synthesizes the voices and
applies a shared stereo-linked compressor, short cross-channel reflections,
and a final fade. The [sync map](transfusion-film-v3.1-sync-map.md) gives the
picture and sound timing.

The score retains the 128 BPM clock. Pitched plucks and sustained harmony
carry a four-bar phrase over alternating kick and bass figures. The
comparison loses its backbeat at the mismatch, the reduction leaves space
around the probes, and the repair rebuilds the subdivisions. The failure
falls in pitch and the repair answers upward. Short rises, ticks and impacts
mark selected edits. The title resolves on the root at 39.375 s.
These are original arrangement decisions. The reference tempo, instruments
and perceived stereo balance remain unverified by listening.

No soundtrack permission was found in the upstream
[MIT license](https://github.com/anomalyco/blood/blob/dev/LICENSE) or
[third-party notices](https://github.com/anomalyco/blood/blob/dev/THIRD-PARTY-NOTICES.md).
No reference recording or effects were reused. The encoded V3.1 mix measures
−14.0 LUFS, 4.7 LU LRA and −3.4 dBFS true peak. See the
[V3.1 QA](review/transfusion-film-v3.1-qa.md) for decoded PCM checks and listening review.

## V3 score and sound design

The [V3 mix](../assets/transfusion-intro-v3-soundtrack.wav) and its [music](../assets/film-audio-v3/music.wav) and [effects](../assets/film-audio-v3/effects.wav) stems are original, sample-free 48 kHz stereo synthesis. The [score source](../../scripts/film_score_v3.py) uses the existing synthesis primitives and adds a struck harmonic voice and low-frequency impacts. A 128 BPM clock carries a recurring 3+3+2 eighth-note accent pattern, varied against alternating bass and a pitched, descending response.

The opening starts on an impact. The transformation raises the melodic register and adds a sweep. The comparison settles into a pulse. At 22.5 s the percussion thins and a descending accent marks failure. The reduction passage leaves room around the low pulse, then adds subdivisions before the repair at 31.875 s. The closing accent at 39.375 s decays into the end. A shared stereo-linked compression envelope and short cross-channel reflections keep the stems aligned.

The timing and instrumentation are original decisions. The reference's tempo and instruments remain unverified by listening. The upstream [MIT license](https://github.com/anomalyco/blood/blob/dev/LICENSE) covers software and associated documentation. The [third-party notices](https://github.com/anomalyco/blood/blob/dev/THIRD-PARTY-NOTICES.md) identify no soundtrack grant, and the [repository](https://github.com/anomalyco/blood) supplies no separate music permission. No reference samples or effects were used.

The V3 audio QA and listening checklist are in the [V3 review](review/transfusion-film-v3-qa.md).

## V2 score

The [standalone V2 soundtrack](../assets/transfusion-intro-v2-soundtrack.wav) is original 48 kHz stereo PCM. The [score source](../../scripts/film_score_v2.py) synthesizes every note and effect without samples. [Music](../assets/film-audio-v2/music.wav) and [effects](../assets/film-audio-v2/effects.wav) retain the shared compression and gain envelope.

The edit and score use a 120 BPM grid. A kick, bass and pitched motif begin at the opening. Short alternating lead notes, hats and snare accents maintain momentum. The groove thins at the mismatch, rebuilds over reduction and returns at repair. The final logo accent lands at 34.5 seconds and decays into the end. The tempo and notes are original creative choices. The reference tempo remains unverified because onset autocorrelation produced competing candidates.

The score uses synthesized kick and bass, filtered noise percussion, harmonic leads, a quieter sustained bed and short stereo reflections. A stereo-linked peak compressor applies the same gain envelope to both stems. The final gain leaves headroom for AAC encoding. Transition sweeps and impacts mark selected section changes.

## Export and diagnosis

The V1 MP4 decoded to 58 seconds of stereo PCM. Its source correlation was 0.99967, gain ratio 0.9991 and lag zero. Both channels contained substantial signal. The reported playback silence could not be reproduced from the file. The player and output route remain unknown. The V1 pulse entered at 5.3 seconds, which may explain a weak opening.

V2 explicitly maps the standalone WAV to a default AAC-LC stereo stream at 48 kHz and 256 kb/s. The export uses a 36-second duration without a shortest-stream cutoff. The decoded mix measures −14.0 LUFS integrated, 2.5 LU range and −2.4 dBFS true peak. Source correlation is 0.99845, gain ratio 0.99652 and lag zero. Stereo correlation is 0.92047. The final 0.716 seconds fall below −45 dBFS during the intentional tail.

The upstream [MIT license](https://github.com/anomalyco/blood/blob/dev/LICENSE) covers the software and associated documentation. The [third-party notices](https://github.com/anomalyco/blood/blob/dev/THIRD-PARTY-NOTICES.md) do not identify a soundtrack grant. No permission for the recording or effects was supplied. No reference audio was sampled or reused.

## Listening review

| Time | Review |
| --- | --- |
| 00:00–00:04 | Confirm immediate audible kick and motif at normal player volume. |
| 00:04–00:07 | Check the logo impact and stereo lead movement. |
| 00:07–00:13 | Check code cuts against the rhythmic accents. |
| 00:13–00:21 | Check build and verification clarity and bass balance. |
| 00:21–00:25 | Check the mismatch accent and deliberate reduction in energy. |
| 00:25–00:32 | Check the build into repair and the return of the groove. |
| 00:32–00:36 | Check the final hit, tail and clean ending. |

Independent listening was unavailable in this environment. Test the MP4 and WAV in the same player, then check system output, mute state, headphones, speakers and mono compatibility if playback is silent.
