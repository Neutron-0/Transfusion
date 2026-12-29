# Introduction production QA

## Visual review

The film was rendered three times. The first review found repeated heading scale and limited camera movement. The second revision enlarged display type, separated the failure and reduction compositions, and darkened the background. The final revision added camera drift, a transition light sweep and clearer mismatch emphasis.

[Frames from 00:00–00:30](review/intro-frames-a.png) · [Frames from 00:30–00:58](review/intro-frames-b.png)

The sheets sample every two seconds. Transition timing and animation were reviewed in the frame-addressable source and rendered samples. The full file was decoded with FFmpeg. Local [desktop](review/intro-desktop.png) and [mobile](review/intro-mobile.png) README previews were inspected. These use a local approximation of GitHub rendering and do not establish live GitHub behavior.

## Technical checks

- FFprobe reports 58.000 seconds, 1920 × 1080, H.264 at 30 fps and AAC stereo at 48 kHz.
- FFmpeg full decode passed. The animated WebP contains 290 frames.
- EBU R128 analysis measured −15.4 LUFS integrated, 3.5 LU range and −1.7 dBFS true peak.
- SVG parsing, PNG dimensions, audio stem lengths and VM evidence checks passed.
- Python unit tests passed, 286 run and 12 skipped. The initial sandbox run encountered Windows hard-link access errors. The authorized run outside the sandbox passed.
- The evidence audit, offline demo check, documentation check and git diff whitespace check passed.

## Execution and limits

The [recorded native session](../assets/demo-capture.json) supplies the native build and comparison messages shown in the film. The [fresh VM capture](../assets/film-vm-evidence.json) runs Transfusion translation, Blood typechecking, generated-function tests against Python, mismatch probes and repaired tests. The local native build requires Clang and could not be repeated on this machine.

The [listening checklist](audio-production-notes.md) remains open. Automated audio measurements do not verify subjective sound quality or the reference's instrumentation. Remote CI and live GitHub rendering require a pushed revision.
