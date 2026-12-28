# Transfusion Demonstration Media

The Transfusion demonstration assets are produced from **real Transfusion translation and real `blood 0.0.25` compilation and execution** via [`scripts/produce_demo_video.py`](../scripts/produce_demo_video.py). Zero terminal output is fabricated.

## What `produce_demo_video.py` Executes

1. **Translate**: Runs `transfusion translate square.py port --app` to emit `port/port/port.blood`.
2. **Compile & Verify**: Compiles `port.blood` using `blood 0.0.25` (`blood check && blood build --release main`, natively when `blood` + `clang` are on `PATH`, or via the `r2b-e2e:latest` container) and compares `python square.py` against the compiled Blood binary via `transfusion compare`.
3. **Controlled Defect**: Modifies `(v_x * v_x)` to `(v_x + v_x)` inside `port/port/port.blood`, recompiles with `blood 0.0.25`, and runs `transfusion compare` to expose and shrink the mismatch.
4. **Repair & Re-verify**: Restores `(v_x * v_x)` in `port/port/port.blood`, recompiles, and verifies all inputs match.
5. **Render**: Renders 8 distinct 1280×720 (16:9) storyboard scenes in headless Edge/Chrome and saves:
   - [`docs/assets/demo-capture.json`](assets/demo-capture.json): Raw captured compiler and CLI outputs.
   - [`docs/assets/transfusion-demo.png`](assets/transfusion-demo.png): 1280×720 (16:9) static fallback.
   - `docs/assets/transfusion-demo.mp4` and `docs/assets/transfusion-demo.webp`: Encoded with 30fps `xfade` transitions when `ffmpeg` is available locally.

## Encoding the MP4 & WebP Locally

`ffmpeg` is not installed on the current Windows build host (and outbound Docker Hub pulls are blocked on this network), so the repository commits the verified `demo-capture.json` and 16:9 `transfusion-demo.png` fallback. On any machine with `ffmpeg` installed:

```powershell
winget install Gyan.FFmpeg
python scripts/produce_demo_video.py
```
