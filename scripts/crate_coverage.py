#!/usr/bin/env python3
"""Measure honest Rust-to-Blood coverage using whole-Cargo-crate compiler analysis and oracle verification."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.crate_port import evaluate_cargo_root, find_cargo_roots, group_blocked_errors
from transfusion.port import DEFAULT_SANDBOX_IMAGE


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


def evaluate_crate(crate_label: str, crate_root: Path, *, image: str = DEFAULT_SANDBOX_IMAGE) -> dict:
    crate_root = crate_root.resolve()
    sha = _git_short_sha(crate_root)
    cargo_roots = find_cargo_roots(crate_root)
    all_items = []
    verified = 0
    total = 0
    test_fns = 0
    for croot in cargo_roots:
        sub_label = crate_label if len(cargo_roots) == 1 else f"{crate_label}/{croot.relative_to(crate_root).as_posix()}"
        res = evaluate_cargo_root(sub_label, croot, image=image)
        verified += res["verified"]
        total += res["total"]
        test_fns += res["test_fns"]
        all_items.extend(res["items"])
    return {
        "crate": crate_label,
        "sha": sha,
        "verified": verified,
        "total": total,
        "test_fns": test_fns,
        "items": all_items,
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
    all_items = []
    for label, path in crates:
        res = evaluate_crate(label, path)
        summary.append({
            "crate": res["crate"],
            "sha": res["sha"],
            "verified": res["verified"],
            "total": res["total"],
            "test_fns": res["test_fns"],
        })
        all_items.extend(res["items"])

    output = {
        "summary": summary,
        "grouped_errors": group_blocked_errors(all_items),
    }
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
