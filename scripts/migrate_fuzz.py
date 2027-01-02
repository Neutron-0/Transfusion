#!/usr/bin/env python3
"""Deterministic seeded differential & fuzz harness for `transfusion migrate`.

Generates small std-only Rust CLI crates covering:
- CLI arguments & exit codes
- Integer arithmetic & overflow/div-by-zero traps
- Strings, branching, loops
- stderr output

Compiles the original `rustc` binary and runs `transfusion migrate`, then
compares both binaries inside Docker `--network=none`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.migrate import _hash_source_tree, migrate_crate
from transfusion.port import DEFAULT_SANDBOX_IMAGE


def _run_docker_bin(bin_dir: Path, bin_name: str, args: list[str], *, image: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    arg_str = " ".join(shlex.quote(a) for a in args)
    cmd = f"/b/{shlex.quote(bin_name)} {arg_str}".rstrip()
    return subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{bin_dir.resolve()}:/b:ro",
            image, "sh", "-c", cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )


def _build_orig_rustc(crate_dir: Path, out_dir: Path, *, image: str) -> Path | None:
    out_dir.mkdir(parents=True, exist_ok=True)
    if (crate_dir / "src" / "lib.rs").is_file():
        cmd = (
            "rustc --edition 2021 --crate-type lib --crate-name fuzz_app -O /src/src/lib.rs -o /tmp/libfuzz_app.rlib && "
            "rustc --edition 2021 -O /src/src/main.rs --extern fuzz_app=/tmp/libfuzz_app.rlib -o /out/orig_bin"
        )
    else:
        cmd = "rustc --edition 2021 -O /src/src/main.rs -o /out/orig_bin"
    proc = subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{crate_dir.resolve()}:/src:ro",
            "-v", f"{out_dir.resolve()}:/out",
            image, "sh", "-c", cmd,
        ],
        capture_output=True, text=True, timeout=120,
    )
    bin_path = out_dir / "orig_bin"
    return bin_path if proc.returncode == 0 and bin_path.is_file() else None


def _gen_program(seed: int) -> tuple[str, dict[str, str], list[tuple[str, list[str], bool]]]:
    """Return (kind, {rel_path: source}, [(case_name, args, is_trap_case), ...])."""
    rng = random.Random(seed)
    kinds = ["arith_trap", "branch_loop", "string_cli", "exit_stderr", "gcd_lib"]
    kind = kinds[seed % len(kinds)]

    if kind == "arith_trap":
        a = rng.randint(-50, 50)
        b = rng.randint(1, 25)
        op = rng.choice(["+", "-", "*"])
        fn_body = f"a {op} b"
        lib_rs = f"pub fn compute(a: i64, b: i64) -> i64 {{\n    {fn_body}\n}}\n"
        main_rs = (
            "fn main() {\n"
            "    let args: Vec<String> = std::env::args().collect();\n"
            "    if args.len() != 3 {\n"
            '        eprintln!("usage: arith <a> <b>");\n'
            "        std::process::exit(2);\n"
            "    }\n"
            "    let a: i64 = match args[1].parse() { Ok(v) => v, Err(_) => { eprintln!(\"bad_a\"); std::process::exit(3); } };\n"
            "    let b: i64 = match args[2].parse() { Ok(v) => v, Err(_) => { eprintln!(\"bad_b\"); std::process::exit(3); } };\n"
            '    println!("{}", fuzz_app::compute(a, b));\n'
            "}\n"
        )
        cases = [
            ("normal", [str(a), str(b)], False),
            ("zero", ["0", "0"], False),
            ("bad_arg", ["xyz", "1"], False),
            ("usage", [], False),
        ]
        if op in ("+", "-"):
            trap_args = [str(9223372036854775807), "1"] if op == "+" else [str(-9223372036854775808), "1"]
            cases.append(("overflow_trap", trap_args, True))
        else:
            cases.append(("overflow_trap", [str(9223372036854775807), "2"], True))
        return kind, {"src/lib.rs": lib_rs, "src/main.rs": main_rs}, cases

    if kind == "branch_loop":
        n_ok = rng.randint(1, 20)
        k = rng.randint(2, 5)
        lib_rs = (
            "pub fn step_sum(n: i64, k: i64) -> i64 {\n"
            "    let mut acc: i64 = 0;\n"
            "    let mut i: i64 = 1;\n"
            "    while i <= n {\n"
            "        if i % k == 0 {\n"
            "            acc += i * 2;\n"
            "        } else {\n"
            "            acc += i;\n"
            "        }\n"
            "        i += 1;\n"
            "    }\n"
            "    acc\n"
            "}\n"
        )
        main_rs = (
            "fn main() {\n"
            "    let args: Vec<String> = std::env::args().collect();\n"
            "    let n: i64 = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(0);\n"
            f'    println!("{{}}", fuzz_app::step_sum(n, {k}));\n'
            "}\n"
        )
        return kind, {"src/lib.rs": lib_rs, "src/main.rs": main_rs}, [
            ("zero", ["0"], False),
            ("neg", ["-3"], False),
            ("normal", [str(n_ok)], False),
            ("empty", [], False),
        ]

    if kind == "string_cli":
        word = "".join(rng.choice("abcdefXYZ0123") for _ in range(rng.randint(3, 10)))
        thresh = rng.randint(2, 6)
        main_rs = (
            "fn main() {\n"
            "    let args: Vec<String> = std::env::args().collect();\n"
            "    let s = args.get(1).map(|x| x.trim()).unwrap_or(\"\");\n"
            "    if s.is_empty() {\n"
            '        eprintln!("empty-input");\n'
            "        std::process::exit(4);\n"
            "    }\n"
            f"    if s.len() > {thresh} {{\n"
            '        println!("LONG:{}:{}", s.len(), s.to_uppercase());\n'
            "    } else {\n"
            '        println!("SHORT:{}:{}", s.len(), s.to_lowercase());\n'
            "    }\n"
            "}\n"
        )
        return kind, {"src/main.rs": main_rs}, [
            ("empty", [], False),
            ("spaces", ["   "], False),
            ("word", [word], False),
            ("short", ["ab"], False),
        ]

    if kind == "exit_stderr":
        code = rng.randint(5, 99)
        tag = f"err-{seed}"
        main_rs = (
            "fn main() {\n"
            "    let args: Vec<String> = std::env::args().collect();\n"
            '    match args.get(1).map(|s| s.as_str()) {\n'
            f'        Some("err") => {{ eprintln!("{tag}"); std::process::exit({code}); }}\n'
            '        Some("ok") => { println!("OK"); }\n'
            '        _ => { eprintln!("bad-mode"); std::process::exit(2); }\n'
            "    }\n"
            "}\n"
        )
        return kind, {"src/main.rs": main_rs}, [
            ("ok", ["ok"], False),
            ("err", ["err"], False),
            ("bad", ["nope"], False),
            ("missing", [], False),
        ]

    # gcd_lib
    a = rng.randint(6, 200)
    b = rng.randint(6, 200)
    lib_rs = (
        "pub fn gcd(mut a: i64, mut b: i64) -> i64 {\n"
        "    if a < 0 { a = -a; }\n"
        "    if b < 0 { b = -b; }\n"
        "    while b != 0 {\n"
        "        let t = a % b;\n"
        "        a = b;\n"
        "        b = t;\n"
        "    }\n"
        "    a\n"
        "}\n"
    )
    main_rs = (
        "fn main() {\n"
        "    let args: Vec<String> = std::env::args().collect();\n"
        "    let a: i64 = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(0);\n"
        "    let b: i64 = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(0);\n"
        '    println!("{}", fuzz_app::gcd(a, b));\n'
        "}\n"
    )
    return kind, {"src/lib.rs": lib_rs, "src/main.rs": main_rs}, [
        ("pair", [str(a), str(b)], False),
        ("neg", [str(-a), str(b)], False),
        ("zero", [str(a), "0"], False),
    ]


def run_fuzz_seed(seed: int, *, image: str) -> dict[str, Any]:
    kind, files, cases = _gen_program(seed)
    with TemporaryDirectory(prefix=f"tf-mig-fuzz-{seed}-") as tmp:
        root = Path(tmp)
        crate = root / "app"
        crate.mkdir(parents=True)
        (crate / "Cargo.toml").write_text(
            '[package]\nname = "fuzz_app"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        for rel, content in files.items():
            p = crate / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

        src_before = _hash_source_tree(crate)
        orig_dir = root / "orig"
        orig_bin = _build_orig_rustc(crate, orig_dir, image=image)
        if orig_bin is None:
            return {"seed": seed, "kind": kind, "status": "orig_build_fail", "source_unchanged": True, "cases": []}

        out_dir = root / "migrated"
        try:
            rep = migrate_crate(crate, out_dir, image=image, use_cache=False, progress=False)
        except Exception as exc:
            return {
                "seed": seed,
                "kind": kind,
                "status": "migrate_fail",
                "error": f"{type(exc).__name__}: {exc}",
                "source_unchanged": _hash_source_tree(crate) == src_before,
                "cases": [],
            }

        unchanged = _hash_source_tree(crate) == src_before and bool(rep.get("source_unchanged"))
        if not rep.get("gate1_ok") or not rep.get("binary"):
            return {
                "seed": seed,
                "kind": kind,
                "status": "migrate_fail",
                "error": str(rep.get("diagnostics")),
                "source_unchanged": unchanged,
                "cases": [],
            }

        mig_bin = Path(rep["binary"])
        case_results = []
        status = "pass"
        for name, args, is_trap in cases:
            o = _run_docker_bin(orig_dir, orig_bin.name, args, image=image)
            m = _run_docker_bin(mig_bin.parent, mig_bin.name, args, image=image)
            if is_trap:
                # For release rustc, arithmetic wraps silently; Blood traps cleanly (exit 101 / trap code).
                # Either exact parity or a detected Blood trap is recorded explicitly as trap_match.
                if (o.returncode, o.stdout, o.stderr) == (m.returncode, m.stdout, m.stderr):
                    res_kind = "pass"
                elif m.returncode == 101 and ("blood trap code=" in m.stderr or "panic" in m.stderr.lower()):
                    res_kind = "trap_match"
                else:
                    res_kind = "mismatch"
                    status = "mismatch"
            else:
                if (o.returncode, o.stdout, o.stderr) == (m.returncode, m.stdout, m.stderr):
                    res_kind = "pass"
                else:
                    res_kind = "mismatch"
                    status = "mismatch"
            case_results.append({
                "name": name,
                "result": res_kind,
                "orig_rc": o.returncode,
                "mig_rc": m.returncode,
                "orig_out": o.stdout[:120],
                "mig_out": m.stdout[:120],
                "orig_err": o.stderr[:120],
                "mig_err": m.stderr[:120],
            })

        if status == "pass" and any(c["result"] == "trap_match" for c in case_results):
            status = "trap_match"

        return {
            "seed": seed,
            "kind": kind,
            "status": status,
            "mode": rep.get("mode", "hybrid"),
            "native_fn_pct": rep.get("native_fn_pct", 0.0),
            "gate1_ok": rep.get("gate1_ok", False),
            "gate2_ok": rep.get("gate2_ok", False),
            "source_unchanged": unchanged,
            "cases": case_results,
        }


def run_fuzz_batch(start_seed: int, count: int, *, image: str = DEFAULT_SANDBOX_IMAGE) -> dict[str, Any]:
    results = []
    for s in range(start_seed, start_seed + count):
        rec = run_fuzz_seed(s, image=image)
        results.append(rec)
        print(
            f"[seed={s:02d}] {rec['kind']:12s} status={rec['status']:10s} "
            f"mode={rec.get('mode', '-'):10s} native={rec.get('native_fn_pct', 0)}% "
            f"unchanged={rec['source_unchanged']}",
            flush=True,
        )

    counts = {
        "total": len(results),
        "pass": sum(1 for r in results if r["status"] == "pass"),
        "trap_match": sum(1 for r in results if r["status"] == "trap_match"),
        "mismatch": sum(1 for r in results if r["status"] == "mismatch"),
        "migrate_fail": sum(1 for r in results if r["status"] == "migrate_fail"),
        "orig_build_fail": sum(1 for r in results if r["status"] == "orig_build_fail"),
        "source_unchanged_all": all(r["source_unchanged"] for r in results),
    }
    return {"image": image, "start_seed": start_seed, "counts": counts, "seeds": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seeded differential fuzz harness for transfusion migrate.")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--image", default=DEFAULT_SANDBOX_IMAGE)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    payload = run_fuzz_batch(args.seed, args.count, image=args.image)
    c = payload["counts"]
    print(
        f"\nFUZZ SUMMARY: total={c['total']} pass={c['pass']} trap_match={c['trap_match']} "
        f"mismatch={c['mismatch']} migrate_fail={c['migrate_fail']} "
        f"orig_build_fail={c['orig_build_fail']} source_unchanged_all={c['source_unchanged_all']}"
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {args.out}")

    return 0 if (c["mismatch"] == 0 and c["migrate_fail"] == 0 and c["orig_build_fail"] == 0 and c["source_unchanged_all"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
