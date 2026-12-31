#!/usr/bin/env python3
"""Evaluate the 5-crate development set (formerly Round 25 held-out set) in --network=none Docker."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import mkdir
from transfusion.crate_port import (
    default_eval_cache_dir,
    default_vendor_cache_dir,
    evaluate_cargo_root,
    group_blocked_errors,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE

DEV_SET: list[tuple[str, str]] = [
    ("crc32fast", "1.4.2"),
    ("siphasher", "1.0.1"),
    ("percent-encoding", "2.3.1"),
    ("itoa", "1.0.14"),
    ("fastrand", "2.3.0"),
]


def default_dev_set_dir() -> Path:
    return Path.home() / ".cache" / "transfusion" / "held-out-set"


def ensure_pinned_crate(name: str, version: str, cache_dir: Path) -> tuple[Path, str]:
    tar_path = cache_dir / f"{name}-{version}.crate"
    target = cache_dir / f"{name}-{version}"
    mkdir(cache_dir)
    if not tar_path.is_file():
        url = f"https://crates.io/api/v1/crates/{name}/{version}/download"
        req = urllib.request.Request(url, headers={"User-Agent": "transfusion-dev-set/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
        tar_path.write_bytes(data)
    data = tar_path.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    if not (target / "Cargo.toml").is_file():
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            tf.extractall(cache_dir, filter="data")
    if not (target / "Cargo.toml").is_file():
        raise RuntimeError(f"Expected {target / 'Cargo.toml'}")
    return target, sha256


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", type=Path, default=default_dev_set_dir())
    parser.add_argument("--vendor-cache", type=Path, default=default_vendor_cache_dir())
    parser.add_argument("--eval-cache", type=Path, default=default_eval_cache_dir())
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("-j", "--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    use_cache = not args.no_cache
    eval_cache_dir = None if args.no_cache else args.eval_cache

    paths: list[tuple[str, str, str, Path]] = []
    for name, version in DEV_SET:
        croot, sha256 = ensure_pinned_crate(name, version, args.cache_dir)
        paths.append((f"{name} {version}", version, sha256, croot))

    results: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, len(paths)))) as pool:
        futs = {}
        for idx, (label, _ver, _sha, croot) in enumerate(paths):
            fut = pool.submit(
                evaluate_cargo_root,
                label, croot,
                image=DEFAULT_SANDBOX_IMAGE,
                vendor_cache_dir=args.vendor_cache,
                eval_cache_dir=eval_cache_dir,
                use_cache=use_cache,
            )
            futs[fut] = (idx, label, time.monotonic())
        for fut in as_completed(futs):
            idx, label, t0 = futs[fut]
            res = fut.result()
            results[idx] = res
            print(
                f"[{len(results)}/{len(paths)}] {label}: {res['verified']}/{res['total']} verified "
                f"({res.get('exhaustive', 0)} exhaustive, {res.get('limited', 0)} limited, {time.monotonic() - t0:.1f}s)",
                file=sys.stderr, flush=True,
            )

    summary = []
    all_items = []
    verified_list = []
    limited_list = []
    for idx, (label, ver, sha256, _croot) in enumerate(paths):
        res = results[idx]
        summary.append({
            "crate": label,
            "version": ver,
            "sha256": sha256,
            "verified": res["verified"],
            "exhaustive": res.get("exhaustive", 0),
            "limited": res.get("limited", 0),
            "total": res["total"],
            "test_fns": res["test_fns"],
        })
        all_items.extend(res["items"])
        for it in res["items"]:
            if it["status"] == "verified":
                kind_label = f", {it['coverage_kind']}" if it.get("coverage_kind") else ""
                verified_list.append(
                    f"{it['crate']}::{it['file']}::{it['name']} ({it.get('cases_passed', 0)} cases{kind_label})"
                )
            elif it["status"] == "tested, limited":
                limited_list.append(
                    f"{it['crate']}::{it['file']}::{it['name']} ({it.get('cases_passed', 0)} cases, tested, limited)"
                )

    output = {
        "summary": summary,
        "verified_functions": verified_list,
        "limited_functions": limited_list,
        "grouped_errors": group_blocked_errors(all_items),
        "items": all_items,
    }
    text = json.dumps(output, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({"summary": summary, "verified_functions": verified_list, "grouped_errors_top": {k: v[:10] for k, v in output["grouped_errors"].items()}}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
