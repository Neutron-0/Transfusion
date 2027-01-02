"""Whole-program-first pure-Blood conversion path for `transfusion migrate`."""
from __future__ import annotations

import json
from pathlib import Path
import shlex
import shutil
from typing import Any

from .core import atomic, mkdir
from .migrate_common import (
    count_source_lines,
    hash_source_tree,
    parse_cargo_info,
    run_docker_sh,
    sanitize_pkg_name,
)
from .port import DEFAULT_SANDBOX_IMAGE
from .rust_cli_convert import convert_cli_crate


def _run_parity_case(
    work_dir: Path,
    which: str,
    args: list[str],
    *,
    image: str,
    stdin_data: bytes = b"",
    files: dict[str, bytes] | None = None,
    check_file: str | None = None,
    timeout: int = 30,
) -> tuple[int, bytes, bytes, bytes | None]:
    run_dir = work_dir / f"run_{which}"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    for rel, data in (files or {}).items():
        p = run_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    bin_path = f"/work/{which}_bin"
    arg_str = " ".join(shlex.quote(a) for a in args)
    proc = run_docker_sh(
        [(work_dir, "/work", False)],
        f"cd /work/run_{which} && {bin_path} {arg_str}".rstrip(),
        image=image,
        timeout=timeout,
        stdin_data=stdin_data,
    )
    fbytes = None
    if check_file:
        cf = run_dir / check_file
        fbytes = cf.read_bytes() if cf.is_file() else None
    return proc.returncode, proc.stdout, proc.stderr, fbytes


