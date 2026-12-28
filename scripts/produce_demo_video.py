#!/usr/bin/env python3
"""Produce the original Transfusion demonstration film from real Blood execution.

Steps:
1. Translate a Python program to Blood via `transfusion translate --app`.
2. Compile the generated Blood using real `blood 0.0.25` (native or `r2b-e2e` container).
3. Run differential comparison (`transfusion compare`) against the compiled Blood binary.
4. Inject a controlled defect in `port.blood` (`*` -> `+`), recompile, and expose the mismatch.
5. Repair `port.blood`, recompile, and verify all cases pass again.
6. Render 8 distinct 1280x720 scenes via headless Edge/Chrome and encode:
   - `docs/assets/transfusion-demo.mp4` (32s, 16:9, 30fps, xfade transitions)
   - `docs/assets/transfusion-demo.webp` (animated WebP preview)
   - `docs/assets/transfusion-demo.png` (16:9 static fallback)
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
CONTAINER = "r2b-e2e:latest"


def run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*CLI, *args], cwd=cwd, capture_output=True, text=True, timeout=120)


def compile_blood(work: Path, port_dir: Path, out_name: str = "main") -> str:
    """Compile port/port/port.blood using native `blood` or `r2b-e2e:latest`."""
    rel = port_dir.relative_to(work).as_posix()
    if shutil.which("blood") and shutil.which("clang"):
        p = subprocess.run(["blood", "build", "--release", "main"], cwd=port_dir,
                           capture_output=True, text=True, timeout=120, check=True)
        if out_name != "main":
            (port_dir / out_name).write_bytes((port_dir / "main").read_bytes())
        return (p.stdout + p.stderr).strip()

    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("Need either native blood+clang or Docker image r2b-e2e:latest")
    cmd = (
        f"cd /work/{rel} && blood check && blood build --release main"
        + (f" && mv main {out_name}" if out_name != "main" else "")
    )
    p = subprocess.run(
        [docker, "run", "--rm", "-v", f"{work}:/work", CONTAINER, "sh", "-c", cmd],
        capture_output=True, text=True, timeout=120, check=True,
    )
    return (p.stdout + p.stderr).strip()


def run_blood_command(work: Path, port_dir: Path, bin_name: str) -> list[str]:
    if shutil.which("blood") and shutil.which("clang"):
        return [str(port_dir / bin_name)]
    rel = port_dir.relative_to(work).as_posix()
    return [shutil.which("docker") or "docker", "run", "--rm", "-i",
            "-v", f"{work}:/work", CONTAINER, f"/work/{rel}/{bin_name}"]


def capture_real_session() -> dict[str, str]:
    with TemporaryDirectory(prefix="tf-blood-film-") as tmp:
        work = Path(tmp).resolve()
        src = work / "square.py"
        src_text = "def square(x: int) -> int:\n    return x * x\n\nprint(square(int(input())))\n"
        src.write_text(src_text, encoding="utf-8")

        tr = run_cli(work, "translate", "square.py", "port", "--app")
        if tr.returncode != 0:
            raise RuntimeError(f"translate failed: {tr.stdout}\n{tr.stderr}")

        port_dir = work / "port/port"
        blood_file = port_dir / "port.blood"
        blood_code = blood_file.read_text(encoding="utf-8").strip()

        build_ok = compile_blood(work, port_dir, "main_ok")

        cases_file = work / "cases.jsonl"
        cases_file.write_text("0\n1\n3\n-4\n", encoding="utf-8")

        orig_cmd = [sys.executable, "square.py"]
        ok_cmd = run_blood_command(work, port_dir, "main_ok")
        initial_cmp = run_cli(work, "compare", "--cases", "cases.jsonl", "--", *orig_cmd, ":::", *ok_cmd)
        if initial_cmp.returncode != 0:
            raise RuntimeError(f"initial Blood comparison failed: {initial_cmp.stdout}\n{initial_cmp.stderr}")

        # Inject a controlled defect directly into generated Blood and recompile.
        buggy_code = blood_code.replace("(v_x * v_x)", "(v_x + v_x)")
        assert buggy_code != blood_code
        blood_file.write_text(buggy_code + "\n", encoding="utf-8")
        build_bug = compile_blood(work, port_dir, "main_bug")
        bug_cmd = run_blood_command(work, port_dir, "main_bug")
        mismatch_cmp = run_cli(work, "compare", "--cases", "cases.jsonl", "--", *orig_cmd, ":::", *bug_cmd)
        if mismatch_cmp.returncode != 1:
            raise RuntimeError(f"expected mismatch exit 1, got {mismatch_cmp.returncode}: {mismatch_cmp.stdout}")

        # Repair generated Blood, recompile, and re-verify.
        blood_file.write_text(blood_code + "\n", encoding="utf-8")
        build_fix = compile_blood(work, port_dir, "main_fixed")
        fix_cmd = run_blood_command(work, port_dir, "main_fixed")
        repaired_cmp = run_cli(work, "compare", "--cases", "cases.jsonl", "--", *orig_cmd, ":::", *fix_cmd)
        if repaired_cmp.returncode != 0:
            raise RuntimeError(f"repaired Blood comparison failed: {repaired_cmp.stdout}\n{repaired_cmp.stderr}")

        return {
            "python_source": src_text.strip(),
            "translate_out": tr.stdout.strip(),
            "blood_code": blood_code,
            "build_ok": build_ok,
            "initial_cmp": (initial_cmp.stdout + initial_cmp.stderr).strip(),
            "buggy_line": "return (v_x * v_x)  ->  return (v_x + v_x)",
            "build_bug": build_bug,
            "mismatch_out": (mismatch_cmp.stdout + mismatch_cmp.stderr).strip(),
            "build_fix": build_fix,
            "repaired_cmp": (repaired_cmp.stdout + repaired_cmp.stderr).strip(),
        }


def scene_html(step: str, title: str, subtitle: str, body_html: str, accent: str = "#dc2626") -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px; height: 720px; overflow: hidden;
    background: radial-gradient(circle at 85% 15%, #23090e 0%, #09090b 60%);
    color: #fafafa; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif;
    padding: 44px 56px; display: flex; flex-direction: column; justify-content: space-between;
  }}
  .top {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #27272a; padding-bottom: 18px; }}
  .kicker {{ font: 700 13px ui-monospace, Consolas, monospace; color: {accent}; letter-spacing: 2px; text-transform: uppercase; }}
  .brand {{ font: 700 14px ui-monospace, Consolas, monospace; color: #a1a1aa; letter-spacing: 1.5px; }}
  h1 {{ font-size: 40px; font-weight: 800; letter-spacing: -0.8px; margin-top: 6px; }}
  .sub {{ font-size: 18px; color: #a1a1aa; margin-top: 6px; }}
  .panel {{
    background: #101014; border: 1px solid #27272a; border-left: 4px solid {accent};
    border-radius: 12px; padding: 24px 28px; margin: 22px 0; flex: 1;
    display: flex; flex-direction: column; justify-content: center; gap: 14px;
  }}
  pre {{
    font: 16px/1.55 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    color: #e4e4e7; white-space: pre-wrap; word-break: break-word;
  }}
  .ok {{ color: #4ade80; font-weight: 700; }}
  .err {{ color: #f87171; font-weight: 700; }}
  .foot {{
    display: flex; justify-content: space-between; align-items: center;
    font: 600 14px ui-monospace, Consolas, monospace; color: #71717a;
    border-top: 1px solid #27272a; padding-top: 14px;
  }}
  .foot strong {{ color: #fafafa; }}
</style>
</head>
<body>
  <div class="top">
    <div>
      <div class="kicker">{html.escape(step)}</div>
      <h1>{html.escape(title)}</h1>
      <div class="sub">{html.escape(subtitle)}</div>
    </div>
    <div class="brand">TRANSFUSION · CODE IN. BLOOD OUT.</div>
  </div>
  <div class="panel">{body_html}</div>
  <div class="foot">
    <div><strong>Translate. Verify. Measure.</strong> · Real Blood 0.0.25 execution</div>
    <div>github.com/Neutron-0/transfusion</div>
  </div>
</body>
</html>"""


