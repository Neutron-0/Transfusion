#!/usr/bin/env python3
"""Measure honest Rust-to-Blood coverage using compiler-discovered functions and transfusion port."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import Problem
from transfusion.port import DEFAULT_SANDBOX_IMAGE, port_single_function
from transfusion.rust_ir import count_crate_functions, extract_rust_ir


def _git_short_sha(crate_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(crate_root), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def evaluate_crate(
    crate_label: str,
    crate_root: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> dict:
    """Discover all functions via rustc_parse AST and port each via port_single_function."""
    crate_root = crate_root.resolve()
    sha = _git_short_sha(crate_root)
    counts = count_crate_functions(crate_root, image=image)
    prod_items = [fn for fn in counts["functions"] if not fn["is_test"]]

    by_file: dict[str, list[dict]] = defaultdict(list)
    for fn in prod_items:
        by_file[fn["file"]].append(fn)

    items: list[dict] = []
    with TemporaryDirectory(prefix="tf-crate-cov-") as tmp:
        out_root = Path(tmp)
        for rel_file, fns in sorted(by_file.items()):
            src_path = crate_root / rel_file
            try:
                ir = extract_rust_ir(src_path, image=image)
            except Problem as exc:
                err = str(exc)
                for fn in fns:
                    key = f"{fn['impl_type']}.{fn['name']}" if fn["impl_type"] else fn["name"]
                    items.append({
                        "file": rel_file,
                        "name": key,
                        "status": "blocked",
                        "reason": err,
                    })
                continue

            for idx, fn in enumerate(fns):
                key = f"{fn['impl_type']}.{fn['name']}" if fn["impl_type"] else fn["name"]
                fn_out = out_root / rel_file.replace("/", "_") / f"{idx}_{fn['name']}"
                res = port_single_function(
                    src_path,
                    fn_out,
                    key,
                    image=image,
                    pre_ir=ir,
                )
                items.append({
                    "file": rel_file,
                    "name": key,
                    "status": res["status"],
                    "reason": res.get("reason", ""),
                    "cases_passed": res.get("cases_passed", 0),
                })

    verified = sum(1 for it in items if it["status"] == "verified")
    return {
        "crate": crate_label,
        "sha": sha,
        "verified": verified,
        "total": counts["prod_fns"],
        "test_fns": counts["test_fns"],
        "parse_errors": counts["parse_errors"],
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rewind", type=Path, default=ROOT.parent / "rewind")
    parser.add_argument("--rustrict", type=Path, default=ROOT.parent.parent / "Rustrict")
    parser.add_argument("--spine", type=Path, default=ROOT.parent.parent / "Spine")
    parser.add_argument("--dex", type=Path, default=ROOT.parent.parent / "Dex" / "src-tauri")
    args = parser.parse_args(argv)

    crates = [
        ("Neutron-0/rewind", args.rewind),
        ("Neutron-0/Rustrict", args.rustrict),
        ("Spine", args.spine),
        ("Dex (src-tauri)", args.dex),
    ]
    summary = []
    for label, path in crates:
        res = evaluate_crate(label, path)
        summary.append({
            "crate": res["crate"],
            "sha": res["sha"],
            "verified": res["verified"],
            "total": res["total"],
            "test_fns": res["test_fns"],
            "parse_errors": res["parse_errors"],
        })
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
