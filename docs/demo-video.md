# Transfusion introduction production

## V3.1

[Film](assets/transfusion-intro-v3.1.mp4) · [Preview](assets/transfusion-intro-v3.1.webp) · [Poster](assets/transfusion-intro-v3.1-poster.png) · [Soundtrack](assets/transfusion-intro-v3.1-soundtrack.wav)

The [refinement audit](design/review/transfusion-film-v3.1-refinement-audit.md),
[sync map](design/transfusion-film-v3.1-sync-map.md) and
[QA](design/review/transfusion-film-v3.1-qa.md) record the motion and sound pass.
V3 remains available below. V3.1 uses the same captured Blood VM evidence and
wordmark. The shared timeline controls the score, shot boundaries and animation
cues in [scene-v3.js](film/scene-v3.js).

Use Python 3.11+, Node 24+, Edge or Chromium and FFmpeg with H.264, AAC and
animated WebP. Set TRANSFUSION_BROWSER to the browser executable if needed.
Run from the repository root.

~~~sh
python scripts/film_timeline_v31.py
python scripts/write_film_sync_v31.py
python scripts/film_score_v31.py
node scripts/render_film.mjs --v31
python scripts/make_film_review_v31.py
python scripts/check_film_v31.py
python scripts/inspect_film_audio.py docs/assets/transfusion-intro-v3.1.mp4 docs/assets/transfusion-intro-v3.1-soundtrack.wav --out docs/design/review/transfusion-v31-pcm.json
~~~

The renderer writes frames to .lab/v31-frames, maps the standalone WAV
explicitly and creates the MP4, poster, thumbnail and animated preview.
The score script also writes editable music and effects stems. For a local-only
reference comparison, use an authorized reference file and an output path
outside the repository.

~~~sh
python scripts/compare_films.py --v31 --reference /path/to/reference.mp4 --out /path/outside/repo/comparison.png
~~~

## V3

[Film](assets/transfusion-intro-v3.mp4) · [Preview](assets/transfusion-intro-v3.webp) · [Poster](assets/transfusion-intro-v3-poster.png) · [Soundtrack](assets/transfusion-intro-v3-soundtrack.wav)

The [treatment](design/transfusion-film-v3-treatment.md), [storyboard](design/transfusion-film-v3-storyboard.md), [motion language](design/motion-language.md) and [QA](design/review/transfusion-film-v3-qa.md) describe the 41.25 s edit. The [scene source](film/scene-v3.js) uses projected text planes and a shared beat clock. The [capture script](../scripts/capture_film_v3.py) runs Transfusion, Blood VM tests and the integer reducer. The [score source](../scripts/film_score_v3.py) generates the mix and stems.

Use Python 3.11+, Node 24+, Edge or Chromium, FFmpeg with H.264, AAC and animated WebP, and Blood 0.0.25 for a fresh capture. Set `TRANSFUSION_BROWSER` and `FFMPEG` when needed. Put `blood` on PATH. Capture to a new filename and review it before replacing the committed evidence.

~~~sh
python scripts/capture_film_v3.py --out .lab/new-v3-evidence.json
python scripts/film_score_v3.py
node scripts/render_film.mjs --v3 --keyframes
node scripts/render_film.mjs --v3
python scripts/check_film_v3.py
~~~

The renderer writes intermediate JPEG frames to `.lab/v3-frames` and encodes them at 24 fps. It maps the standalone WAV explicitly. Use `PYTHONUTF8=1` for the documentation checks on Windows. Native compilation requires Clang and SDK libraries; the recorded demonstration uses the Blood VM.

For a local comparison with the user-supplied reference, run the following with paths appropriate to the machine.

~~~sh
python scripts/compare_films.py --v3 --reference /path/to/reference.mp4 --out /path/outside/repo/comparison.png
~~~

## V2 and V1

[V2 film](assets/transfusion-intro-v2.mp4) · [Preview](assets/transfusion-intro-v2.webp) · [Poster](assets/transfusion-intro-v2-poster.png) · [Soundtrack](assets/transfusion-intro-v2-soundtrack.wav)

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
