# V3.2 audio QA and production status

**Pending human recording.** No narration WAV, final mix or narrated film has
been created. The V3.1 canonical media and README remain unchanged.

The supplied reference file decoded completely with FFmpeg. It measures
223.683 s, −14.0 LUFS, 2.8 LU LRA and −1.1 dBFS true peak. The remote
attachment was inaccessible to the web reader. Subjective reference listening
is unavailable here, so vocal character and the interaction of voice and score
remain unverified. The [direction](../transfusion-film-v3.2-narration-direction.md)
is a proposed performance direction.

The original instrumental premix measures −23.2 LUFS, 8.4 LU LRA and
−4.3 dBFS true peak. It reserves headroom for dialogue. This measurement
does not establish final mix loudness or intelligibility.

| Stem | Integrated LUFS | LRA | True peak |
| --- | ---: | ---: | ---: |
| Music | −23.6 | 8.5 LU | −4.4 dBFS |
| Effects | −28.7 | 18.5 LU | −7.0 dBFS |
| Ambience | −59.8 | 7.2 LU | −40.0 dBFS |

All stems are original 48 kHz stereo PCM. The ambience is intentionally
subtle. Regenerate with `python scripts/film_audio_v32.py`. The
`v3.2-instrumental-premix.wav` is a timing reference only. After approval and
manual alignment of the human take, `scripts/mix_film_v32.py` can produce a
review mix using the three separate stems. Its dialogue filters are starting
settings pending audition.

## Required final review

- Confirm the performer release and human provenance, pronunciation and takes.
- Listen to each stem and the full mix with picture on headphones and speakers.
- Check 0–11 s for clear introduction and transformation timing.
- Check 15–22.5 s for execution and comparison intelligibility.
- Check 22.5–31.9 s for impact restraint and natural pauses.
- Check 31.9–41.25 s for repair resolution and the logo tail.
- Measure final LUFS, LRA, true peak, channel balance, mono compatibility,
  clipping and silence. Check decoded MP4 against the approved mix.
- Adjust speech gain, EQ, de-essing and cue timing after listening to the take.

The recording brief specifies the remaining deliverables. No synthetic voice
or reference audio is included.
