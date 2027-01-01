#!/usr/bin/env python3
"""60-second live demo: convert `adimsaenko/eip55-checksum` to Blood and check the result."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.rust_cli_convert import convert_cli_crate


def _ensure_eip55(cache_dir: Path) -> Path:
    dest = cache_dir / "adimsaenko__eip55-checksum"
    if not dest.is_dir():
        cache_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/adimsaenko/eip55-checksum.git", str(dest)],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        )
    return dest


def main() -> int:
    t0 = time.monotonic()
    src_dir = _ensure_eip55(ROOT / ".cache" / "outside_dev")
    with TemporaryDirectory(prefix="tf-demo-eip55-") as tmp:
        out_dir = Path(tmp) / "eip55_blood"
        print("=== 1. CONVERT (transfusion convert adimsaenko/eip55-checksum) ===")
        res = convert_cli_crate(src_dir, out_dir)
        print(f"Status: {res.get('status')} | build_ok: {res.get('build_ok')} | functions: {res.get('functions_total', res.get('fn_count', 0))}")
        if res.get("status") != "ok":
            for b in res.get("blockers") or []:
                print(f"  - [{b.get('kind')}] {b.get('file')}:{b.get('line')}: {b.get('reason')}")
            return 1

        print("\n=== 2. GENERATED BLOOD OUTPUT (first 30 lines of main.blood) ===")
        blood_file = out_dir / "main.blood"
        if not blood_file.is_file():
            candidates = sorted(out_dir.glob("*.blood"))
            blood_file = candidates[0] if candidates else blood_file
        lines = blood_file.read_text(encoding="utf-8").splitlines()
        print("\n".join(lines[:30]))
        print(f"... ({len(lines)} lines total in {blood_file.name})")

        elapsed = time.monotonic() - t0
        print(f"\nDemo completed in {elapsed:.1f}s (budget: 60.0s)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
