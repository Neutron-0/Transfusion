# Transfusion Demonstration Media

The Transfusion demonstration assets are generated from **real CLI execution** via [`scripts/produce_demo_video.py`](../scripts/produce_demo_video.py) (no fabricated terminal output).

## Generated Assets

- [`docs/assets/transfusion-demo.png`](assets/transfusion-demo.png): 1280×720 (16:9) static fallback rendered from live Transfusion CLI output.
- [`docs/assets/demo-storyboard.html`](assets/demo-storyboard.html): Reproducible HTML storyboard containing the captured Rust source, generated Blood code, mismatch failure, and repaired pass.
- [`src/transfusion/demo.html`](../src/transfusion/demo.html): Self-contained interactive Pixelmatch Wasm demonstration (`transfusion demo`).

## Producing the MP4 & WebP Video on Windows

`ffmpeg` is not installed on the build host used for this overhaul, so only the static 16:9 PNG fallback and interactive HTML demo are committed. To encode the 32-second 16:9 MP4 (`docs/assets/transfusion-demo.mp4`) on Windows:

```powershell
winget install Gyan.FFmpeg
python scripts/produce_demo_video.py
```