def build_scenes(data: dict[str, str]) -> list[tuple[str, float, str]]:
    return [
        ("01_intro", 3.5, scene_html(
            "TRANSFUSION", "Code in. Blood out.",
            "Translate existing code into Blood. Prove behavioral equivalence. Measure the port.",
            '<pre style="font-size:22px; color:#fafafa;">$ transfusion translate square.py port --app\n'
            '$ blood build --release main\n'
            '$ transfusion compare --cases cases.jsonl -- original ::: blood</pre>'
        )),
        ("02_source", 4.0, scene_html(
            "STEP 1 · SOURCE IN", "Original Python program (square.py)",
            "Standard Python input — translated without executing untrusted source.",
            f'<pre>{html.escape(data["python_source"])}</pre>'
        )),
        ("03_translate", 4.5, scene_html(
            "STEP 2 · BLOOD OUT", "Generated Blood package (port/port.blood)",
            "Transfusion emits readable, editable Blood with explicit types and I/O effects.",
            f'<pre class="ok">{html.escape(data["translate_out"])}</pre>'
            f'<pre>{html.escape(data["blood_code"])}</pre>'
        )),
        ("04_compile_verify", 4.5, scene_html(
            "STEP 3 · COMPILE & VERIFY", "Compiled with Blood 0.0.25 & compared",
            "Both original Python and the compiled Blood binary run on the same inputs.",
            f'<pre class="ok">{html.escape(data["build_ok"])}</pre>'
            f'<pre>{html.escape(data["initial_cmp"])}</pre>',
            accent="#22c55e",
        )),
        ("05_defect", 4.5, scene_html(
            "STEP 4 · CONTROLLED DEFECT", "Injecting a bug into port.blood",
            "Simulated regression in the generated Blood code, recompiled with blood 0.0.25.",
            f'<pre class="err">{html.escape(data["buggy_line"])}</pre>'
            f'<pre>{html.escape(data["build_bug"])}</pre>',
            accent="#ef4444",
        )),
        ("06_mismatch", 5.0, scene_html(
            "STEP 5 · DIFFERENTIAL MISMATCH", "Transfusion exposes and shrinks the failure",
            "Differential verification catches the exact diverging input between Python and Blood.",
            f'<pre class="err">{html.escape(data["mismatch_out"])}</pre>',
            accent="#ef4444",
        )),
        ("07_repair", 4.5, scene_html(
            "STEP 6 · REPAIRED & RE-VERIFIED", "Restored Blood passes all checks",
            "After fixing port.blood and recompiling, original and Blood match again.",
            f'<pre class="ok">{html.escape(data["build_fix"])}</pre>'
            f'<pre class="ok">{html.escape(data["repaired_cmp"])}</pre>',
            accent="#22c55e",
        )),
        ("08_outro", 3.5, scene_html(
            "TRANSFUSION", "Correctness is proven, not assumed.",
            "Translate. Verify. Measure. · MIT Licensed · Windows, macOS & Linux",
            '<pre style="font-size:20px;">  Code in.  ->  Blood out.\n'
            '  7 languages  ·  Differential shrinking  ·  Native &amp; Wasm</pre>'
        )),
    ]


