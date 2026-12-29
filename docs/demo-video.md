# Transfusion introduction production

[Current 36-second film](assets/transfusion-intro-v2.mp4) · [Preview](assets/transfusion-intro-v2.webp) · [Poster](assets/transfusion-intro-v2-poster.png) · [Soundtrack](assets/transfusion-intro-v2-soundtrack.wav)

## V2 sequence

The edit uses a 120 BPM grid. The [scene source](film/scene-v2.js) defines 28 shots over 36 seconds, with cuts on beats or half beats.

| Time | Scene |
| --- | --- |
| 00–04 | Source and expression |
| 04–07 | Wordmark |
| 07–13 | Translation and generated Blood |
| 13–17 | Recorded native build |
| 17–21 | Sampled verification |
| 21–25 | Controlled mismatch |
| 25–28 | Reduced counterexample |
| 28–32 | Repair and recheck |
| 32–36 | Identity and taglines |

The [recorded native session](assets/demo-capture.json) supplies the displayed compiler and comparison output. The [fresh VM evidence](assets/film-vm-evidence.json) includes real translation, Blood checks, execution against Python inputs, mismatch probes and repaired tests. The local native build requires Clang and could not be repeated on the production machine.

## Reproduce

Use Python 3.11+, Node 24+, Chromium or Edge and FFmpeg with H.264, AAC and animated WebP encoding. Set TRANSFUSION_BROWSER to the browser executable and FFMPEG to the encoder if necessary.

~~~sh
python scripts/brand_lettering.py
python scripts/produce_film_audio.py --v2
node scripts/render_film.mjs --v2
python scripts/check_film.py --v2
python scripts/check_docs.py
~~~

The [score source](../scripts/film_score_v2.py) generates the original mix and stems. The browser renderer streams frames to FFmpeg and exports the poster, thumbnail and animated preview. Audio is mapped explicitly from the standalone WAV. The wordmark and scene sources remain editable.

## Reference comparison

The [V2 audit](design/review/transfusion-film-v2-audit.md) and [QA](design/review/transfusion-film-v2-qa.md) describe the comparison and measurements. To recreate the local-only reference sheet with an authorized video file use the following command.

~~~sh
python scripts/compare_films.py --reference /path/to/reference.mp4 --out /path/outside/repo/comparison.png
~~~

The [V1 film](assets/transfusion-intro.mp4) remains available with its original assets and rendering option. Run the same production commands without the v2 flags for V1.

[Brand guidelines](design/brand-guidelines.md) · [Audio notes and listening checklist](design/audio-production-notes.md) · [Film credits](design/film-credits.md)
