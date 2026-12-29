# V3.2 final audio QA

## Measured

The [narrated film](../../assets/transfusion-intro-v3.2.mp4) is 41.25 s,
1920 × 1080, 24 fps H.264 High with 48 kHz stereo AAC-LC. FFmpeg decoded
the complete file with `-xerror`. The preview label was excluded by using
the clean V3.1 picture.

The decoded MP4 measured −14.1 LUFS integrated, 2.0 LU LRA and −1.4 dBFS
true peak. Silence detection at −45 dB for 0.3 s reported no intervals.
The [PCM comparison](transfusion-v3.2-final-pcm.json) measured correlation
0.99967, gain 0.99898 and zero-sample lag against the final WAV. Stereo
correlation was 0.99465.

## Scope of review

The [generated voice provenance](../transfusion-film-v3.2-voice-provenance.md)
documents the preset and license. The selected clips were checked for
timeline overlap during assembly. Voice processing uses a high-pass filter,
gentle compression, de-essing and a center pan. The music receives speech
automation and sidechain compression. The original effects and ambience
remain separate sources.

Subjective listening and device playback were unavailable. Naturalness,
pronunciation, intelligibility, perceived balance and stereo translation
therefore remain unverified. Review the complete film on headphones and
ordinary speakers, especially the source-to-Blood line at 4.05 s, comparison
at 18.95 s, failure at 22.85 s and repair at 32.20 s. Adjust processing
and timing if needed before treating subjective QA as passed.
