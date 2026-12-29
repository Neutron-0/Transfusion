# Audio production notes

## Original score

The 58-second score and effects are synthesized by [produce_film_audio.py](../../scripts/produce_film_audio.py). No reference recording, external sample or stock music is used. The editable source generates stereo [music](../assets/film-audio/music.wav), [effects](../assets/film-audio/effects.wav) and [mix](../assets/film-audio/mix.wav) at 48 kHz.

The opening uses sustained, slightly detuned harmonic voices. A 92 BPM pulse and plucked upper notes enter with the identity and translation. Low bass accents and filtered noise articulate the build and comparison. The pulse stops through the mismatch and reduction, while the harmony narrows. The repair restores the pulse and the closing resolves into a short, decaying tail. The tempo, notes and instruments are original creative choices.

## Effects and mix

Short filtered noise accents accompany code highlights. Low pitched impacts mark scene boundaries and a brief noise rise leads into each major transition. Cross-channel early reflections give the buses space. Pan positions remain moderate and the bass is centered. Music and effects share a single peak-normalization gain, so the stems sum to the mix within PCM rounding.

FFmpeg measured the encoded film at −15.4 LUFS integrated, 3.5 LU loudness range and −1.7 dBFS true peak. The reference measured −14.0 LUFS, 2.8 LU and −1.1 dBFS. These measurements inform level and dynamic targets. The reference instrumentation and spatial balance remain unverified by listening.

## Listening review

| Time | Listen for |
| --- | --- |
| 00:00–00:05 | Is the opening quiet and clear on speakers? |
| 00:05–00:10 | Does the title impact leave enough room for the reflection? |
| 00:10–00:25 | Are the pulse and code accents synchronized and comfortable? |
| 00:25–00:32 | Does the comparison maintain clarity without crowding the text? |
| 00:32–00:45 | Is the drop in energy audible and is the failure accent gentle? |
| 00:45–00:51 | Does the returning pulse feel continuous? |
| 00:51–00:58 | Does the tail decay cleanly without a click? |

Listen on headphones and speakers, then check mono compatibility. Perceived timbre, balance, stereo width and subjective quality require human listening. No independent audition was available during production.
