# V3.2 pre-narration QA

## Preview

The [labeled preview](../../assets/transfusion-intro-v3.2-pre-narration.mp4)
retains the V3.1 picture timing and adds a brief opening preview label.
The [frame sheet](transfusion-v3.2-preview-frames.png) samples the entire
export at 1 fps. The full file decoded with FFmpeg `-xerror`.
FFprobe reports 41.25 s, 1920 × 1080, 24 fps H.264, and 48 kHz stereo AAC.
The [decoded PCM comparison](transfusion-v3.2-preview-pcm.json) measured
0.99898 correlation to the instrumental premix, gain 0.99748 and zero lag.

## Audio measurements

The [measurement report](transfusion-v3.2-pre-narration-audio.json) includes
per-channel RMS, stereo correlation, sample peaks and filtered band RMS.
The instrumental premix measured −23.2 LUFS, 8.3 LU LRA and −4.3 dBFS
true peak. The preview measured −23.2 LUFS and −4.5 dBFS true peak.
Neither had a −45 dB, 0.3 s silence interval. The premix stereo correlation
was 0.98303. The low band dominates the measured energy. Effects and ambience
have intentional quiet gaps. The instrumental level reserves dialogue headroom.

The stems are 48 kHz, stereo, 16-bit PCM and 41.25 s long. No human recording
with permission was found in the workspace. Subjective listening, dialogue
intelligibility and final mix loudness remain unverified.

## Final integration

1. Obtain the human takes and written release described in the
   [recording brief](../transfusion-film-v3.2-voiceover-recording-brief.md).
2. Listen to the takes, select lines and align them naturally to the
   [cue sheet](../transfusion-film-v3.2-audio-cue-sheet.md). Adjust picture
   and ducking windows if needed.
3. Place the edited mono voice on the 41.25 s timeline. Run
   `python scripts/mix_film_v32.py --aligned-human-voice PATH --release-confirmed --output NEW.wav`.
4. Adjust dialogue gain, EQ, de-essing and music automation after listening.
   Check the full mix on headphones and speakers, including mono compatibility.
5. Measure loudness, true peak, clipping and silence. Aim near −14 LUFS and
   below −1 dBTP while preserving intelligibility and dynamics.
6. Mux the approved mix into the clean V3.1 picture or revised edit, render
   the final V3.2 assets, and compare decoded audio with the approved mix.
   Update canonical references only after human playback QA.