def encode_with_ffmpeg(ffmpeg_cmd: list[str], frames_dir: Path, scenes: list[tuple[str, float, str]]) -> None:
    fade = 0.4
    inputs = []
    filters = []
    for i, (name, dur, _) in enumerate(scenes):
        inputs.extend(["-loop", "1", "-t", f"{dur:.2f}", "-i", str(frames_dir / f"{name}.png")])
        filters.append(f"[{i}:v]fps=30,format=yuv420p,setsar=1[v{i}]")

    cur = "[v0]"
    offset = scenes[0][1] - fade
    for i in range(1, len(scenes)):
        nxt = f"[v{i}]"
        out = f"[x{i}]" if i < len(scenes) - 1 else "[vout]"
        trans = ["fade", "slideleft", "wipeleft", "fade", "slideleft", "fade", "fade"][i - 1]
        filters.append(f"{cur}{nxt}xfade=transition={trans}:duration={fade}:offset={offset:.2f}{out}")
        cur = out
        offset += scenes[i][1] - fade

    filter_complex = ";".join(filters)
    mp4_name = "transfusion-demo.mp4"
    subprocess.run(
        [*ffmpeg_cmd, "-y", *inputs, "-filter_complex", filter_complex,
         "-map", "[vout]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(ASSETS / mp4_name)],
        check=True, timeout=180,
    )
    webp_name = "transfusion-demo.webp"
    subprocess.run(
        [*ffmpeg_cmd, "-y", "-i", str(ASSETS / mp4_name),
         "-vf", "fps=12,scale=960:-1:flags=lanczos", "-loop", "0",
         "-compression_level", "4", "-q:v", "70", str(ASSETS / webp_name)],
        check=True, timeout=180,
    )


def summary_still_html(data: dict[str, str]) -> str:
    """Clean 4-panel 1280x720 workflow still for README static fallback."""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1280px; height: 720px; overflow: hidden;
    background: #0b0b0e; color: #fafafa;
    font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif;
    padding: 26px 44px; display: grid; grid-template-rows: auto 1fr auto; gap: 14px;
  }}
  header {{ display: flex; justify-content: space-between; align-items: baseline; border-bottom: 1px solid #27272a; padding-bottom: 12px; }}
  .title {{ font-size: 24px; font-weight: 800; letter-spacing: -0.4px; }}
  .sub {{ font: 600 13px ui-monospace, Consolas, monospace; color: #a1a1aa; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; gap: 14px; min-height: 0; }}
  .card {{
    background: #121216; border: 1px solid #27272a; border-radius: 10px;
    padding: 16px 20px; display: flex; flex-direction: column; gap: 8px;
  }}
  .card.ok {{ border-left: 4px solid #22c55e; }}
  .card.err {{ border-left: 4px solid #ef4444; background: #160c0f; }}
  .kicker {{ font: 700 11px ui-monospace, Consolas, monospace; color: #a1a1aa; letter-spacing: 1.4px; }}
  .card.ok .kicker {{ color: #4ade80; }}
  .card.err .kicker {{ color: #f87171; }}
  pre {{ font: 13.5px/1.45 ui-monospace, Consolas, monospace; color: #e4e4e7; white-space: pre-wrap; word-break: break-word; }}
  footer {{ display: flex; justify-content: space-between; font: 600 13px ui-monospace, Consolas, monospace; color: #71717a; border-top: 1px solid #27272a; padding-top: 12px; }}
</style>
</head>
<body>
  <header>
    <div class="title">TRANSFUSION · End-to-End Blood 0.0.25 Verification</div>
    <div class="sub">Code in. Blood out. · Translate. Verify. Measure.</div>
  </header>
  <main class="grid">
    <section class="card">
      <div class="kicker">01 · SOURCE IN (PYTHON) &amp; GENERATED BLOOD</div>
      <pre>{html.escape(data["python_source"])}</pre>
      <pre style="color:#a1a1aa; margin-top:4px;">{html.escape(data["blood_code"][:210])}...</pre>
    </section>
    <section class="card ok">
      <div class="kicker">02 · COMPILE WITH BLOOD 0.0.25 &amp; VERIFY</div>
      <pre style="color:#4ade80;">{html.escape(data["build_ok"])}</pre>
      <pre>{html.escape(data["initial_cmp"])}</pre>
    </section>
    <section class="card err">
      <div class="kicker">03 · CONTROLLED DEFECT &amp; DIFFERENTIAL MISMATCH</div>
      <pre style="color:#fca5a5;">{html.escape(data["buggy_line"])}</pre>
      <pre>{html.escape(data["mismatch_out"])}</pre>
    </section>
    <section class="card ok">
      <div class="kicker">04 · REPAIRED BLOOD &amp; RE-VERIFICATION</div>
      <pre style="color:#4ade80;">{html.escape(data["build_fix"])}</pre>
      <pre>{html.escape(data["repaired_cmp"])}</pre>
    </section>
  </main>
  <footer>
    <div>Real CLI &amp; Blood 0.0.25 compiler capture (no fabricated output)</div>
    <div>github.com/Neutron-0/transfusion</div>
  </footer>
</body>
</html>"""


def main() -> int:
    data = capture_real_session()
    (ASSETS / "demo-capture.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    browser = next(
        (p for p in [
            shutil.which("msedge"),
            shutil.which("chrome"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ] if p and Path(p).is_file()),
        None,
    )
    if not browser:
        raise RuntimeError("Headless Edge/Chrome is required to render storyboard frames")

    scenes = build_scenes(data)
    with TemporaryDirectory(prefix="tf-frames-") as tmp:
        frames = Path(tmp)
        for name, _, markup in scenes:
            html_file = frames / f"{name}.html"
            png_file = frames / f"{name}.png"
            html_file.write_text(markup, encoding="utf-8")
            subprocess.run(
                [browser, "--headless", "--disable-gpu", "--window-size=1280,720",
                 f"--screenshot={png_file}", html_file.resolve().as_uri()],
                check=True, timeout=30,
            )
        summary_html = frames / "summary.html"
        summary_html.write_text(summary_still_html(data), encoding="utf-8")
        subprocess.run(
            [browser, "--headless", "--disable-gpu", "--window-size=1280,720",
             f"--screenshot={ASSETS / 'transfusion-demo.png'}", summary_html.resolve().as_uri()],
            check=True, timeout=30,
        )
        print(f"Rendered {len(scenes)} scenes and {ASSETS / 'transfusion-demo.png'}")

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            try:
                import imageio_ffmpeg
                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                ffmpeg = None
        has_docker_ffmpeg = bool(
            shutil.which("docker")
            and subprocess.run(
                ["docker", "image", "inspect", "jrottenberg/ffmpeg:6.1-alpine"],
                capture_output=True,
            ).returncode == 0
        )
        if ffmpeg:
            encode_with_ffmpeg([ffmpeg], frames, scenes)
            print("Encoded transfusion-demo.mp4 and transfusion-demo.webp")
        elif has_docker_ffmpeg:
            # Mount both frames and ASSETS via /work
            docker_cmd = [
                "docker", "run", "--rm",
                "-v", f"{frames}:/frames",
                "-v", f"{ASSETS}:/assets",
                "jrottenberg/ffmpeg:6.1-alpine",
            ]
            # Rewrite paths for container
            fade = 0.4
            inputs, filters = [], []
            for i, (name, dur, _) in enumerate(scenes):
                inputs.extend(["-loop", "1", "-t", f"{dur:.2f}", "-i", f"/frames/{name}.png"])
                filters.append(f"[{i}:v]fps=30,format=yuv420p,setsar=1[v{i}]")
            cur = "[v0]"
            offset = scenes[0][1] - fade
            for i in range(1, len(scenes)):
                nxt = f"[v{i}]"
                out = f"[x{i}]" if i < len(scenes) - 1 else "[vout]"
                trans = ["fade", "slideleft", "wipeleft", "fade", "slideleft", "fade", "fade"][i - 1]
                filters.append(f"{cur}{nxt}xfade=transition={trans}:duration={fade}:offset={offset:.2f}{out}")
                cur = out
                offset += scenes[i][1] - fade
            subprocess.run(
                [*docker_cmd, "-y", *inputs, "-filter_complex", ";".join(filters),
                 "-map", "[vout]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", "/assets/transfusion-demo.mp4"],
                check=True, timeout=180,
            )
            subprocess.run(
                [*docker_cmd, "-y", "-i", "/assets/transfusion-demo.mp4",
                 "-vf", "fps=12,scale=960:-1:flags=lanczos", "-loop", "0",
                 "-compression_level", "4", "-q:v", "70", "/assets/transfusion-demo.webp"],
                check=True, timeout=180,
            )
            print("Encoded transfusion-demo.mp4 and transfusion-demo.webp")
        else:
            print("ffmpeg not found locally; saved real Blood capture (demo-capture.json) and 16:9 PNG fallback.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