def try_whole_program_migrate(
    crate_dir: Path,
    out_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    parity_cases: list[dict[str, Any]] | None = None,
    diag_out: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Attempt whole-program all-Blood conversion first.

    Returns a complete pure-Blood migrate report dict if conversion, build, and
    parity checks all pass; otherwise returns None so the caller can fall back
    to the hybrid Gate 1/2 pipeline. When `diag_out` is provided, populates it
    with the failure stage, blockers (including Blood compiler errors), and
    diagnostic text instead of discarding them.
    """
    info = parse_cargo_info(crate_dir)
    if not info["has_main"] or info["deps"]:
        if diag_out is not None:
            diag_out.update({
                "status": "skipped",
                "reason": "has external dependencies" if info["deps"] else "no binary entrypoint (lib-only crate)",
                "blockers": [],
                "build_diag": "",
            })
        return None

    src_hash_before = hash_source_tree(crate_dir)
    pure_dir = out_dir / "pure_blood"
    if pure_dir.exists():
        shutil.rmtree(pure_dir)

    res = convert_cli_crate(crate_dir, pure_dir, image=image)
    if res.get("status") != "ok" or not res.get("build_ok"):
        if diag_out is not None:
            blockers = list(res.get("blockers") or [])
            summary = ""
            if blockers:
                first = blockers[0]
                summary = f"{first.get('file', '?')}:{first.get('line', 0)}: {str(first.get('reason') or first.get('kind') or 'unknown')}"
            else:
                summary = str(res.get("status") or "convert_cli_crate failed")
            diag_out.update({
                "status": str(res.get("status") or "failed"),
                "reason": summary,
                "blockers": blockers,
                "build_diag": str(res.get("build_error") or res.get("error") or ""),
            })
        return None

    pkg_name = sanitize_pkg_name(info["name"])
    work_dir = out_dir / "_whole_work"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    mkdir(work_dir)
    mkdir(out_dir / "bin")

    # Build both original Rust binary (via cargo for lib+bin/multi-file crates)
    # and converted pure-Blood binary in --network=none Docker.
    # Copy /rust_src to /tmp/rust_src so the read-only source mount is untouched.
    bin_target = info.get("bin_name") or info["name"]
    build_cmd = (
        "cp -r /rust_src /tmp/rust_src && "
        "cd /tmp/rust_src && "
        f"CARGO_TARGET_DIR=/tmp/rust_target cargo build --offline --bin {shlex.quote(bin_target)} 2>&1 && "
        f"cp /tmp/rust_target/debug/{shlex.quote(bin_target)} /work/rust_bin && "
        "cd /blood_pkg && blood build main -o /work/blood_bin 2>&1"
    )
    bproc = run_docker_sh(
        [(crate_dir, "/rust_src", True), (pure_dir, "/blood_pkg", False), (work_dir, "/work", False)],
        build_cmd,
        image=image,
        timeout=180,
    )
    if bproc.returncode != 0:
        if diag_out is not None:
            tail = (bproc.stdout + "\n" + bproc.stderr).strip()[-1000:]
            diag_out.update({
                "status": "whole_build_failed",
                "reason": tail.splitlines()[0] if tail else "whole-program build failed",
                "blockers": [{
                    "file": "main.blood",
                    "line": 1,
                    "kind": "whole_build_failed",
                    "reason": tail or "whole-program build failed",
                }],
                "build_diag": tail,
            })
        return None

    cases = parity_cases if parity_cases is not None else [{"name": "default_empty_stdin", "args": [], "stdin": b""}]
    matched = 0
    mismatches: list[dict[str, Any]] = []
    for i, c in enumerate(cases):
        r = _run_parity_case(
            work_dir, "rust", list(c.get("args") or []),
            image=image,
            stdin_data=c.get("stdin", b""),
            files=c.get("files"),
            check_file=c.get("check_file"),
        )
        b = _run_parity_case(
            work_dir, "blood", list(c.get("args") or []),
            image=image,
            stdin_data=c.get("stdin", b""),
            files=c.get("files"),
            check_file=c.get("check_file"),
        )
        if r == b:
            matched += 1
        else:
            mismatches.append({"case": c.get("name", f"case_{i}")})

    if matched != len(cases):
        if diag_out is not None:
            diag_out.update({
                "status": "parity_mismatch",
                "reason": f"parity mismatch ({matched}/{len(cases)} matched): {mismatches}",
                "blockers": [{
                    "file": "src/main.rs",
                    "line": 1,
                    "kind": "parity_mismatch",
                    "reason": f"whole-program parity mismatch ({matched}/{len(cases)} matched)",
                }],
                "build_diag": "",
            })
        return None

    bin_path = out_dir / "bin" / pkg_name
    shutil.copy2(work_dir / "blood_bin", bin_path)

    src_hash_after = hash_source_tree(crate_dir)
    total_fns = int(res.get("functions_total") or 0)
    total_lines = count_source_lines(crate_dir)

    report: dict[str, Any] = {
        "crate": info["name"],
        "source": str(crate_dir),
        "out_dir": str(out_dir),
        "binary": str(bin_path),
        "kind": "lib+bin" if (info["has_lib"] and info["has_main"]) else "bin",
        "mode": "pure_blood",
        "pure_blood": True,
        "external_deps": info["deps"],
        "gate1_ok": True,
        "gate2_ok": True,
        "parity_matched": matched,
        "parity_total": len(cases),
        "parity_ok": True,
        "source_unchanged": src_hash_before == src_hash_after,
        "native_functions": total_fns,
        "bridged_functions": 0,
        "blocked_functions": 0,
        "total_functions": total_fns,
        "verified_by_translator": total_fns,
        "native_lines": total_lines,
        "bridged_lines": 0,
        "blocked_lines": 0,
        "total_lines": total_lines,
        "native_fn_pct": 100.0,
        "native_line_pct": 100.0,
        "native_symbols": [],
        "native_replaced": [],
        "bridged_verified": [],
        "helpers_used": res.get("helpers_used", []),
        "diagnostics": {"native": "", "gate2": "", "rust": "", "blood": ""},
        "grouped_errors": {"project_loading": [], "harness_blocker": [], "unsupported_feature": []},
    }
    report_path = out_dir / "report.json"
    atomic(report_path, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    report["report_path"] = str(report_path)
    return report
