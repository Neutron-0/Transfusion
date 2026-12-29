# Transfusion film V2 audit

## Evidence

The [V1 film](../../assets/transfusion-intro.mp4) was decoded to independent 48 kHz stereo PCM. FFmpeg volumedetect reported −16.6 dB mean and −2.4 dB sample peak. EBU R128 reported −15.4 LUFS and −1.7 dBFS true peak. Astats reported −16.65 dBFS overall RMS. Silence detection at −45 dB for 0.3 seconds found no intervals. The [per-second comparison](transfusion-v1-pcm.json) shows left and right RMS of −16.55 and −16.75 dBFS, stereo correlation 0.9299, source correlation 0.99967, gain ratio 0.9991 and zero sample lag.

The source mix, explicit audio mapping and AAC encoding therefore contain signal. The reported absence of sound cannot be reproduced from the file. The playback device, player, mute state and output route are unknown, so the specific playback failure remains unresolved. The V1 source uses a slowly entering pad and sparse plucks, with no pulse until 5.3 seconds. This may contribute to a weak opening, but does not explain a silent player.

The [reference blueprint](../blood-film-production-blueprint.md) documents the supplied reference and its visual progression. The local reference audio measured −14.0 LUFS and −1.1 dBFS true peak. Its onset autocorrelation had several similar peaks, so a reference BPM is unverified. No listening capability was available. Instrumentation and subjective effect character remain unverified.

The [upstream repository](https://github.com/anomalyco/blood) identifies its code license as MIT. The linked introduction provides no explicit soundtrack reuse grant in the repository page. No permission for the recording or effects was supplied. V2 uses original synthesis throughout.

## Scene decisions

The reference times below identify analogous passages, not frame-matched edits. V1 timing comes from scene.js and the decoded film. Its eight principal scene boundaries over 58 seconds and 0.42-second light sweeps produce long stable compositions. Reference passages at 00:16–00:49 and 02:02–02:38 alternate code, scans, large figures and diagrams within scenes. The visual assessment uses timestamped reference sheets and the V1 frames.

### Source and title · V1 00:00–00:10

- Timing and cutting — five seconds each for source and identity, with one principal cut.
- Type and motion — source reveals slowly; the title reflection moves while the composition holds.
- Transition and sound — a short sweep and sparse opening tones leave the first seconds low in energy.
- Reference — 00:00–00:14 establishes a scene before a decisive reflected title reveal.
- Correction — start with a beat and immediate source detail, cut to the wordmark at 00:04, then leave at 00:07.

### Translation · V1 00:10–00:18

- Timing and cutting — eight seconds share one layout and one scan.
- Type and motion — source and generated code appear at small scale. Camera drift is limited.
- Transition and sound — the same sweep repeats over a regular pluck pattern.
- Reference — 01:50–01:56 transforms code into the target with a visible change of form.
- Correction — use six seconds, alternate source and generated detail on beats, and match the operator across cuts.

### Build and verify · V1 00:18–00:32

- Timing and cutting — two long holds present output and comparison with little change in framing.
- Type and motion — the progress rule moves for several seconds, while output stays fixed.
- Transition and sound — repeated sweeps and similar note levels flatten the rise.
- Reference — 01:30–01:41 alternates large type, dense code and a timing bar. 02:14–02:38 advances through testing and result emphasis.
- Correction — cut between compiler output, detail and paired verification; use a beat-led bass pulse and short result holds.

### Failure and reduction · V1 00:32–00:45

- Timing and cutting — thirteen seconds cover two scenes, including a long single-number hold.
- Type and motion — the mismatch appears after 1.4 seconds; the large input stays still.
- Transition and sound — the pulse drops for the whole passage and a quiet noise accent marks failure.
- Reference — 02:32–02:38 holds the result briefly, then moves through the title.
- Correction — land the mismatch on a downbeat, interrupt the groove briefly, show the surviving input and return to motion by 00:28.

### Repair and close · V1 00:45–00:58

- Timing and cutting — a six-second repair precedes a seven-second closing scene.
- Type and motion — output and final title settle early and hold.
- Transition and sound — the pulse returns, then fades through a long title hold.
- Reference — 03:00–03:30 uses short statements, inversions and a closing reveal with varied emphasis.
- Correction — restore the groove at 00:28, resolve the logo at 00:32 and finish at 00:36 with a clear final hit and short tail.

## V2 edit decisions

| Time | Cutting | Type and motion | Transition | Sound and energy | Reference analogue |
| --- | --- | --- | --- | --- | --- |
| 00–04 | Four shots, 0.75–1.5 s each | Source, expression and code crops | Direct cuts | Immediate kick and motif | 00–14 moves from a scene to title |
| 04–07 | Two shots | Wide wordmark, then cropped lettering and reflection | Beat accent | Logo impact sustains the opening | 00:10–00:14 reflected title |
| 07–13 | Four shots | Source and generated code alternate with a scanning code texture | Matched code cuts | Lead and hats drive the passage | 01:50–01:56 code transformation |
| 13–17 | Three shots | Compile, output detail, large result | Direct cuts | Bass and percussion continue | 01:30–01:41 code and timing |
| 17–21 | Three shots | Paired inputs and large matched result | Short light accent | Steady pulse | 02:14–02:38 test progression |
| 21–25 | Three shots | Red inversion, changed operator, expected and actual | Immediate inversion | Accent and half-time drop | 02:32–02:38 result emphasis |
| 25–28 | Two shots | Reduced input and recorded byte count | Cut on rebuild | Rising rhythmic density | 02:25–02:38 progressive focus |
| 28–32 | Four shots | Restored expression, build, recheck, matched | Beat cuts | Groove returns | 01:56–02:14 successive technical details |
| 32–36 | Three shots | Cropped mark, full mark and taglines | Final accent and short fade | Final hit at 34.5 s, decaying tail | 03:00–03:30 closing statements |
