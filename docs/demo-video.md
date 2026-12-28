# Transfusion Demonstration Media

The Transfusion demonstration film is produced from **real Transfusion translation and real `blood 0.0.25` compilation and execution** via [`scripts/produce_demo_video.py`](../scripts/produce_demo_video.py). Zero terminal output is fabricated.

## Generated Assets

- [`docs/assets/transfusion-demo.mp4`](assets/transfusion-demo.mp4): 32-second 1280×720 (16:9, 30 fps, H.264) multi-scene animated film with `xfade` transitions.
- [`docs/assets/transfusion-demo.webp`](assets/transfusion-demo.webp): Animated 960×540 (12 fps) WebP preview for README embedding.
- [`docs/assets/transfusion-demo.png`](assets/transfusion-demo.png): 1280×720 (16:9) 4-panel static fallback.
- [`docs/assets/demo-capture.json`](assets/demo-capture.json): Raw captured compiler and `transfusion compare` outputs.

## What `produce_demo_video.py` Executes

1. **Translate**: Runs `transfusion translate square.py port --app` to emit `port/port/port.blood`.
2. **Compile & Verify**: Compiles `port.blood` using `blood 0.0.25` (`blood check && blood build --release main`, natively when `blood` + `clang` are on `PATH`, or via `r2b-e2e:latest`) and compares `python square.py` against the compiled Blood binary via `transfusion compare`.
3. **Controlled Defect**: Modifies `(v_x * v_x)` to `(v_x + v_x)` inside `port/port/port.blood`, recompiles with `blood 0.0.25`, and runs `transfusion compare` to expose and shrink the mismatch (`Expected 1, got 2`).
4. **Repair & Re-verify**: Restores `(v_x * v_x)` in `port/port/port.blood`, recompiles, and verifies all inputs match.
5. **Render & Encode**: Renders 8 distinct 1280×720 scenes plus the 4-panel summary still in headless Edge/Chrome, then encodes the MP4 and animated WebP using `ffmpeg` (native `PATH` or `imageio-ffmpeg`).

## Reproducing Locally

```powershell
python -m pip install --user imageio-ffmpeg
python scripts/produce_demo_video.py
```
