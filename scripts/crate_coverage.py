#!/usr/bin/env python3
"""Measure honest Rust-to-Blood coverage using whole-Cargo-crate compiler analysis and oracle verification."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import atomic, mkdir
from transfusion.crate_port import (
    default_eval_cache_dir,
    default_vendor_cache_dir,
    eval_cache_key,
    evaluate_cargo_root,
    find_cargo_roots,
    group_blocked_errors,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE


def _git_short_sha(crate_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(crate_root), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            sha = proc.stdout.strip()
            dirty = subprocess.run(
                ["git", "-C", str(crate_root), "status", "--porcelain"],
                capture_output=True, text=True, timeout=10,
            )
            if dirty.returncode == 0 and dirty.stdout.strip():
                return f"{sha}-dirty"
            return sha
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def evaluate_crate(
    crate_label: str,
    crate_root: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
    eval_cache_dir: Path | None = None,
    use_cache: bool = True,
) -> dict:
    crate_root = crate_root.resolve()
    sha = _git_short_sha(crate_root)
    cargo_roots = find_cargo_roots(crate_root)
    all_items = []
    notes = []
    ir_errors = []
    verified = 0
    exhaustive = 0
    limited = 0
    total = 0
    test_fns = 0
    for croot in cargo_roots:
        sub_label = crate_label if len(cargo_roots) == 1 else f"{crate_label}/{croot.relative_to(crate_root).as_posix()}"
        res = evaluate_cargo_root(
            sub_label, croot, image=image, vendor_cache_dir=vendor_cache_dir,
            eval_cache_dir=eval_cache_dir, use_cache=use_cache,
        )
        verified += res["verified"]
        exhaustive += res.get("exhaustive", 0)
        limited += res.get("limited", 0)
        total += res["total"]
        test_fns += res["test_fns"]
        all_items.extend(res["items"])
        if res.get("toolchain_note"):
            notes.append(f"{sub_label}: {res['toolchain_note']}")
        for err in res.get("ir_errors", []):
            ir_errors.append(f"{sub_label}: {err}")
    return {
        "crate": crate_label,
        "sha": sha,
        "verified": verified,
        "exhaustive": exhaustive,
        "limited": limited,
        "total": total,
        "test_fns": test_fns,
        "toolchain_notes": notes,
        "ir_errors": ir_errors,
        "items": all_items,
    }


def _normalize_fn_key(entry: str) -> str:
    return entry.split(" (", 1)[0].strip()


def find_lost_functions(baseline_verified: list[str], current_verified: list[str]) -> list[str]:
    """Return sorted function keys that were verified in baseline_verified but absent from current_verified."""
    prev = {_normalize_fn_key(e) for e in baseline_verified}
    curr = {_normalize_fn_key(e) for e in current_verified}
    return sorted(prev - curr)


def _partial_file_path(partial_dir: Path, sub_label: str) -> Path:
    slug = hashlib.sha256(sub_label.encode("utf-8")).hexdigest()[:12]
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in sub_label)[:40]
    return partial_dir / f"{safe}_{slug}.json"


def _load_partial_result(partial_path: Path, expected_key: str) -> dict | None:
    if not partial_path.is_file():
        return None
    try:
        data = json.loads(partial_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and data.get("cache_key") == expected_key and isinstance(data.get("result"), dict):
        return data["result"]
    return None


def _save_partial_result(partial_path: Path, key: str, result: dict) -> None:
    mkdir(partial_path.parent)
    atomic(partial_path, json.dumps({"cache_key": key, "result": result}, indent=2).encode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rewind", type=Path, default=ROOT.parent / "rewind")
    parser.add_argument("--rustrict", type=Path, default=ROOT.parent.parent / "Rustrict")
    parser.add_argument("--spine", type=Path, default=ROOT.parent.parent / "Spine")
    parser.add_argument("--dex", type=Path, default=ROOT.parent.parent / "Dex" / "src-tauri")
    parser.add_argument("--vendor-cache", type=Path, default=default_vendor_cache_dir())
    parser.add_argument("--eval-cache", type=Path, default=default_eval_cache_dir())
    parser.add_argument("--no-cache", action="store_true", help="bypass build/eval cache for a fresh uncached run")
    parser.add_argument("--partial-dir", type=Path, default=None, help="directory for saving partial per-crate-root results")
    parser.add_argument("--resume", action="store_true", help="reuse valid partial results from --partial-dir")
    parser.add_argument("-j", "--jobs", type=int, default=4, help="parallel workers for independent crates")
    parser.add_argument("--baseline", type=Path, default=ROOT / "docs" / "reports" / "round11.json")
    parser.add_argument("--no-baseline", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    use_cache = not args.no_cache
    eval_cache_dir = None if args.no_cache else args.eval_cache
    partial_dir = args.partial_dir
    if partial_dir is None and (args.resume or args.out is not None):
        partial_dir = (
            args.out.parent / f".{args.out.stem}.partial"
            if args.out is not None
            else (ROOT / ".cache" / "coverage-partial")
        )

    crates = [
        ("Neutron-0/rewind", args.rewind),
        ("Neutron-0/Rustrict", args.rustrict),
        ("Spine", args.spine),
        ("Dex (src-tauri)", args.dex),
    ]

    crate_meta: list[tuple[str, str, list[tuple[str, Path]]]] = []
    tasks: list[tuple[int, int, str, str, Path]] = []
    for ci, (label, path) in enumerate(crates):
        croot_resolved = path.resolve()
        sha = _git_short_sha(croot_resolved)
        cargo_roots = find_cargo_roots(croot_resolved)
        subs: list[tuple[str, Path]] = []
        for si, croot in enumerate(cargo_roots):
            sub_label = label if len(cargo_roots) == 1 else f"{label}/{croot.relative_to(croot_resolved).as_posix()}"
            subs.append((sub_label, croot))
            tasks.append((ci, si, label, sub_label, croot))
        crate_meta.append((label, sha, subs))

    results_by_idx: dict[tuple[int, int], dict] = {}
    pending_tasks: list[tuple[int, int, str, str, Path, str]] = []
    for ci, si, label, sub_label, croot in tasks:
        key = eval_cache_key(sub_label, croot, DEFAULT_SANDBOX_IMAGE)
        if args.resume and partial_dir is not None:
            partial = _load_partial_result(_partial_file_path(partial_dir, sub_label), key)
            if partial is not None:
                results_by_idx[(ci, si)] = partial
                print(f"[resume] {sub_label}: {partial['verified']}/{partial['total']} verified", file=sys.stderr)
                continue
        pending_tasks.append((ci, si, label, sub_label, croot, key))

    def _run_one(task: tuple[int, int, str, str, Path, str]) -> tuple[int, int, str, str, dict, float]:
        ci, si, _label, sub_label, croot, key = task
        t0 = time.monotonic()
        res = evaluate_cargo_root(
            sub_label,
            croot,
            vendor_cache_dir=args.vendor_cache,
            eval_cache_dir=eval_cache_dir,
            use_cache=use_cache,
        )
        elapsed = time.monotonic() - t0
        if partial_dir is not None:
            _save_partial_result(_partial_file_path(partial_dir, sub_label), key, res)
        return ci, si, sub_label, key, res, elapsed

    workers = max(1, min(args.jobs, len(pending_tasks) or 1))
    if pending_tasks:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_run_one, t) for t in pending_tasks]
            done_count = len(results_by_idx)
            total_count = len(tasks)
            for fut in as_completed(futs):
                ci, si, sub_label, _key, res, elapsed = fut.result()
                results_by_idx[(ci, si)] = res
                done_count += 1
                print(
                    f"[{done_count}/{total_count}] {sub_label}: {res['verified']}/{res['total']} verified ({elapsed:.1f}s)",
                    file=sys.stderr,
                )

    summary = []
    all_items = []
    verified_list = []
    limited_list = []
    for ci, (label, sha, subs) in enumerate(crate_meta):
        verified = 0
        exhaustive = 0
        limited = 0
        total = 0
        test_fns = 0
        notes = []
        ir_errors = []
        crate_items = []
        for si, (sub_label, _croot) in enumerate(subs):
            res = results_by_idx[(ci, si)]
            verified += res["verified"]
            exhaustive += res.get("exhaustive", 0)
            limited += res.get("limited", 0)
            total += res["total"]
            test_fns += res["test_fns"]
            crate_items.extend(res["items"])
            if res.get("toolchain_note"):
                notes.append(f"{sub_label}: {res['toolchain_note']}")
            for err in res.get("ir_errors", []):
                ir_errors.append(f"{sub_label}: {err}")
        entry = {
            "crate": label,
            "sha": sha,
            "verified": verified,
            "exhaustive": exhaustive,
            "limited": limited,
            "total": total,
            "test_fns": test_fns,
        }
        if notes:
            entry["toolchain_notes"] = notes
        if ir_errors:
            entry["ir_errors"] = ir_errors
        summary.append(entry)
        all_items.extend(crate_items)
        for it in crate_items:
            if it["status"] == "verified":
                kind_label = f", {it['coverage_kind']}" if it.get("coverage_kind") else ""
                verified_list.append(
                    f"{it['crate']}::{it['file']}::{it['name']} ({it.get('cases_passed', 0)} cases{kind_label})"
                )
            elif it["status"] == "tested, limited":
                limited_list.append(
                    f"{it['crate']}::{it['file']}::{it['name']} ({it.get('cases_passed', 0)} cases, tested, limited)"
                )

    lost: list[str] = []
    if not args.no_baseline and args.baseline is not None and args.baseline.is_file():
        baseline_data = json.loads(args.baseline.read_text(encoding="utf-8"))
        lost = find_lost_functions(baseline_data.get("verified_functions", []), verified_list)

    output: dict = {
        "summary": summary,
        "verified_functions": verified_list,
        "limited_functions": limited_list,
        "grouped_errors": group_blocked_errors(all_items),
    }
    if lost:
        output["lost_functions"] = lost
    text = json.dumps(output, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    if lost:
        print(f"\nERROR: LOST-FUNCTION CHECK FAILED — {len(lost)} previously verified function(s) dropped out:", file=sys.stderr)
        for name in lost:
            print(f"  - {name}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
