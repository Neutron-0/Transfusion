#!/usr/bin/env python3
"""Compatibility entry point for the current Transfusion film production pipeline."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
subprocess.run([sys.executable, str(ROOT / "scripts/produce_film_audio.py")], cwd=ROOT, check=True)
subprocess.run(["node", str(ROOT / "scripts/render_film.mjs")], cwd=ROOT, check=True)
