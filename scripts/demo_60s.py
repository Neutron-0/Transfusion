#!/usr/bin/env python3
"""60-second live demo: analyze, convert, verify, and show one blocked function."""
from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.cli import main as cli_main


def main() -> int:
    t0 = time.monotonic()
    with TemporaryDirectory(prefix="tf-demo-60s-") as tmp:
        base = Path(tmp)
        crate = base / "demo_crate"
        (crate / "src").mkdir(parents=True)
        (crate / "Cargo.toml").write_text(
            '[package]\nname = "demo_crate"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (crate / "src" / "lib.rs").write_text(
            """
pub fn is_binary_content(bytes: &[u8]) -> bool {
    let mut i: usize = 0;
    let limit = if bytes.len() < 8192 { bytes.len() } else { 8192 };
    while i < limit {
        if bytes[i] == 0 {
            return true;
        }
        i += 1;
    }
    false
}

pub fn sum_positive(xs: &[i32]) -> i32 {
    xs.iter().copied().filter(|&x| x > 0).sum()
}

pub fn blocked_fs_read(path: &std::path::Path) -> usize {
    let _ = path;
    0
}
""",
            encoding="utf-8",
        )
        out_dir = base / "ported_pkg"

        print("=== 1. ANALYZE (transfusion analyze) ===")
        rc1 = cli_main(["analyze", str(crate)])
        if rc1 != 0:
            return rc1

        print("\n=== 2. CONVERT & VERIFY (transfusion port --out) ===")
        rc2 = cli_main(["port", str(crate), "--out", str(out_dir)])
        if rc2 != 0:
            return rc2

        print("\n=== 3. GENERATED BLOOD PACKAGE (demo_crate.blood) ===")
        print((out_dir / "demo_crate.blood").read_text(encoding="utf-8").strip())

        elapsed = time.monotonic() - t0
        print(f"\nDemo completed in {elapsed:.1f}s (budget: 60.0s)")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
