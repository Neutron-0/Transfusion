#!/usr/bin/env python3
"""Short demo of `transfusion convert`: one working all-Blood CLI app + one blocked example."""
from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.rust_cli_convert import convert_cli_crate


def main() -> int:
    with TemporaryDirectory(prefix="tf-demo-convert-") as tmp:
        tmp_dir = Path(tmp)
        ok_src = ROOT / "examples" / "cli_held_out" / "text_wc"
        ok_res = convert_cli_crate(ok_src, tmp_dir / "text_wc_blood")
        print(f"=== Convert OK: {ok_src.name} ===")
        print(f"  status={ok_res['status']}  build_ok={ok_res.get('build_ok')}  fns={ok_res.get('functions_total')}")
        print(f"  helpers={', '.join(ok_res.get('helpers_used', []))}")

        bad_src = tmp_dir / "blocked_demo"
        (bad_src / "src").mkdir(parents=True)
        (bad_src / "Cargo.toml").write_text('[package]\nname = "blocked_demo"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
        (bad_src / "src" / "main.rs").write_text("unsafe fn raw(p: *const u8) -> u8 { *p }\nfn main() {}\n", encoding="utf-8")
        bad_res = convert_cli_crate(bad_src, tmp_dir / "blocked_blood")
        print("\n=== Convert Blocked: blocked_demo ===")
        for b in bad_res.get("blockers") or []:
            print(f"  - [{b['kind']}] {b['file']}:{b['line']}: {b['reason']}")
            print(f"    rewrite: {b['rewrite']}")
    return 0 if ok_res.get("status") == "ok" and bad_res.get("status") == "blocked" else 1


if __name__ == "__main__":
    raise SystemExit(main())
