#!/usr/bin/env python3
"""One-shot unchanged evaluation on 5 never-used zero-dependency MIT Rust CLI repos."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.migrate import migrate_crate
from transfusion.port import DEFAULT_SANDBOX_IMAGE

REPOS = [
    ("linbingquan/code2prompt", "linbingquan__code2prompt"),
    ("araj0707/gearbox", "araj0707__gearbox"),
    ("LaertesAI/laertes-ast-map", "LaertesAI__laertes-ast-map"),
    ("ajayshivhare875/rffmpeg", "ajayshivhare875__rffmpeg"),
    ("flstudio-goat/fst-downgrade", "flstudio-goat__fst-downgrade"),
]


def main() -> int:
    cache = ROOT / ".cache" / "migrate_new5_r3"
    out = []
    for repo, slug in REPOS:
        cdir = cache / slug
        sha = subprocess.check_output(
            ["git", "-C", str(cdir), "rev-parse", "--short=12", "HEAD"],
            text=True,
        ).strip()
        t0 = time.monotonic()
        with TemporaryDirectory(prefix="tf-new5-") as td:
            rep = migrate_crate(
                cdir,
                Path(td) / "out",
                image=DEFAULT_SANDBOX_IMAGE,
                use_cache=False,
                try_whole_program=True,
            )
        elapsed = round(time.monotonic() - t0, 2)
        detail = rep.get("blocked_functions_detail") or []
        whole = rep.get("whole_program_blockers") or []
        if rep.get("pure_blood"):
            top = "none (pure Blood)"
        elif whole:
            w = whole[0]
            top = f"{w.get('file', '?')}:{w.get('line', 0)}: {str(w.get('reason', '')).splitlines()[0][:120]}"
        elif detail:
            d = detail[0]
            top = f"{d.get('file', '?')}:{d.get('line', 0)}: {str(d.get('reason', '')).splitlines()[0][:120]}"
        else:
            top = "missing blocker reason"
        rec = {
            "repo": repo,
            "commit": sha,
            "origin": "outside",
            "previously_used": False,
            "kind": rep.get("kind", "bin"),
            "mode": rep["mode"],
            "pure_blood": rep["pure_blood"],
            "gate1_ok": rep["gate1_ok"],
            "gate2_ok": rep["gate2_ok"],
            "source_unchanged": rep["source_unchanged"],
            "native_functions": rep["native_functions"],
            "bridged_functions": rep["bridged_functions"],
            "blocked_functions": rep["blocked_functions"],
            "total_functions": rep["total_functions"],
            "native_fn_pct": rep["native_fn_pct"],
            "native_lines": rep["native_lines"],
            "total_lines": rep["total_lines"],
            "native_line_pct": rep["native_line_pct"],
            "whole_program_blockers_count": len(whole),
            "top_blocker": top,
            "elapsed_sec": elapsed,
        }
        out.append(rec)
        print(
            f"{repo:30s} mode={rec['mode']:10s} g1={rec['gate1_ok']} g2={rec['gate2_ok']} "
            f"native={rec['native_functions']}/{rec['total_functions']} ({rec['native_fn_pct']:5.1f}%) "
            f"({elapsed}s) | {top[:75]}",
            flush=True,
        )

    tot_n = sum(r["native_functions"] for r in out)
    tot_f = sum(r["total_functions"] for r in out)
    tot_nl = sum(r["native_lines"] for r in out)
    tot_l = sum(r["total_lines"] for r in out)
    payload = {
        "summary": {
            "total_projects": len(out),
            "gate1_passed": sum(1 for r in out if r["gate1_ok"]),
            "gate2_passed": sum(1 for r in out if r["gate2_ok"]),
            "pure_blood_count": sum(1 for r in out if r["pure_blood"]),
            "native_functions": tot_n,
            "total_functions": tot_f,
            "native_fn_pct": round(100.0 * tot_n / tot_f, 2) if tot_f else 0.0,
            "native_lines": tot_nl,
            "total_lines": tot_l,
            "native_line_pct": round(100.0 * tot_nl / tot_l, 2) if tot_l else 0.0,
        },
        "projects": out,
    }
    out_path = ROOT / "docs" / "reports" / "migrate_new5_r3.json"
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"\nAGGREGATE: {payload['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
