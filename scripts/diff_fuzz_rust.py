#!/usr/bin/env python3
"""Stage 1 differential fuzzer: generate small random supported Rust programs,
lower them deterministically via transfusion, run both Rust (-C overflow-checks=yes)
and Blood inside --network=none Docker, and compare values AND traps/panics.

Saves every seed and mismatch to docs/reports/stage1_fuzz_report.json.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import atomic, mkdir
from transfusion.port import DEFAULT_SANDBOX_IMAGE, PortCase, _blood_literal, _rust_literal, _verify_blood_package
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood

INT_TYPES = ["i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"]
SIGNED_TYPES = {"i8", "i16", "i32", "i64"}
INT_BOUNDS = {
    "i8": (-128, 127), "u8": (0, 255),
    "i16": (-32768, 32767), "u16": (0, 65535),
    "i32": (-2147483648, 2147483647), "u32": (0, 4294967295),
    "i64": (-9223372036854775808, 9223372036854775807), "u64": (0, 18446744073709551615),
}
BIT_WIDTH = {"i8": 8, "u8": 8, "i16": 16, "u16": 16, "i32": 32, "u32": 32, "i64": 64, "u64": 64}


def _rand_int_val(rng: random.Random, ty: str) -> int:
    lo, hi = INT_BOUNDS[ty]
    r = rng.random()
    if r < 0.25:
        choices = [0, 1, lo, hi]
        if ty in SIGNED_TYPES:
            choices.extend([-1, -2, 2, -7, 7, 3, -3])
        else:
            choices.extend([2, 3, 7, 8, 16, 31, 32, 63, 64])
        return rng.choice(choices)
    if r < 0.55:
        return rng.randint(max(lo, -20), min(hi, 20))
    return rng.randint(lo, hi)


def _gen_int_expr(rng: random.Random, vars_: list[tuple[str, str]], ty: str, depth: int) -> str:
    lo, hi = INT_BOUNDS[ty]
    same = [n for n, t in vars_ if t == ty]
    if depth <= 0 or rng.random() < 0.25:
        if same and rng.random() < 0.65:
            return rng.choice(same)
        v = rng.randint(max(lo, -15), min(hi, 15))
        return f"({v}{ty})" if v < 0 else f"{v}{ty}"
    choice = rng.choice([
        "arith", "divrem", "bitwise", "shift_same", "shift_mixed",
        "wrap", "sat", "cast", "if_expr", "unary",
    ])
    if choice == "arith":
        op = rng.choice(["+", "-", "*"])
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        b = _gen_int_expr(rng, vars_, ty, depth - 1)
        return f"({a} {op} {b})"
    if choice == "divrem":
        op = rng.choice(["/", "%"])
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        b = _gen_int_expr(rng, vars_, ty, depth - 1)
        return f"({a} {op} {b})"
    if choice == "bitwise":
        op = rng.choice(["&", "|", "^"])
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        b = _gen_int_expr(rng, vars_, ty, depth - 1)
        return f"({a} {op} {b})"
    if choice == "shift_same":
        op = rng.choice(["<<", ">>"])
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        b = _gen_int_expr(rng, vars_, ty, depth - 1)
        return f"({a} {op} {b})"
    if choice == "shift_mixed":
        op = rng.choice(["<<", ">>"])
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        rty = rng.choice(["u8", "u32", "i32"])
        b = _gen_int_expr(rng, vars_, rty, depth - 1)
        return f"({a} {op} {b})"
    if choice == "wrap":
        m = rng.choice(["wrapping_add", "wrapping_sub", "wrapping_mul"])
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        b = _gen_int_expr(rng, vars_, ty, depth - 1)
        return f"({a}).{m}({b})"
    if choice == "sat" and ty not in SIGNED_TYPES:
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        b = _gen_int_expr(rng, vars_, ty, depth - 1)
        return f"({a}).saturating_sub({b})"
    if choice == "cast":
        src_ty = rng.choice(INT_TYPES)
        a = _gen_int_expr(rng, vars_, src_ty, depth - 1)
        return f"(({a}) as {ty})"
    if choice == "unary":
        a = _gen_int_expr(rng, vars_, ty, depth - 1)
        if ty in SIGNED_TYPES and rng.random() < 0.6:
            return f"(-({a}))"
        return f"(!({a}))"
    # if_expr
    cmp_ty = rng.choice(INT_TYPES)
    c_op = rng.choice(["==", "!=", "<", "<=", ">", ">="])
    ca = _gen_int_expr(rng, vars_, cmp_ty, depth - 1)
    cb = _gen_int_expr(rng, vars_, cmp_ty, depth - 1)
    t = _gen_int_expr(rng, vars_, ty, depth - 1)
    e = _gen_int_expr(rng, vars_, ty, depth - 1)
    return f"(if ({ca} {c_op} {cb}) {{ {t} }} else {{ {e} }})"


def _gen_program(seed: int) -> tuple[str, str, list[str], str, list[list[object]]]:
    rng = random.Random(seed)
    family = seed % 5
    if family == 0:
        # Pure integer expression program with mixed shifts/casts/wrapping/divrem
        ty = rng.choice(INT_TYPES)
        p1_ty = rng.choice(INT_TYPES)
        p2_ty = rng.choice(INT_TYPES)
        params = [ty, p1_ty, p2_ty]
        vars_ = [("a", ty), ("b", p1_ty), ("c", p2_ty)]
        body = _gen_int_expr(rng, vars_, ty, rng.randint(2, 3))
        src = f"pub fn f_{seed}(a: {ty}, b: {p1_ty}, c: {p2_ty}) -> {ty} {{\n    {body}\n}}\n"
        inputs = [[_rand_int_val(rng, t) for t in params] for _ in range(16)]
        return src, f"f_{seed}", params, ty, inputs

    if family == 1:
        # Loops, mutability, assign_op, break/continue
        ty = rng.choice(["i32", "u32", "i64", "u64", "u8", "i8"])
        n_lim = rng.randint(0, 12)
        op = rng.choice(["+=", "-=", "^="])
        inclusive = rng.choice([True, False])
        rr = f"..={n_lim}" if inclusive else f"..{n_lim}"
        src = (
            f"pub fn f_{seed}(a: {ty}, b: {ty}) -> {ty} {{\n"
            f"    let mut acc: {ty} = a;\n"
            f"    for i in 0{ty}{rr} {{\n"
            f"        if i == 2{ty} {{ continue; }}\n"
            f"        if i > 7{ty} {{ break; }}\n"
            f"        acc {op} (i.wrapping_add(b));\n"
            f"    }}\n"
            f"    acc\n"
            f"}}\n"
        )
        inputs = [[_rand_int_val(rng, ty), _rand_int_val(rng, ty)] for _ in range(16)]
        return src, f"f_{seed}", [ty, ty], ty, inputs

    if family == 2:
        # Explicit mixed-width shift & edge-case stress program
        lty = rng.choice(["u8", "i8", "u16", "u32", "i32", "u64", "i64"])
        rty = rng.choice(["u8", "u32", "i32", "u64"])
        op = rng.choice(["<<", ">>"])
        src = f"pub fn f_{seed}(a: {lty}, b: {rty}) -> {lty} {{\n    a {op} b\n}}\n"
        shift_edges = [0, 1, 7, 8, 15, 16, 31, 32, 63, 64, 127, 255, 256, 257, -1, -256]
        inputs = []
        for _ in range(16):
            lv = _rand_int_val(rng, lty)
            lo_r, hi_r = INT_BOUNDS[rty]
            valid_sh = [s for s in shift_edges if lo_r <= s <= hi_r]
            rv = rng.choice(valid_sh)
            inputs.append([lv, rv])
        return src, f"f_{seed}", [lty, rty], lty, inputs

    if family == 3:
        # String & Unicode ops
        op = rng.choice([
            "len", "is_empty", "is_ascii", "trim_ascii_eq", "eq_ignore_ascii_case",
            "starts_with", "ends_with", "contains", "strip_prefix_some", "chars_count",
        ])
        pool = [
            "", "a", "A", "abc", "ABC", " \t\n\x0c\ra \r\n ", "\x0ba\x0b",
            "\u00a0a\u00a0", "héllo", "🦀", "a\u0000b", "line1\nline2",
            "café", "CAFÉ", "\u2028x\u2029", "foo_bar", "foo", "bar",
        ]
        if op == "len":
            src = f"pub fn f_{seed}(s: &str) -> usize {{ s.len() }}\n"
            return src, f"f_{seed}", ["str"], "usize", [[rng.choice(pool)] for _ in range(12)]
        if op == "is_empty":
            src = f"pub fn f_{seed}(s: &str) -> bool {{ s.is_empty() }}\n"
            return src, f"f_{seed}", ["str"], "bool", [[rng.choice(pool)] for _ in range(12)]
        if op == "is_ascii":
            src = f"pub fn f_{seed}(s: &str) -> bool {{ s.is_ascii() }}\n"
            return src, f"f_{seed}", ["str"], "bool", [[rng.choice(pool)] for _ in range(12)]
        if op == "trim_ascii_eq":
            src = f"pub fn f_{seed}(s: &str) -> bool {{ s.trim_ascii().len() == s.len() }}\n"
            return src, f"f_{seed}", ["str"], "bool", [[rng.choice(pool)] for _ in range(12)]
        if op == "eq_ignore_ascii_case":
            src = f"pub fn f_{seed}(a: &str, b: &str) -> bool {{ a.eq_ignore_ascii_case(b) }}\n"
            return src, f"f_{seed}", ["str", "str"], "bool", [[rng.choice(pool), rng.choice(pool)] for _ in range(12)]
        if op in ("starts_with", "ends_with", "contains"):
            src = f"pub fn f_{seed}(a: &str, b: &str) -> bool {{ a.{op}(b) }}\n"
            return src, f"f_{seed}", ["str", "str"], "bool", [[rng.choice(pool), rng.choice(pool)] for _ in range(12)]
        if op == "strip_prefix_some":
            src = f"pub fn f_{seed}(a: &str, b: &str) -> bool {{ a.strip_prefix(b).is_some() }}\n"
            return src, f"f_{seed}", ["str", "str"], "bool", [[rng.choice(pool), rng.choice(pool)] for _ in range(12)]
        src = (
            f"pub fn f_{seed}(s: &str) -> usize {{\n"
            f"    let mut n: usize = 0;\n"
            f"    for _c in s.chars() {{ n += 1; }}\n"
            f"    n\n"
            f"}}\n"
        )
        return src, f"f_{seed}", ["str"], "usize", [[rng.choice(pool)] for _ in range(12)]

    # family == 4: Option combinators + match + &mut param + eval order
    ty = rng.choice(["i32", "u32", "i16"])
    src = (
        f"pub fn f_{seed}(x: Option<{ty}>, y: {ty}) -> {ty} {{\n"
        f"    let base = x.unwrap_or(y);\n"
        f"    match base {{\n"
        f"        0 => y.wrapping_add(1),\n"
        f"        1 | 2 => base.wrapping_mul(3),\n"
        f"        _ => if base > 0 {{ base.wrapping_sub(1) }} else {{ base.wrapping_add(1) }},\n"
        f"    }}\n"
        f"}}\n"
    )
    inputs = []
    for _ in range(16):
        opt = {"__option__": "None"} if rng.random() < 0.35 else {"__option__": "Some", "value": _rand_int_val(rng, ty), "ty": ty}
        inputs.append([opt, _rand_int_val(rng, ty)])
    return src, f"f_{seed}", [f"Option<{ty}>", ty], ty, inputs


def _classify_rust_panic(msg: str) -> str:
    m = msg.lower()
    if "shift" in m and "overflow" in m:
        return "shift_out_of_bounds"
    if "divide by zero" in m or "remainder with a divisor of zero" in m or "division by zero" in m:
        return "division_by_zero"
    if "overflow" in m or "negate with overflow" in m:
        return "integer_overflow"
    if "index out of bounds" in m:
        return "index_out_of_bounds"
    return "panic_other"


def _classify_blood_trap(msg: str) -> str:
    m = msg.lower()
    if "shift_out_of_bounds" in m:
        return "shift_out_of_bounds"
    if "division_by_zero" in m:
        return "division_by_zero"
    if "integer_overflow" in m:
        return "integer_overflow"
    if "index_out_of_bounds" in m or "out of bounds" in m:
        return "index_out_of_bounds"
    if "blood trap" in m:
        return "trap_other"
    return "non_trap_fail"


def _run_batch_diff(cases_spec: list[tuple[int, str, str, list[str], str, list[list[object]]]]) -> dict:
    """Run all generated programs in batched Docker calls for speed."""
    mismatches = []
    passed_values = 0
    passed_traps = 0
    blocked_lowering = 0
    blocked_compile = 0

    with TemporaryDirectory(prefix="tf-fuzz-") as tmp:
        work = Path(tmp)
        for seed, src, fname, params, res_ty, inputs in cases_spec:
            rs_file = work / f"{fname}.rs"
            rs_file.write_text(src, encoding="utf-8")
            try:
                ir = extract_rust_ir(rs_file, image=DEFAULT_SANDBOX_IMAGE)
                low = lower_rust_ir_to_blood(ir, allow_enums=True)
            except Exception as exc:
                blocked_lowering += 1
                continue
            entry = low["functions"].get(fname)
            if entry is None:
                blocked_lowering += 1
                continue

            # Run each input in Rust using catch_unwind so we distinguish normal return vs panic!
            driver_lines = [
                "#![allow(dead_code, arithmetic_overflow)]",
                "use std::panic::{catch_unwind, AssertUnwindSafe};",
                src,
                "fn main() {",
            ]
            for i, row in enumerate(inputs):
                lits = [_rust_literal(v, t) for v, t in zip(row, params)]
                call = f"{fname}({', '.join(lits)})"
                driver_lines.append(
                    f"    match catch_unwind(AssertUnwindSafe(|| {call})) {{"
                    f' Ok(v) => println!("OK {i} {{:?}}", v),'
                    f' Err(e) => {{ let s = e.downcast_ref::<&str>().copied().or_else(|| e.downcast_ref::<String>().map(|x| x.as_str())).unwrap_or("panic"); println!("PANIC {i} {{}}", s); }}'
                    f" }}"
                )
            driver_lines.append("}")
            drv = work / f"drv_{fname}.rs"
            drv.write_text("\n".join(driver_lines) + "\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{work.resolve()}:/work", "-w", "/work",
                    DEFAULT_SANDBOX_IMAGE, "sh", "-c",
                    f"rustc --edition 2021 -C overflow-checks=yes drv_{fname}.rs -o bin_{fname} && ./bin_{fname}",
                ],
                capture_output=True, text=True, timeout=60,
            )
            if proc.returncode != 0:
                blocked_compile += 1
                continue

            # Parse Rust outcomes
            rust_outcomes: list[tuple[str, str]] = []
            for ln in proc.stdout.splitlines():
                if ln.startswith("OK "):
                    _, _, rest = ln.partition(" ")
                    _, _, val_s = rest.partition(" ")
                    rust_outcomes.append(("OK", val_s.strip()))
                elif ln.startswith("PANIC "):
                    _, _, rest = ln.partition(" ")
                    _, _, msg_s = rest.partition(" ")
                    rust_outcomes.append(("PANIC", _classify_rust_panic(msg_s)))
            if len(rust_outcomes) != len(inputs):
                blocked_compile += 1
                continue

            # Build Blood tests: one test per input so traps don't mask later inputs!
            bpkg = work / f"bpkg_{fname}"
            mkdir(bpkg)
            atomic(bpkg / "package.blood", b'Package {\n    name: "fuzz"\n    version: "0.1.0"\n}\n')
            tblocks = []
            for i, (row, (kind, payload)) in enumerate(zip(inputs, rust_outcomes)):
                bargs = ", ".join(_blood_literal(v, t) for v, t in zip(row, params))
                bcall = f"{entry['symbol']}({bargs})"
                if kind == "OK":
                    if res_ty == "bool":
                        blit = "true" if payload == "true" else "false"
                    elif res_ty == "usize":
                        blit = f"{int(payload)}u64"
                    else:
                        blit = f"{int(payload)}{res_ty}"
                    tblocks.append(f'test "c{i}" {{\n    assert {bcall} == {blit}\n}}')
                else:
                    # Run call; we EXPECT a trap!
                    if res_ty == "bool":
                        tblocks.append(f'test "c{i}" {{\n    let _r = {bcall}\n    assert _r || !_r\n}}')
                    else:
                        tblocks.append(f'test "c{i}" {{\n    let _r = {bcall}\n}}')
            bfile = bpkg / "fuzz.blood"
            bfile.write_text(low["blood_code"] + "\n\n" + "\n\n".join(tblocks) + "\n", encoding="utf-8")
            bproc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{bpkg.resolve()}:/pkg", "-w", "/pkg",
                    DEFAULT_SANDBOX_IMAGE, "sh", "-c", "blood check && blood test",
                ],
                capture_output=True, text=True, timeout=60,
            )
            bout = bproc.stdout + "\n" + bproc.stderr
            if "refused request:" in bout or "[check] rejected" in bout or "[load] rejected" in bout:
                blocked_compile += 1
                mismatches.append({
                    "seed": seed, "kind": "blood_compile_error",
                    "src": src, "diag": bout[-400:],
                })
                continue

            # Parse per-test Blood results
            failed_map: dict[int, str] = {}
            cur_idx: int | None = None
            for ln in bout.splitlines():
                m = re.match(r"^c(\d+)\s+\(depth", ln.strip())
                if m:
                    cur_idx = int(m.group(1))
                    continue
                if cur_idx is not None and "fail " in ln:
                    failed_map[cur_idx] = ln.strip()
                    cur_idx = None

            for i, (row, (kind, payload)) in enumerate(zip(inputs, rust_outcomes)):
                bfail = failed_map.get(i)
                if kind == "OK":
                    if bfail is None:
                        passed_values += 1
                    else:
                        mismatches.append({
                            "seed": seed, "case": i, "kind": "value_or_unexpected_trap",
                            "rust": (kind, payload), "blood_fail": bfail,
                            "args": row, "src": src,
                        })
                else:
                    if bfail is None:
                        mismatches.append({
                            "seed": seed, "case": i, "kind": "missed_trap",
                            "rust_panic": payload, "blood": "returned normally!",
                            "args": row, "src": src,
                        })
                    else:
                        btrap = _classify_blood_trap(bfail)
                        if btrap == payload or (payload == "panic_other" and btrap != "non_trap_fail"):
                            passed_traps += 1
                        else:
                            mismatches.append({
                                "seed": seed, "case": i, "kind": "trap_kind_mismatch",
                                "rust_panic": payload, "blood_trap": btrap,
                                "blood_fail": bfail, "args": row, "src": src,
                            })

    return {
        "total_programs": len(cases_spec),
        "blocked_lowering": blocked_lowering,
        "blocked_compile": blocked_compile,
        "passed_values": passed_values,
        "passed_traps": passed_traps,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed-start", type=int, default=1000)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "reports" / "stage1_fuzz_report.json")
    args = parser.parse_args()

    seeds = [args.seed_start + i for i in range(args.count)]
    specs = [(s, *_gen_program(s)) for s in seeds]
    print(f"Running differential fuzz on {len(specs)} programs (seeds {seeds[0]}..{seeds[-1]})...", flush=True)
    res = _run_batch_diff(specs)
    res["seeds"] = seeds
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(
        f"FUZZ SUMMARY: programs={res['total_programs']} "
        f"blocked_low={res['blocked_lowering']} blocked_cmp={res['blocked_compile']} "
        f"passed_values={res['passed_values']} passed_traps={res['passed_traps']} "
        f"mismatches={res['mismatch_count']}",
        flush=True,
    )
    for mm in res["mismatches"][:10]:
        print(f"  MISMATCH seed={mm['seed']} kind={mm['kind']}: {mm.get('rust') or mm.get('rust_panic')} vs {mm.get('blood') or mm.get('blood_fail') or mm.get('diag','')[:120]}", flush=True)
    return 1 if res["mismatch_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
