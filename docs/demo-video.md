# Transfusion launch film

[Full film](assets/transfusion-film.mp4) · [Poster](assets/transfusion-film-poster.png) · [Animated preview](assets/transfusion-film-preview.webp)

The 48-second film uses a deterministic Canvas scene renderer and an original synthesized stereo score. The displayed source, compiler messages and comparison results come from the [recorded Blood 0.0.25 session](assets/demo-capture.json). The square example checks four inputs. The recorded mismatch is `Expected 1, got 2` after changing multiplication to addition.

## Storyboard

| Time | Scene | Motion and sound |
| --- | --- | --- |
| 00–06 | Same code, same behaviour? | A comparison line draws across the stage. Sparse notes establish the four-note cell. |
| 06–14 | Translate | Source and generated Blood are revealed in reading order. A pulse and short ticks enter. |
| 14–22 | Build, run, compare | Paired tracks fill in sequence beside the recorded compiler output. |
| 22–29 | Introduce a defect | The changed operator and recorded mismatch take focus. A short low accent marks the failure. |
| 29–35 | Reduce | The counterexample and observed values remain on screen as the arrangement thins. |
| 35–42 | Repair | The restored expression and recheck appear. The score resolves upward. |
| 42–48 | Identity | The registration mark and wordmark settle into the closing frame. |

## Reproduce

Use Python 3.11+, Node 24+, FFmpeg with H.264, AAC and WebP support, and Chromium or Edge. Set `TRANSFUSION_BROWSER` to the browser executable and optionally `FFMPEG` to the FFmpeg executable.

```sh
python scripts/produce_film_audio.py
node scripts/render_film.mjs
python scripts/check_film.py
```

The renderer samples [scene.js](film/scene.js) at 30 frames per second, streams frames to FFmpeg and creates the poster and preview. It reads the committed capture, so rendering requires no Blood installation. To refresh the evidence, use a trusted Blood 0.0.25 installation with its native compiler toolchain.

```sh
python scripts/capture_film.py --out new-capture.json
```

Review the new capture before replacing `docs/assets/demo-capture.json`. The capture command refuses to overwrite an existing file. Native compilation requires Clang and platform linker support.

The separate [terminal capture](assets/terminal-capture.json) records a local translation and `blood check`. Refresh it with `python scripts/capture_terminal.py` when Blood is on the path, then run `python scripts/brand_system.py` to rebuild the evidence illustration.

## Audio and credits

The music, effects and mix are original procedural synthesis from [produce_film_audio.py](../scripts/produce_film_audio.py). The [music](assets/film-audio/music.wav), [effects](assets/film-audio/effects.wav) and [mix](assets/film-audio/mix.wav) are stereo 48 kHz PCM. No external recordings or samples are used. The mix is encoded to AAC in the film. See [film credits](design/film-credits.md) and [third-party notices](../THIRD_PARTY.md).
