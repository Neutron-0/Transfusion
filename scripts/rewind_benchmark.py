#!/usr/bin/env python3
"""Reproduce the honest verified Rust-to-Blood count on Neutron-0/rewind."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from crate_coverage import evaluate_crate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rewind", type=Path, default=ROOT.parent / "rewind")
    args = parser.parse_args(argv)
    res = evaluate_crate("Neutron-0/rewind", args.rewind)
    for item in res["items"]:
        if item["status"] == "verified":
            print(f"[VERIFIED] {item['file']}::{item['name']} ({item['cases_passed']} cases)")
    blocked = [it for it in res["items"] if it["status"] != "verified"]
    print(f"[BLOCKED ] {len(blocked)} functions blocked with compiler/lowering errors")
    print(f"\nVerified rewind functions: {res['verified']}/{res['total']} (test_fns={res['test_fns']} excluded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
