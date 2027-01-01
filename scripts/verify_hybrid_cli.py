#!/usr/bin/env python3
"""Verify exact stdout, stderr, exit code, and output-file parity between
the original Rust CLI and the hybrid Blood+Rust CLI inside --network=none Docker.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

INNER_SCRIPT = r"""
import json, pathlib, subprocess, sys, tempfile

orig_exe = pathlib.Path("/work/orig_crate/target/release/textstat")
hybrid_exe = pathlib.Path("/work/textstat_hybrid")
env = {"PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": "/work/rust_bridge/target/release"}

def run_bin(exe, args):
    p = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=15, env=env)
    return p.returncode, p.stdout, p.stderr

with tempfile.TemporaryDirectory(prefix="tf-hybrid-parity-") as td:
    tmp = pathlib.Path(td)
    f_empty = tmp / "empty.txt"; f_empty.write_bytes(b"")
    f_digits = tmp / "digits.txt"; f_digits.write_bytes(b"abc 0123456789 xyz 42\n")
    f_binary = tmp / "binary.bin"; f_binary.write_bytes(b"\x01\x02\x000123\xff\x00hello")
    f_40 = tmp / "d40.txt"; f_40.write_bytes(b"4" * 40)
    f_70 = tmp / "d70.txt"; f_70.write_bytes(b"7" * 70)
    f_95 = tmp / "d95.txt"; f_95.write_bytes(b"9" * 95)
    f_big = tmp / "big.bin"; f_big.write_bytes(b"a" * 70000)
    f_missing = tmp / "does_not_exist.txt"

    cases = [
        ("no args", []),
        ("unknown cmd", ["bogus"]),
        ("score missing args", ["score", "10"]),
        ("score extra args", ["score", "10", "20", "30"]),
        ("score invalid n", ["score", "abc", "100"]),
        ("score invalid limit", ["score", "50", "xyz"]),
        ("score overflow n", ["score", "9999999999999999999999", "100"]),
        ("score limit zero", ["score", "50", "0"]),
        ("score limit negative", ["score", "50", "-5"]),
        ("score limit over max", ["score", "50", "10001"]),
        ("score negative n", ["score", "-10", "100"]),
        ("score zero", ["score", "0", "100"]),
        ("score tier 0 edge", ["score", "39", "100"]),
        ("score tier 1 low", ["score", "40", "100"]),
        ("score tier 1 high", ["score", "69", "100"]),
        ("score tier 2 low", ["score", "70", "100"]),
        ("score tier 2 high", ["score", "89", "100"]),
        ("score tier 3 low", ["score", "90", "100"]),
        ("score clamped to limit", ["score", "500", "85"]),
        ("score max limit", ["score", "10000", "10000"]),
        ("score plus sign", ["score", "+75", "+100"]),
        ("scan missing arg", ["scan"]),
        ("scan extra arg", ["scan", str(f_empty), str(f_empty)]),
        ("scan empty", ["scan", str(f_empty)]),
        ("scan digits", ["scan", str(f_digits)]),
        ("scan binary", ["scan", str(f_binary)]),
        ("scan 40 digits", ["scan", str(f_40)]),
        ("scan 70 digits", ["scan", str(f_70)]),
        ("scan 95 digits", ["scan", str(f_95)]),
        ("scan too large", ["scan", str(f_big)]),
        ("scan missing file", ["scan", str(f_missing)]),
        ("report missing args", ["report", str(f_empty)]),
        ("report missing input", ["report", str(f_missing), str(tmp / "out_none.txt")]),
        ("report bad output dir", ["report", str(f_digits), str(tmp / "no_such_dir" / "out.txt")]),
        ("report too large", ["report", str(f_big), str(tmp / "out_big.txt")]),
    ]

    mismatches = 0
    for label, cargs in cases:
        o = run_bin(orig_exe, cargs)
        h = run_bin(hybrid_exe, cargs)
        if o != h:
            mismatches += 1
            print(f"MISMATCH [{label}]:\n  orig  ={o!r}\n  hybrid={h!r}", file=sys.stderr)

    for label, inp in [("empty", f_empty), ("digits", f_digits), ("binary", f_binary), ("many", f_95)]:
        o_out = tmp / f"orig_{label}.rpt"
        h_out = tmp / f"hyb_{label}.rpt"
        o = run_bin(orig_exe, ["report", str(inp), str(o_out)])
        h = run_bin(hybrid_exe, ["report", str(inp), str(h_out)])
        if o != h:
            mismatches += 1
            print(f"MISMATCH [report {label} rc/io]:\n  orig  ={o!r}\n  hybrid={h!r}", file=sys.stderr)
        elif o_out.read_bytes() != h_out.read_bytes():
            mismatches += 1
            print(f"MISMATCH [report {label} file bytes]:\n  orig  ={o_out.read_bytes()!r}\n  hybrid={h_out.read_bytes()!r}", file=sys.stderr)

    total = len(cases) + 4
    print(json.dumps({"total": total, "matched": total - mismatches, "mismatches": mismatches}))
    sys.exit(1 if mismatches else 0)
"""


def main() -> int:
    out_dir = (ROOT / "examples" / "hybrid_cli_out").resolve()
    proc = subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{out_dir}:/work",
            "tf-sandbox-clean:latest",
            "python3", "-c", INNER_SCRIPT,
        ],
        capture_output=True,
        text=True,
    )
    print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
