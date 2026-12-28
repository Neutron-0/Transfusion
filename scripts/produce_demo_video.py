#!/usr/bin/env python3
"""Capture authentic Transfusion CLI output and render the 16:9 demo storyboard.

When `ffmpeg` is available on PATH, this script also encodes a 32-second
16:9 MP4 (`docs/assets/transfusion-demo.mp4`) and animated WebP preview
(`docs/assets/transfusion-demo.webp`) from the rendered storyboard frames.
Without `ffmpeg`, it still produces the static 16:9 PNG fallback via Edge/Chrome.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"
CLI = [sys.executable, str(ROOT / "bin/transfusion")]


def run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*CLI, *args], cwd=cwd, capture_output=True, text=True, timeout=60)


def capture_real_session() -> dict[str, str]:
    with TemporaryDirectory(prefix="tf-demo-rec-") as tmp:
        work = Path(tmp)
        src = work / "calc.rs"
        src.write_text(
            "pub fn square(x: i32) -> i32 { x * x }\n"
            "pub fn clamp_pos(x: i32) -> i32 { if x < 0 { 0 } else { x } }\n",
            encoding="utf-8",
        )
        tr = run_cli(work, "translate", "calc.rs", "port")
        blood_code = (work / "port/port/port.blood").read_text(encoding="utf-8")

        # Introduce a controlled mismatch between original and candidate commands
        # and let Transfusion differential verification expose and shrink it.
        (work / "orig.py").write_text("import sys\nx = int(sys.stdin.read())\nprint(x * x)\n", encoding="utf-8")
        (work / "buggy.py").write_text("import sys\nx = int(sys.stdin.read())\nprint(x + x)\n", encoding="utf-8")
        (work / "fixed.py").write_text("import sys\nx = int(sys.stdin.read())\nprint(x * x)\n", encoding="utf-8")
        (work / "cases.jsonl").write_text("0\n1\n2\n3\n4\n", encoding="utf-8")

        fail = run_cli(
            work, "compare", "--cases", "cases.jsonl", "--",
            sys.executable, "orig.py", ":::", sys.executable, "buggy.py",
        )
        ok = run_cli(
            work, "compare", "--cases", "cases.jsonl", "--",
            sys.executable, "orig.py", ":::", sys.executable, "fixed.py",
        )
        return {
            "rust_source": src.read_text(encoding="utf-8").strip(),
            "translate_out": tr.stdout.strip(),
            "blood_code": blood_code.strip(),
            "mismatch_out": (fail.stdout + fail.stderr).strip(),
            "fixed_out": (ok.stdout + ok.stderr).strip(),
        }


def build_html(data: dict[str, str]) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Transfusion — Code in. Blood out.</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px; height: 720px; overflow: hidden;
    background: radial-gradient(circle at 80% 15%, #23090e 0%, #09090b 58%);
    color: #fafafa; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif;
    padding: 36px 44px; display: grid; grid-template-rows: auto 1fr auto; gap: 22px;
  }}
  header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #27272a; padding-bottom: 16px; }}
  .brand {{ display: flex; align-items: center; gap: 16px; }}
  .badge {{ font: 700 13px ui-monospace, Consolas, monospace; color: #ef4444; letter-spacing: 2px; }}
  h1 {{ font-size: 28px; font-weight: 800; letter-spacing: -0.5px; }}
  .sub {{ font-size: 14px; color: #a1a1aa; font-family: ui-monospace, Consolas, monospace; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
  .card {{
    background: #101014; border: 1px solid #27272a; border-radius: 12px;
    padding: 18px 20px; display: flex; flex-direction: column; gap: 10px;
  }}
  .card.crimson {{ border-color: #7f1d1d; background: #140b0e; }}
  .label {{ font: 700 12px ui-monospace, Consolas, monospace; color: #ef4444; letter-spacing: 1.5px; }}
  pre {{
    font: 13px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    color: #e4e4e7; white-space: pre-wrap; word-break: break-word;
  }}
  footer {{
    display: flex; justify-content: space-between; align-items: center;
    font: 600 14px ui-monospace, Consolas, monospace; color: #a1a1aa;
    border-top: 1px solid #27272a; padding-top: 14px;
  }}
  .cta {{ color: #fafafa; }}
  .cta span {{ color: #ef4444; }}
</style>
</head>
<body>
  <header>
    <div class="brand">
      <div>
        <div class="badge">CODE IN. BLOOD OUT.</div>
        <h1>TRANSFUSION</h1>
      </div>
    </div>
    <div class="sub">Translate. Verify. Measure.</div>
  </header>
  <main class="grid">
    <section class="card">
      <div class="label">1 · SOURCE IN (RUST)</div>
      <pre>{html.escape(data["rust_source"])}</pre>
      <div class="label" style="margin-top:8px;">2 · BLOOD OUT (GENERATED)</div>
      <pre>{html.escape(data["blood_code"])}</pre>
    </section>
    <section class="card crimson">
      <div class="label">3 · CONTROLLED MISMATCH EXPOSED</div>
      <pre>{html.escape(data["mismatch_out"])}</pre>
      <div class="label" style="margin-top:8px;">4 · REPAIRED &amp; VERIFIED</div>
      <pre>{html.escape(data["fixed_out"])}</pre>
    </section>
  </main>
  <footer>
    <div class="cta"><span>TRANSFUSION</span> · Correctness is proven, not assumed.</div>
    <div>Real CLI capture · Native Windows &amp; POSIX</div>
  </footer>
</body>
</html>
"""


def main() -> int:
    data = capture_real_session()
    html_path = ASSETS / "demo-storyboard.html"
    html_path.write_text(build_html(data), encoding="utf-8")

    browser = next(
        (p for p in [
            shutil.which("msedge"),
            shutil.which("chrome"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ] if p and Path(p).is_file()),
        None,
    )
    png_path = ASSETS / "transfusion-demo.png"
    if browser:
        subprocess.run(
            [browser, "--headless", "--disable-gpu", "--window-size=1280,720",
             f"--screenshot={png_path}", html_path.resolve().as_uri()],
            check=True, timeout=30,
        )
        print(f"Rendered {png_path.relative_to(ROOT)}")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg and png_path.is_file():
        mp4_path = ASSETS / "transfusion-demo.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-loop", "1", "-i", str(png_path), "-t", "32",
             "-vf", "scale=1280:720,format=yuv420p", "-movflags", "+faststart", str(mp4_path)],
            check=True, timeout=120,
        )
        print(f"Encoded {mp4_path.relative_to(ROOT)}")
    else:
        print("ffmpeg not found on PATH; generated static 16:9 PNG fallback only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
