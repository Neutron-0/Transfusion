#!/usr/bin/env python3
"""Evaluate the 5 dev projects (formerly fresh) with `transfusion migrate` and rank blockers.

Counts functions with multiple blockers accurately:
- Each `(project, function)` tracks its set of distinct normalized blocker reasons.
- Ranks reasons by `(projects_blocked, unique_functions_blocked, sole_blocker_functions)`.
- Asserts no blocked function reports an empty or literal `"None"` reason.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.migrate import migrate_crate
from transfusion.port import DEFAULT_SANDBOX_IMAGE

DEV5 = [
    ("ankov-08/durparse", "ankov-08__durparse"),
    ("somniasqrt/crabsay", "somniasqrt__crabsay"),
    ("SHUBHUPADHYAY79/logscan", "SHUBHUPADHYAY79__logscan"),
    ("woott07/rust-cli-toolkit", "woott07__rust-cli-toolkit"),
    ("LinarkDMC/rustcii", "LinarkDMC__rustcii"),
]


def _normalize_reason(raw: str) -> str:
    s = (raw or "").strip()
    if not s or s == "None":
        raise AssertionError(f"blocked function has invalid reason: {raw!r}")
    s = re.sub(r"/tmp/[^\s:]+", "<tmp>", s)
    s = re.sub(r"/work/[^\s:]+", "<work>", s)
    s = re.sub(r"at [^\s:]+\.blood:\d+:\d+.*", "", s).strip()
    s = re.sub(r"\(expr \d+\)", "", s).strip()
    s = s.splitlines()[0].strip()
    return s[:160]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".cache" / "migrate_new5_truly_fresh")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "reports" / "dev5_blockers.json")
    parser.add_argument("--image", default=DEFAULT_SANDBOX_IMAGE)
    parser.add_argument("--no-cache", action="store_true")
    args = parser.parse_args()

    projects_out: list[dict[str, Any]] = []
    # Map (repo, fn_name) -> set of normalized reasons
    fn_blockers: dict[tuple[str, str], set[str]] = defaultdict(set)
    reason_examples: dict[str, list[str]] = defaultdict(list)

    for repo, slug in DEV5:
        crate_dir = args.cache_dir / slug
        t0 = time.monotonic()
        with TemporaryDirectory(prefix=f"tf-dev5-{slug}-") as td:
            rep = migrate_crate(
                crate_dir,
                Path(td) / "out",
                image=args.image,
                use_cache=not args.no_cache,
                try_whole_program=True,
            )
        elapsed = round(time.monotonic() - t0, 2)

        detail = list(rep.get("blocked_functions_detail") or [])
        whole = list(rep.get("whole_program_blockers") or [])

        for b in detail:
            reason = _normalize_reason(str(b.get("reason") or ""))
            key = (repo, str(b.get("name") or ""))
            fn_blockers[key].add(reason)
            ex = f"{repo}::{b.get('file')}:{b.get('line')}::{b.get('name')}"
            if ex not in reason_examples[reason] and len(reason_examples[reason]) < 5:
                reason_examples[reason].append(ex)

        for wb in whole:
            raw_r = str(wb.get("reason") or "")
            # Split multi-line Blood compiler output to capture every rejected line.
            lines = [ln.strip() for ln in raw_r.splitlines() if ln.strip()]
            picked = [ln for ln in lines if "[check] rejected" in ln] or [lines[0] if lines else ""]
            for ln in picked:
                reason = _normalize_reason(ln)
                wname = str(wb.get("name") or wb.get("file") or "whole_program")
                key = (repo, f"[whole]{wname}")
                fn_blockers[key].add(reason)
                ex = f"{repo}::{wb.get('file')}:{wb.get('line')}::{wname}"
                if ex not in reason_examples[reason] and len(reason_examples[reason]) < 5:
                    reason_examples[reason].append(ex)

        rec = {
            "repo": repo,
            "mode": rep["mode"],
            "pure_blood": rep["pure_blood"],
            "gate1_ok": rep["gate1_ok"],
            "gate2_ok": rep["gate2_ok"],
            "native_functions": rep["native_functions"],
            "bridged_functions": rep["bridged_functions"],
            "blocked_functions": rep["blocked_functions"],
            "total_functions": rep["total_functions"],
            "native_fn_pct": rep["native_fn_pct"],
            "native_line_pct": rep["native_line_pct"],
            "source_unchanged": rep["source_unchanged"],
            "whole_program_blockers": whole,
            "blocked_functions_detail": detail,
            "elapsed_sec": elapsed,
        }
        projects_out.append(rec)
        print(
            f"{repo:28s} mode={rec['mode']:10s} native={rec['native_functions']}/{rec['total_functions']} "
            f"({rec['native_fn_pct']:5.1f}%) g1={rec['gate1_ok']} g2={rec['gate2_ok']} "
            f"whole_blk={len(whole)} fn_blk={len(detail)} ({elapsed}s)",
            flush=True,
        )

    # Rank blockers: deduplicated per (repo, fn_name), tracking sole blockers too.
    reason_projects: dict[str, set[str]] = defaultdict(set)
    reason_fns: dict[str, set[tuple[str, str]]] = defaultdict(set)
    reason_sole: dict[str, set[tuple[str, str]]] = defaultdict(set)

    for (repo, fname), reasons in fn_blockers.items():
        for r in reasons:
            reason_projects[r].add(repo)
            reason_fns[r].add((repo, fname))
            if len(reasons) == 1:
                reason_sole[r].add((repo, fname))

    ranked = []
    for r in reason_fns:
        ranked.append({
            "reason": r,
            "projects_blocked": len(reason_projects[r]),
            "functions_blocked": len(reason_fns[r]),
            "sole_blocker_functions": len(reason_sole[r]),
            "projects": sorted(reason_projects[r]),
            "examples": reason_examples[r],
        })
    ranked.sort(key=lambda x: (-x["projects_blocked"], -x["functions_blocked"], -x["sole_blocker_functions"], x["reason"]))

    total_fns = sum(p["total_functions"] for p in projects_out)
    native_fns = sum(p["native_functions"] for p in projects_out)
    payload = {
        "summary": {
            "total_projects": len(projects_out),
            "native_functions": native_fns,
            "total_functions": total_fns,
            "native_fn_pct": round(100.0 * native_fns / total_fns, 2) if total_fns else 0.0,
            "unique_blocked_entries": len(fn_blockers),
            "distinct_reasons": len(ranked),
        },
        "projects": projects_out,
        "ranked_blockers": ranked,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"\n=== TOP 20 BLOCKERS (of {len(ranked)} distinct reasons) ===")
    for i, b in enumerate(ranked[:20], 1):
        print(
            f"{i:2d}. proj={b['projects_blocked']} fns={b['functions_blocked']:2d} sole={b['sole_blocker_functions']:2d} | "
            f"{b['reason']}"
        )
    print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
