#!/usr/bin/env python3
"""Capture a real translation and Blood typecheck for the README evidence image."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "docs/assets/terminal-capture.json"


def main():
    env = {**os.environ, "PYTHONUTF8": "1"}
    with TemporaryDirectory(prefix="tf-terminal-") as tmp:
        root = Path(tmp)
        source = "def square(x: int) -> int:\n    return x * x\n\nprint(square(int(input())))\n"
        (root/"square.py").write_text(source, encoding="utf-8")
        def run(args, cwd):
            return subprocess.check_output(args, cwd=cwd, env=env, stderr=subprocess.STDOUT,
                                           encoding="utf-8", timeout=120).strip()
        translation = run([sys.executable, str(ROOT/"bin/transfusion"), "translate",
                           "square.py", "port", "--app"], root)
        package = root/"port/port"
        checked = run(["blood", "check"], package)
        version = run(["blood", "--version"], package)
        record = dict(source=source.strip(), blood=(package/"port.blood").read_text(encoding="utf-8").strip(),
                      translation=translation, check=checked, compiler=version)
        DEST.write_text(json.dumps(record, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        print(f"Captured {DEST}")


if __name__ == "__main__":
    main()
