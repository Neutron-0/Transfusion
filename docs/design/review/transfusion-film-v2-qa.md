# Transfusion film V2 QA

## Result

The [V2 film](../../assets/transfusion-intro-v2.mp4) runs 36.000 seconds. FFprobe reports 1920 × 1080 H.264 High, 30 fps, limited-range yuv420p with BT.709 metadata. AAC-LC stereo starts at zero and runs 36.000 seconds at 48 kHz. FFmpeg decoded the complete video and audio without errors.

The [preview](../../assets/transfusion-intro-v2.webp) contains 180 animated frames. The [poster](../../assets/transfusion-intro-v2-poster.png) and [thumbnail](../../assets/transfusion-intro-v2-thumbnail.png) derive from the closing frame. The [full-film contact sheet](transfusion-v2-frames.png) samples twice per second.

## Audio verification

The [decoded PCM comparison](transfusion-v2-pcm.json) uses the standalone [soundtrack](../../assets/transfusion-intro-v2-soundtrack.wav) as its reference. Correlation was 0.99845, gain ratio 0.99652 and lag zero samples. Left and right RMS were −15.59 and −15.13 dBFS. Stereo correlation was 0.92047.

FFmpeg measured −14.0 LUFS integrated, 2.5 LU range and −2.4 dBFS true peak. Volumedetect reported −15.4 dB mean. Silence detection at −45 dBFS for 0.3 seconds found only the intentional tail from 35.284 to 36.000 seconds. The per-second comparison confirms signal throughout the preceding edit.

[Waveform](transfusion-v2-waveform.png) · [Spectrogram](transfusion-v2-spectrum.png)

The V1 file also decoded to the intended mix. The original playback complaint remains unresolved at the player or output-route level. V2 adds an independently playable WAV, explicit default AAC-LC mapping and a full-duration comparison test. Subjective listening and the user's playback route require human review.

## Picture review

The first V2 render was reviewed across the full contact sheet. The revision varied text placement and scale during build, verification, repair and the closing reveal. It also added short beat-aligned transition accents. The final sheet was reviewed again. A cropped view of the actual generated code adds depth during technical scenes, and the reflected wordmark moves with the edit. The edit has 28 shots and 27 cuts over 36 seconds, compared with nine principal scenes and eight boundaries over 58 seconds in V1.

The reference uses animated code, large serif typography and fast changes of emphasis. V2 keeps the original wordmark and dark red palette, with shorter shot changes and an inverted mismatch card. The opening uses original source typography. The reference's rendered character scenes are absent from this technical introduction.

The local comparison sheet pairs reference and V2 at 12/4.5, 112/9, 98/14, 130/18, 156/22.5 and 178/33.7 seconds. Reference frames are kept outside the repository. The [comparison script](../../../scripts/compare_films.py) recreates the sheet from an authorized local reference.

## Checks

- The V2 and V1 film checks passed, including full decode, stream properties and animated WebP checks.
- The V2 decoded mix passed the source-correlation, lag, channel-energy and quiet-section checks.
- Documentation links and SVGs are checked by the documentation test.
- The Python suite passed with 286 tests run and 12 skipped. The evidence audit and offline demo checks passed. The documentation check validated 284 local links and 33 demo elements. The whitespace check passed.

## Human listening checklist

Use the timestamps in [audio production notes](../audio-production-notes.md). Confirm audible output in both the MP4 and WAV, comfortable bass and snare levels, the mismatch drop, the repair return and the final impact. Check headphones, speakers and mono playback. Automated signal checks cannot establish perceived quality or diagnose a particular playback device.
