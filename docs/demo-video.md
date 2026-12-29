# Transfusion introduction production

[58-second film](assets/transfusion-intro.mp4) · [Animated preview](assets/transfusion-intro.webp) · [Poster](assets/transfusion-intro-poster.png) · [Thumbnail](assets/transfusion-intro-thumbnail.png)

## Sequence

The [production blueprint](design/blood-film-production-blueprint.md) sets the scene boundaries. The renderer uses the following timing.

| Time | Scene |
| --- | --- |
| 00–05 | Source |
| 05–10 | Transfusion wordmark |
| 10–18 | Translation |
| 18–25 | Native build capture |
| 25–32 | Sampled verification |
| 32–39 | Controlled mismatch |
| 39–45 | Reduced counterexample |
| 45–51 | Repair and recheck |
| 51–58 | Identity and taglines |

## Evidence

The film uses the [recorded native session](assets/demo-capture.json). The source is a Python square function. The controlled mutation replaces multiplication with addition. The recorded comparison reports expected 1 and actual 2, with a one-byte counterexample reduced to one byte. The result covers four inputs.

The [fresh VM evidence](assets/film-vm-evidence.json) contains the real translation, Blood check, VM tests against Python, mismatch, probes at 0 and 1, and repaired tests. The local native build could not be repeated because Clang was unavailable. The recorded native session remains the source of the native build messages.

## Reproduce

Use Python 3.11+, Node 24+, Chromium or Edge, and FFmpeg with H.264, AAC and animated WebP encoding. Set TRANSFUSION_BROWSER to the browser executable if necessary and FFMPEG to the encoder path if needed.

~~~sh
python scripts/brand_lettering.py
python scripts/produce_film_audio.py
node scripts/render_film.mjs
python scripts/check_film.py
python scripts/check_docs.py
~~~

The browser renderer samples [scene.js](film/scene.js) at 30 fps and streams frames to FFmpeg. It exports the poster, thumbnail, animated preview, logo PNGs and social PNG. The wordmark outlines and timing are editable in the source files. Rendering uses the installed system serif and monospace fonts.

To refresh the native evidence with Blood 0.0.25, Clang and platform linker support installed, choose a new output path.

~~~sh
python scripts/capture_film.py --out new-native-capture.json
python scripts/capture_film.py --vm --out new-vm-capture.json
~~~

The VM option requires Blood on PATH and executes the generated pure function. Review fresh captures before replacing the committed evidence.

## Production records

[Brand guidelines](design/brand-guidelines.md) · [Audio production notes and listening checklist](design/audio-production-notes.md) · [Film credits](design/film-credits.md) · [Third-party notices](../THIRD_PARTY.md)

The earlier 48-second film and its preview remain available as historical assets. The introduction above is the current release.
