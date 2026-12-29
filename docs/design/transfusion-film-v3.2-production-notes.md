# V3.2 audio production notes

The [score source](../../scripts/film_audio_v32.py) renders three separate
stems and the instrumental premix. It retains the original 128 BPM score,
thins upper-register notes during speech, adds an answering phrase and
automates music around provisional voice windows. The shared gain preserves
stem balance. The result awaits human listening and voice alignment.

The cue library in `docs/assets/audio/v3.2-cue-library` contains original
procedural scan, probe and falling-tone textures. The source specifies seeds,
timing, duration and pan. Other effects derive from the original V3.1
synthesis. Ambience uses seeded filtered noise with overlapping envelopes.
No external samples or Blood audio are included.

Run `python scripts/film_audio_v32.py` to regenerate the stems and cues.
Run `python scripts/render_preview_v32.py` for the labeled preview.
Run `python scripts/check_audio_v32.py` for signal measurements.
The preview renderer requires FFmpeg with libx264, AAC and drawtext.

The [mix configuration](../../scripts/mix_film_v32.py) routes the approved
aligned mono voice centrally over independent music, effects and ambience.
High-pass, low-pass, compression, de-essing and limiting are provisional
starting settings. Adjust them to the actual take after listening.
The clean picture remains in V3.1. The preview carries an opening label.
