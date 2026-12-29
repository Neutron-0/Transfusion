#!/usr/bin/env python3
"""Local CI runner: runs the full test suite including Docker tests and fails if any Docker test is skipped."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    env = os.environ.copy()
    image = env.get("TRANSFUSION_SANDBOX_IMAGE") or "tf-sandbox-clean:latest"
    env["TRANSFUSION_SANDBOX_IMAGE"] = image

    if not env.get("BLOOD"):
        win_blood = ROOT.parent / "tools" / "blood" / "bin" / "blood.exe"
        if win_blood.is_file():
            env["BLOOD"] = str(win_blood)

    inspect = subprocess.run(
        ["docker", "image", "inspect", image],
        capture_output=True, text=True, timeout=15,
    )
    if inspect.returncode != 0:
        print(f"ERROR: Docker sandbox image {image!r} is unavailable: {inspect.stderr.strip()}", file=sys.stderr)
        return 1

    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    combined = proc.stdout + proc.stderr
    print(combined, end="" if combined.endswith("\n") else "\n")

    docker_skips = [
        ln.strip() for ln in combined.splitlines()
        if "skipped" in ln.lower() and "docker" in ln.lower()
    ]
    if docker_skips:
        print(f"ERROR: {len(docker_skips)} Docker test(s) were skipped:", file=sys.stderr)
        for ln in docker_skips:
            print(f"  {ln}", file=sys.stderr)
        return 1

    m = re.search(r"Ran (\d+) tests", combined)
    if not m or int(m.group(1)) == 0:
        print("ERROR: no tests ran", file=sys.stderr)
        return 1

    if proc.returncode != 0:
        return proc.returncode

    print(f"LOCAL CI PASSED: image={image}, total_tests={m.group(1)}, docker_skips=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
