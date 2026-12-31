#!/usr/bin/env python3
"""Stage 1 differential fuzzer: generate small random supported Rust programs across
integers, loops, shifts, strings/Unicode, Option/match, structs, enums, traits,
extended strings, collections (Vec/slice/Map/Set), and &mut (including call sequences).

Runs both Rust (-C overflow-checks=yes) and Blood inside --network=none Docker,
and compares return values, mutated &mut state, AND traps/panics.

Saves every seed and mismatch to docs/reports/stage1_fuzz_report.json.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import atomic, mkdir
from transfusion.port import DEFAULT_SANDBOX_IMAGE, _blood_literal, _rust_literal
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood

INT_TYPES = ["i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"]
SIGNED_TYPES = {"i8", "i16", "i32", "i64"}
INT_BOUNDS = {
    "i8": (-128, 127), "u8": (0, 255),
    "i16": (-32768, 32767), "u16": (0, 65535),
    "i32": (-2147483648, 2147483647), "u32": (0, 4294967295),
    "i64": (-9223372036854775808, 9223372036854775807), "u64": (0, 18446744073709551615),
}

STRING_POOL = [
    "", "a", "A", "abc", "ABC", " \t\n\x0c\ra \r\n ", "\x0ba\x0b",
    "\u00a0a\u00a0", "\u3000hi\u3000", "\u0085x\u0085", "\u2003y\u2003",
    "\ufeffz", "\u200bz\u200b", "héllo", "🦀", "a\u0000b", "line1\nline2",
    "café", "CAFÉ", "\u2028x\u2029", "foo_bar", "foo", "bar", "0123",
]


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


def _rand_small_int(rng: random.Random, ty: str) -> int:
    lo, hi = INT_BOUNDS[ty]
    return rng.randint(max(lo, -50), min(hi, 50))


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
    cmp_ty = rng.choice(INT_TYPES)
    c_op = rng.choice(["==", "!=", "<", "<=", ">", ">="])
    ca = _gen_int_expr(rng, vars_, cmp_ty, depth - 1)
    cb = _gen_int_expr(rng, vars_, cmp_ty, depth - 1)
    t = _gen_int_expr(rng, vars_, ty, depth - 1)
    e = _gen_int_expr(rng, vars_, ty, depth - 1)
    return f"(if ({ca} {c_op} {cb}) {{ {t} }} else {{ {e} }})"


def _rust_fmt_expr(expr: str, ty: str) -> str:
    """Return a Rust expression yielding a String encoding parseable by Python json.loads."""
    if ty == "bool":
        return f'format!("{{}}", {expr})'
    if ty in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize"):
        return f'format!("{{}}", {expr})'
    if ty in ("str", "String", "&str"):
        return f'format!("{{:?}}", {expr})'
    if ty == "()":
        return '"null".to_string()'
    return f'format!("{{:?}}", {expr})'


def _gen_program(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    family = seed % 11
    fname = f"f_{seed}"

    if family == 0:
        ty = rng.choice(INT_TYPES)
        p1_ty = rng.choice(INT_TYPES)
        p2_ty = rng.choice(INT_TYPES)
        params = [ty, p1_ty, p2_ty]
        vars_ = [("a", ty), ("b", p1_ty), ("c", p2_ty)]
        body = _gen_int_expr(rng, vars_, ty, rng.randint(2, 3))
        src = f"pub fn {fname}(a: {ty}, b: {p1_ty}, c: {p2_ty}) -> {ty} {{\n    {body}\n}}\n"
        inputs = [[_rand_int_val(rng, t) for t in params] for _ in range(16)]
        return {"family": "ints", "src": src, "fn": fname, "params": params, "ret": ty, "inputs": inputs}

    if family == 1:
        ty = rng.choice(["i32", "u32", "i64", "u64", "u8", "i8"])
        n_lim = rng.randint(0, 12)
        op = rng.choice(["+=", "-=", "^="])
        inclusive = rng.choice([True, False])
        rr = f"..={n_lim}" if inclusive else f"..{n_lim}"
        src = (
            f"pub fn {fname}(a: {ty}, b: {ty}) -> {ty} {{\n"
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
        return {"family": "loops", "src": src, "fn": fname, "params": [ty, ty], "ret": ty, "inputs": inputs}

    if family == 2:
        lty = rng.choice(["u8", "i8", "u16", "u32", "i32", "u64", "i64"])
        rty = rng.choice(["u8", "u32", "i32", "u64"])
        op = rng.choice(["<<", ">>"])
        src = f"pub fn {fname}(a: {lty}, b: {rty}) -> {lty} {{\n    a {op} b\n}}\n"
        shift_edges = [0, 1, 7, 8, 15, 16, 31, 32, 63, 64, 127, 255, 256, 257, -1, -256]
        inputs = []
        for _ in range(16):
            lv = _rand_int_val(rng, lty)
            lo_r, hi_r = INT_BOUNDS[rty]
            valid_sh = [s for s in shift_edges if lo_r <= s <= hi_r]
            inputs.append([lv, rng.choice(valid_sh)])
        return {"family": "shifts", "src": src, "fn": fname, "params": [lty, rty], "ret": lty, "inputs": inputs}

    if family == 3:
        op = rng.choice([
            "len", "is_empty", "is_ascii", "trim_ascii_eq", "eq_ignore_ascii_case",
            "starts_with", "ends_with", "contains", "strip_prefix_some", "chars_count",
        ])
        if op == "len":
            src = f"pub fn {fname}(s: &str) -> usize {{ s.len() }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str"], "ret": "usize", "inputs": [[rng.choice(STRING_POOL)] for _ in range(12)]}
        if op == "is_empty":
            src = f"pub fn {fname}(s: &str) -> bool {{ s.is_empty() }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL)] for _ in range(12)]}
        if op == "is_ascii":
            src = f"pub fn {fname}(s: &str) -> bool {{ s.is_ascii() }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL)] for _ in range(12)]}
        if op == "trim_ascii_eq":
            src = f"pub fn {fname}(s: &str) -> bool {{ s.trim_ascii().len() == s.len() }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL)] for _ in range(12)]}
        if op == "eq_ignore_ascii_case":
            src = f"pub fn {fname}(a: &str, b: &str) -> bool {{ a.eq_ignore_ascii_case(b) }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str", "str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL), rng.choice(STRING_POOL)] for _ in range(12)]}
        if op in ("starts_with", "ends_with", "contains"):
            src = f"pub fn {fname}(a: &str, b: &str) -> bool {{ a.{op}(b) }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str", "str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL), rng.choice(STRING_POOL)] for _ in range(12)]}
        if op == "strip_prefix_some":
            src = f"pub fn {fname}(a: &str, b: &str) -> bool {{ a.strip_prefix(b).is_some() }}\n"
            return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str", "str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL), rng.choice(STRING_POOL)] for _ in range(12)]}
        src = (
            f"pub fn {fname}(s: &str) -> usize {{\n"
            f"    let mut n: usize = 0;\n"
            f"    for _c in s.chars() {{ n += 1; }}\n"
            f"    n\n"
            f"}}\n"
        )
        return {"family": "strings_basic", "src": src, "fn": fname, "params": ["str"], "ret": "usize", "inputs": [[rng.choice(STRING_POOL)] for _ in range(12)]}

    if family == 4:
        ty = rng.choice(["i32", "u32", "i16"])
        src = (
            f"pub fn {fname}(x: Option<{ty}>, y: {ty}) -> {ty} {{\n"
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
        return {"family": "option_match", "src": src, "fn": fname, "params": [f"Option<{ty}>", ty], "ret": ty, "inputs": inputs}

    if family == 5:
        # Structs: named fields, nested struct, tuple struct, returning struct & scalar
        subkind = rng.choice(["named_method", "tuple_struct", "nested_struct"])
        ty = rng.choice(["i32", "u32", "u64"])
        if subkind == "named_method":
            k = rng.randint(1, 7)
            src = (
                f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                f"pub struct Pair_{seed} {{ pub a: {ty}, pub b: {ty}, pub flag: bool }}\n"
                f"pub fn {fname}(p: Pair_{seed}, x: {ty}) -> Pair_{seed} {{\n"
                f"    let na = if p.flag {{ p.a.wrapping_add(x) }} else {{ p.a.wrapping_sub(x) }};\n"
                f"    let nb = p.b.wrapping_mul({k}{ty}).wrapping_add(na);\n"
                f"    Pair_{seed} {{ a: na, b: nb, flag: !p.flag }}\n"
                f"}}\n"
            )
            sname = f"Pair_{seed}"
            inputs = [
                [{"__struct__": sname, "fields": {"a": [_rand_int_val(rng, ty), ty], "b": [_rand_int_val(rng, ty), ty], "flag": [rng.choice([True, False]), "bool"]}}, _rand_int_val(rng, ty)]
                for _ in range(12)
            ]
            return {
                "family": "structs", "src": src, "fn": fname, "params": [sname, ty], "ret": sname,
                "inputs": inputs, "struct_schema": {sname: [("a", ty), ("b", ty), ("flag", "bool")]},
            }
        if subkind == "tuple_struct":
            src = (
                f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                f"pub struct Wrap_{seed}(pub {ty}, pub bool);\n"
                f"pub fn {fname}(w: Wrap_{seed}, d: {ty}) -> {ty} {{\n"
                f"    if w.1 {{ w.0.wrapping_add(d) }} else {{ w.0.wrapping_sub(d) }}\n"
                f"}}\n"
            )
            sname = f"Wrap_{seed}"
            inputs = [
                [{"__struct__": sname, "tuple_struct": True, "fields": {"f0": [_rand_int_val(rng, ty), ty], "f1": [rng.choice([True, False]), "bool"]}}, _rand_int_val(rng, ty)]
                for _ in range(12)
            ]
            return {"family": "structs", "src": src, "fn": fname, "params": [sname, ty], "ret": ty, "inputs": inputs}
        # nested struct
        src = (
            f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
            f"pub struct Inner_{seed} {{ pub x: {ty}, pub y: {ty} }}\n"
            f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
            f"pub struct Outer_{seed} {{ pub inner: Inner_{seed}, pub tag: u8 }}\n"
            f"pub fn {fname}(o: Outer_{seed}) -> {ty} {{\n"
            f"    if o.tag == 0 {{ o.inner.x.wrapping_add(o.inner.y) }} else {{ o.inner.x.wrapping_sub(o.inner.y) }}\n"
            f"}}\n"
        )
        iname, oname = f"Inner_{seed}", f"Outer_{seed}"
        inputs = [
            [{"__struct__": oname, "fields": {
                "inner": [{"__struct__": iname, "fields": {"x": [_rand_int_val(rng, ty), ty], "y": [_rand_int_val(rng, ty), ty]}}, iname],
                "tag": [rng.choice([0, 1, 2, 255]), "u8"],
            }}]
            for _ in range(12)
        ]
        return {"family": "structs", "src": src, "fn": fname, "params": [oname], "ret": ty, "inputs": inputs}

    if family == 6:
        # Enums: unit, tuple variants, struct variants, guards, OR patterns, range patterns
        subkind = rng.choice(["unit_match", "tuple_variants", "range_guard"])
        if subkind == "unit_match":
            src = (
                f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                f"pub enum Mode_{seed} {{ Alpha, Beta, Gamma, Delta }}\n"
                f"pub fn {fname}(m: Mode_{seed}, x: i32) -> i32 {{\n"
                f"    match m {{\n"
                f"        Mode_{seed}::Alpha => x.wrapping_add(1),\n"
                f"        Mode_{seed}::Beta | Mode_{seed}::Gamma => x.wrapping_mul(2),\n"
                f"        Mode_{seed}::Delta => x.wrapping_sub(3),\n"
                f"    }}\n"
                f"}}\n"
            )
            ename = f"Mode_{seed}"
            vs = ["Alpha", "Beta", "Gamma", "Delta"]
            inputs = [[{"__enum__": ename, "variant": rng.choice(vs)}, _rand_int_val(rng, "i32")] for _ in range(12)]
            return {"family": "enums", "src": src, "fn": fname, "params": [ename, "i32"], "ret": "i32", "inputs": inputs}
        if subkind == "tuple_variants":
            src = (
                f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                f"pub enum Cmd_{seed} {{ Set(i32), Add(i32, i32), Clear }}\n"
                f"pub fn {fname}(c: Cmd_{seed}, cur: i32) -> i32 {{\n"
                f"    match c {{\n"
                f"        Cmd_{seed}::Set(v) => v,\n"
                f"        Cmd_{seed}::Add(a, b) => cur.wrapping_add(a).wrapping_add(b),\n"
                f"        Cmd_{seed}::Clear => 0,\n"
                f"    }}\n"
                f"}}\n"
            )
            ename = f"Cmd_{seed}"
            inputs = []
            for _ in range(12):
                v = rng.choice(["Set", "Add", "Clear"])
                if v == "Set":
                    ev = {"__enum__": ename, "variant": "Set", "fields": [[_rand_int_val(rng, "i32"), "i32"]]}
                elif v == "Add":
                    ev = {"__enum__": ename, "variant": "Add", "fields": [[_rand_int_val(rng, "i32"), "i32"], [_rand_int_val(rng, "i32"), "i32"]]}
                else:
                    ev = {"__enum__": ename, "variant": "Clear"}
                inputs.append([ev, _rand_int_val(rng, "i32")])
            return {"family": "enums", "src": src, "fn": fname, "params": [ename, "i32"], "ret": "i32", "inputs": inputs}
        # range + guard
        src = (
            f"pub fn {fname}(b: u8, flag: bool) -> u8 {{\n"
            f"    match b {{\n"
            f"        b'0'..=b'9' => b - b'0',\n"
            f"        b'a'..=b'f' if flag => b - b'a' + 10,\n"
            f"        b'A'..=b'F' => b - b'A' + 10,\n"
            f"        _ => 255,\n"
            f"    }}\n"
            f"}}\n"
        )
        bpool = [0, 47, 48, 53, 57, 58, 64, 65, 70, 71, 96, 97, 102, 103, 255]
        inputs = [[rng.choice(bpool), rng.choice([True, False])] for _ in range(16)]
        return {"family": "enums", "src": src, "fn": fname, "params": ["u8", "bool"], "ret": "u8", "inputs": inputs}

    if family == 7:
        # Traits: impl Default, duplicate impl Into<String>, impl AsRef<[u8]>
        subkind = rng.choice(["custom_default", "dup_into_string", "as_ref_bytes"])
        if subkind == "custom_default":
            init_a = rng.randint(1, 99)
            init_b = rng.randint(1, 99)
            src = (
                f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                f"pub struct Cfg_{seed} {{ pub a: u32, pub b: u32 }}\n"
                f"impl Default for Cfg_{seed} {{\n"
                f"    fn default() -> Self {{ Cfg_{seed} {{ a: {init_a}, b: {init_b} }} }}\n"
                f"}}\n"
                f"pub fn {fname}(x: u32) -> u32 {{\n"
                f"    let d: Cfg_{seed} = Default::default();\n"
                f"    d.a.wrapping_add(d.b).wrapping_add(x)\n"
                f"}}\n"
            )
            inputs = [[_rand_int_val(rng, "u32")] for _ in range(12)]
            return {"family": "traits", "src": src, "fn": fname, "params": ["u32"], "ret": "u32", "inputs": inputs}
        if subkind == "dup_into_string":
            src = (
                f"pub fn {fname}(a: impl Into<String>, b: impl Into<String>) -> usize {{\n"
                f"    let mut sa = a.into();\n"
                f"    let sb = b.into();\n"
                f"    sa.push_str(sb.as_str());\n"
                f"    sa.len()\n"
                f"}}\n"
            )
            inputs = [[rng.choice(STRING_POOL), rng.choice(STRING_POOL)] for _ in range(12)]
            return {"family": "traits", "src": src, "fn": fname, "params": ["String", "String"], "ret": "usize", "inputs": inputs}
        # as_ref_bytes
        src = (
            f"pub fn {fname}(data: impl AsRef<[u8]>) -> u32 {{\n"
            f"    let bytes = data.as_ref();\n"
            f"    let mut h: u32 = 2166136261;\n"
            f"    for b in bytes.iter() {{\n"
            f"        h = (h ^ (*b as u32)).wrapping_mul(16777619);\n"
            f"    }}\n"
            f"    h\n"
            f"}}\n"
        )
        bpools = [b"", b"a", b"abc", b"hello", b"\x00\xff\x80", b"transfusion", b"0123456789"]
        inputs = [[list(rng.choice(bpools))] for _ in range(12)]
        return {"family": "traits", "src": src, "fn": fname, "params": ["&[u8]"], "ret": "u32", "inputs": inputs}

    if family == 8:
        # Strings extended: trim() (Unicode White_Space), push_str/clear/with_capacity, to_string
        op = rng.choice(["trim_len", "trim_eq", "build_str", "int_to_str_len", "strip_suffix_some"])
        if op == "trim_len":
            src = f"pub fn {fname}(s: &str) -> usize {{ s.trim().len() }}\n"
            return {"family": "strings_ext", "src": src, "fn": fname, "params": ["str"], "ret": "usize", "inputs": [[rng.choice(STRING_POOL)] for _ in range(16)]}
        if op == "trim_eq":
            src = f"pub fn {fname}(s: &str) -> bool {{ s.trim() == s }}\n"
            return {"family": "strings_ext", "src": src, "fn": fname, "params": ["str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL)] for _ in range(16)]}
        if op == "build_str":
            src = (
                f"pub fn {fname}(a: &str, b: &str, clear_first: bool) -> String {{\n"
                f"    let mut out = String::with_capacity(a.len() + b.len());\n"
                f"    out.push_str(a);\n"
                f"    if clear_first {{ out.clear(); }}\n"
                f"    out.push_str(b);\n"
                f"    out\n"
                f"}}\n"
            )
            inputs = [[rng.choice(STRING_POOL), rng.choice(STRING_POOL), rng.choice([True, False])] for _ in range(12)]
            return {"family": "strings_ext", "src": src, "fn": fname, "params": ["str", "str", "bool"], "ret": "String", "inputs": inputs}
        if op == "int_to_str_len":
            src = f"pub fn {fname}(x: i32) -> String {{ x.to_string() }}\n"
            inputs = [[_rand_int_val(rng, "i32")] for _ in range(16)]
            return {"family": "strings_ext", "src": src, "fn": fname, "params": ["i32"], "ret": "String", "inputs": inputs}
        src = f"pub fn {fname}(a: &str, b: &str) -> bool {{ a.strip_suffix(b).is_some() }}\n"
        return {"family": "strings_ext", "src": src, "fn": fname, "params": ["str", "str"], "ret": "bool", "inputs": [[rng.choice(STRING_POOL), rng.choice(STRING_POOL)] for _ in range(12)]}

    if family == 9:
        # Collections: Vec push/pop/last/extend/iterators, slices starts_with/ends_with/split_at
        subkind = rng.choice(["vec_iter", "vec_ops", "slice_eq", "slice_split_at"])
        if subkind == "vec_iter":
            thresh = rng.randint(-10, 10)
            src = (
                f"pub fn {fname}(xs: Vec<i32>) -> i32 {{\n"
                f"    xs.iter().filter(|x| **x > {thresh}).map(|x| x.wrapping_mul(2)).fold(0i32, |acc, x| acc.wrapping_add(x))\n"
                f"}}\n"
            )
            inputs = [[[_rand_small_int(rng, "i32") for _ in range(rng.randint(0, 6))]] for _ in range(12)]
            return {"family": "collections", "src": src, "fn": fname, "params": ["Vec<i32>"], "ret": "i32", "inputs": inputs}
        if subkind == "vec_ops":
            src = (
                f"pub fn {fname}(xs: &[u8], extra: u8) -> u64 {{\n"
                f"    let mut v: Vec<u8> = Vec::with_capacity(xs.len() + 1);\n"
                f"    v.extend_from_slice(xs);\n"
                f"    v.push(extra);\n"
                f"    let last = v.pop().unwrap_or(0);\n"
                f"    (v.len() as u64) + (last as u64) + (v.last().copied().unwrap_or(0) as u64)\n"
                f"}}\n"
            )
            inputs = [[[rng.randint(0, 255) for _ in range(rng.randint(0, 6))], rng.randint(0, 255)] for _ in range(12)]
            return {"family": "collections", "src": src, "fn": fname, "params": ["&[u8]", "u8"], "ret": "u64", "inputs": inputs}
        if subkind == "slice_eq":
            op = rng.choice(["starts_with", "ends_with"])
            src = f"pub fn {fname}(a: &[u8], b: &[u8]) -> bool {{ a.{op}(b) }}\n"
            pool = [[], [0], [1], [1, 2], [1, 2, 3], [2, 3], [0, 1, 2, 3, 4], [255, 128]]
            inputs = [[rng.choice(pool), rng.choice(pool)] for _ in range(16)]
            return {"family": "collections", "src": src, "fn": fname, "params": ["&[u8]", "&[u8]"], "ret": "bool", "inputs": inputs}
        # slice split_at (also exercises panic on mid > len!)
        src = (
            f"pub fn {fname}(a: &[u8], mid: usize) -> usize {{\n"
            f"    let (l, r) = a.split_at(mid);\n"
            f"    l.len().wrapping_mul(100).wrapping_add(r.len())\n"
            f"}}\n"
        )
        inputs = [[[rng.randint(0, 255) for _ in range(rng.randint(0, 6))], rng.choice([0, 1, 2, 3, 5, 7])] for _ in range(16)]
        return {"family": "collections", "src": src, "fn": fname, "params": ["&[u8]", "usize"], "ret": "usize", "inputs": inputs}

    # family == 10: &mut params and &mut self methods (comparing return AND mutated state!)
    subkind = rng.choice(["mut_self_struct", "mut_free_scalar", "mut_vec_push"])
    if subkind == "mut_self_struct":
        sname = f"Acc_{seed}"
        mname = f"step_{seed}"
        src = (
            f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
            f"pub struct {sname} {{ pub sum: i32, pub count: u32 }}\n"
            f"impl {sname} {{\n"
            f"    pub fn {mname}(&mut self, delta: i32) -> i32 {{\n"
            f"        let prev = self.sum;\n"
            f"        self.sum = self.sum.wrapping_add(delta);\n"
            f"        self.count = self.count.wrapping_add(1);\n"
            f"        prev\n"
            f"    }}\n"
            f"}}\n"
        )
        inputs = [
            [{"__struct__": sname, "fields": {"sum": [_rand_int_val(rng, "i32"), "i32"], "count": [_rand_int_val(rng, "u32"), "u32"]}}, _rand_int_val(rng, "i32")]
            for _ in range(12)
        ]
        return {
            "family": "mut_ref", "src": src, "fn": f"{sname}.{mname}",
            "params": [sname, "i32"], "ret": "i32", "mut_ref_params": [True, False],
            "inputs": inputs, "struct_schema": {sname: [("sum", "i32"), ("count", "u32")]},
        }
    if subkind == "mut_free_scalar":
        src = (
            f"pub fn {fname}(a: &mut i32, b: &mut i32, k: i32) -> i32 {{\n"
            f"    let tmp = *a;\n"
            f"    *a = (*b).wrapping_add(k);\n"
            f"    *b = tmp.wrapping_sub(k);\n"
            f"    (*a).wrapping_add(*b)\n"
            f"}}\n"
        )
        inputs = [[_rand_int_val(rng, "i32"), _rand_int_val(rng, "i32"), _rand_int_val(rng, "i32")] for _ in range(12)]
        return {
            "family": "mut_ref", "src": src, "fn": fname,
            "params": ["i32", "i32", "i32"], "ret": "i32", "mut_ref_params": [True, True, False],
            "inputs": inputs,
        }
    # mut Vec
    src = (
        f"pub fn {fname}(v: &mut Vec<u8>, b: u8) -> usize {{\n"
        f"    v.push(b);\n"
        f"    if b > 128 {{ v.push(b ^ 0xff); }}\n"
        f"    v.len()\n"
        f"}}\n"
    )
    inputs = [[[rng.randint(0, 255) for _ in range(rng.randint(0, 4))], rng.randint(0, 255)] for _ in range(12)]
    return {
        "family": "mut_ref", "src": src, "fn": fname,
        "params": ["Vec<u8>", "u8"], "ret": "usize", "mut_ref_params": [True, False],
        "inputs": inputs,
    }


def _classify_rust_panic(msg: str) -> str:
    m = msg.lower()
    if "shift" in m and "overflow" in m:
        return "shift_out_of_bounds"
    if "divide by zero" in m or "remainder with a divisor of zero" in m or "division by zero" in m:
        return "division_by_zero"
    if "overflow" in m or "negate with overflow" in m:
        return "integer_overflow"
    if "index out of bounds" in m or "mid > len" in m:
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
    if "index_out_of_bounds" in m or "out of bounds" in m or "split_at" in m or "bounds_check" in m:
        return "index_out_of_bounds"
    if "blood trap" in m:
        return "trap_other"
    return "non_trap_fail"


def _rust_emit_val_code(expr: str, ty: str, schemas: dict[str, list[tuple[str, str]]]) -> str:
    if ty == "bool":
        return f'if {expr} {{ "true".to_string() }} else {{ "false".to_string() }}'
    if ty in INT_TYPES or ty in ("usize", "isize"):
        return f'format!("{{}}", {expr})'
    if ty in ("str", "String", "&str"):
        # Emit JSON string safely
        return (
            f'{{ let mut __s = String::from("\\""); '
            f'for __ch in ({expr}).chars() {{ '
            f'match __ch {{ '
            f'\'"\' => __s.push_str("\\\\\\""), '
            f'\'\\\\\' => __s.push_str("\\\\\\\\"), '
            f'\'\\n\' => __s.push_str("\\\\n"), '
            f'\'\\r\' => __s.push_str("\\\\r"), '
            f'\'\\t\' => __s.push_str("\\\\t"), '
            f'__c if (__c as u32) < 0x20 => __s.push_str(&format!("\\\\u{{:04x}}", __c as u32)), '
            f'__c => __s.push(__c), '
            f'}} }} __s.push(\'"\'); __s }}'
        )
    if ty.startswith("Vec<") and ty.endswith(">"):
        inner = ty[4:-1].strip()
        ic = _rust_emit_val_code("*__el", inner, schemas)
        return f'format!("[{{}}]", ({expr}).iter().map(|__el| {ic}).collect::<Vec<String>>().join(","))'
    if ty in schemas:
        parts = []
        for fn, fty in schemas[ty]:
            fc = _rust_emit_val_code(f"{expr}.{fn}", fty, schemas)
            parts.append(f'format!("\\"{fn}\\":{{}}", {fc})')
        return f'format!("{{{{{{}}}}}}", vec![{", ".join(parts)}].join(","))'
    return f'format!("{{:?}}", {expr})'


def _blood_assert_eq_val(expr: str, val: Any, ty: str, schemas: dict[str, list[tuple[str, str]]], counter: list[int]) -> list[str]:
    if ty == "bool":
        return [f"assert ({expr}) == {'true' if val else 'false'}"]
    if ty in INT_TYPES:
        return [f"assert ({expr}) == {int(val)}{ty}"]
    if ty == "usize":
        return [f"assert ({expr}) == {int(val)}u64"]
    if ty == "isize":
        return [f"assert ({expr}) == {int(val)}i64"]
    if ty in ("str", "String", "&str"):
        return [f"assert ({expr}) == {_blood_literal(str(val), 'String')}"]
    if ty.startswith("Vec<") and ty.endswith(">"):
        inner = ty[4:-1].strip()
        counter[0] += 1
        rv = f"_vec{counter[0]}"
        out = [f"let {rv} = {expr}", f"assert {rv}.len() == {len(val)}u64"]
        for i, x in enumerate(val):
            counter[0] += 1
            ev = f"_ve{counter[0]}"
            sub = _blood_assert_eq_val(ev, x, inner, schemas, counter)
            out.append(f"match {rv}.get_cloned({i}u64) {{ .Some({ev}) => {{ {'; '.join(sub)} }}, .None => {{ assert false }}, }}")
        return out
    if ty in schemas and isinstance(val, dict):
        counter[0] += 1
        rv = f"_st{counter[0]}"
        out = [f"let {rv} = {expr}"]
        for fn, fty in schemas[ty]:
            out.extend(_blood_assert_eq_val(f"{rv}.{fn}", val[fn], fty, schemas, counter))
        return out
    return [f"assert ({expr}) == {_blood_literal(val, ty)}"]


def _run_one_program(spec: tuple[int, dict[str, Any]]) -> dict[str, Any]:
    seed, prog = spec
    src = prog["src"]
    fname = prog["fn"]
    params = prog["params"]
    res_ty = prog["ret"]
    inputs = prog["inputs"]
    mut_ref = prog.get("mut_ref_params") or []
    schemas = prog.get("struct_schema") or {}
    family = prog["family"]

    with TemporaryDirectory(prefix=f"tf-fuzz-{seed}-") as tmp:
        work = Path(tmp)
        rs_file = work / "prog.rs"
        rs_file.write_text(src, encoding="utf-8")
        try:
            ir = extract_rust_ir(rs_file, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
        except Exception as exc:
            return {"seed": seed, "family": family, "status": "blocked_lowering", "reason": str(exc)[:200]}
        entry = low["functions"].get(fname) or low["methods"].get(fname)
        if entry is None:
            blk = low.get("skipped") or low.get("blocked") or []
            reason = str(blk[0])[:200] if blk else f"function {fname} not lowered"
            return {"seed": seed, "family": family, "status": "blocked_lowering", "reason": reason}

        def _fuzz_rust_lit(v: Any, t: str) -> str:
            if isinstance(v, dict) and v.get("tuple_struct"):
                vals = [v["fields"][f"f{k}"] for k in range(len(v["fields"]))]
                return f"{v['__struct__']}(" + ", ".join(_fuzz_rust_lit(fv, ft) for fv, ft in vals) + ")"
            return _rust_literal(v, t)

        # Build Rust oracle driver with catch_unwind + JSON output
        driver_lines = [
            "#![allow(dead_code, arithmetic_overflow, unused_mut)]",
            "use std::panic::{catch_unwind, AssertUnwindSafe};",
            src,
            "fn main() {",
        ]
        for i, row in enumerate(inputs):
            has_mut = any(mut_ref)
            if has_mut:
                decls = []
                call_args = []
                mut_fmts = []
                for pi, (v, t) in enumerate(zip(row, params)):
                    lit = _fuzz_rust_lit(v, t)
                    if pi < len(mut_ref) and mut_ref[pi]:
                        decls.append(f"let mut __a{pi}: {t} = {lit};")
                        call_args.append(f"&mut __a{pi}")
                        mut_fmts.append(_rust_emit_val_code(f"__a{pi}", t, schemas))
                    else:
                        decls.append(f"let __a{pi} = {lit};")
                        call_args.append(f"__a{pi}")
                if "." in fname:
                    _, mname = fname.split(".", 1)
                    call = f"__a0.{mname}({', '.join(call_args[1:])})"
                else:
                    call = f"{fname}({', '.join(call_args)})"
                ret_fmt = _rust_emit_val_code("__ret", res_ty, schemas)
                mut_join = f'vec![{", ".join(mut_fmts)}].join(",")'
                driver_lines.append(
                    f"    match catch_unwind(AssertUnwindSafe(|| {{ {' '.join(decls)} let __ret = {call}; format!(\"{{{{\\\"ret\\\":{{}},\\\"mut\\\":[{{}}]}}}}\", {ret_fmt}, {mut_join}) }})) {{"
                    f' Ok(__j) => println!("OK {i} {{}}", __j),'
                    f' Err(__e) => {{ let __s = __e.downcast_ref::<&str>().copied().or_else(|| __e.downcast_ref::<String>().map(|x| x.as_str())).unwrap_or("panic"); println!("PANIC {i} {{}}", __s); }}'
                    f" }}"
                )
            else:
                lits = [_fuzz_rust_lit(v, t) for v, t in zip(row, params)]
                if "." in fname:
                    _, mname = fname.split(".", 1)
                    call = f"({lits[0]}).{mname}({', '.join(lits[1:])})"
                else:
                    call = f"{fname}({', '.join(lits)})"
                ret_fmt = _rust_emit_val_code("__ret", res_ty, schemas)
                driver_lines.append(
                    f"    match catch_unwind(AssertUnwindSafe(|| {{ let __ret = {call}; {ret_fmt} }})) {{"
                    f' Ok(__j) => println!("OK {i} {{}}", __j),'
                    f' Err(__e) => {{ let __s = __e.downcast_ref::<&str>().copied().or_else(|| __e.downcast_ref::<String>().map(|x| x.as_str())).unwrap_or("panic"); println!("PANIC {i} {{}}", __s); }}'
                    f" }}"
                )
        driver_lines.append("}")
        drv = work / "drv.rs"
        drv.write_text("\n".join(driver_lines) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{work.resolve()}:/work", "-w", "/work",
                DEFAULT_SANDBOX_IMAGE, "sh", "-c",
                "rustc --edition 2021 -C overflow-checks=yes drv.rs -o bin && ./bin",
            ],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            return {"seed": seed, "family": family, "status": "blocked_compile", "reason": (proc.stderr or proc.stdout)[-400:]}

        rust_outcomes: list[tuple[str, Any]] = []
        for ln in proc.stdout.splitlines():
            if ln.startswith("OK "):
                _, _, rest = ln.partition(" ")
                _, _, val_s = rest.partition(" ")
                try:
                    rust_outcomes.append(("OK", json.loads(val_s.strip())))
                except Exception as exc:
                    return {"seed": seed, "family": family, "status": "blocked_compile", "reason": f"json parse {val_s!r}: {exc}"}
            elif ln.startswith("PANIC "):
                _, _, rest = ln.partition(" ")
                _, _, msg_s = rest.partition(" ")
                rust_outcomes.append(("PANIC", _classify_rust_panic(msg_s)))
        if len(rust_outcomes) != len(inputs):
            return {"seed": seed, "family": family, "status": "blocked_compile", "reason": f"outcome count {len(rust_outcomes)} != {len(inputs)}"}

        # Build Blood test package
        bpkg = work / "bpkg"
        mkdir(bpkg)
        atomic(bpkg / "package.blood", b'Package {\n    name: "fuzz"\n    version: "0.1.0"\n}\n')
        tblocks = []
        counter = [0]
        moved_params = entry.get("moved_params")
        for i, (row, (kind, payload)) in enumerate(zip(inputs, rust_outcomes)):
            bargs_lits = [_blood_literal(v, t) for v, t in zip(row, params)]
            lines = []
            if any(mut_ref):
                arg_vars = []
                for pi, alit in enumerate(bargs_lits):
                    counter[0] += 1
                    av = f"_a{counter[0]}"
                    arg_vars.append(av)
                    lines.append(f"    let {av} = {alit}")
                call_args = [
                    (f"mut {av}" if pi < len(mut_ref) and mut_ref[pi] else (f"move {av}" if moved_params and pi < len(moved_params) and moved_params[pi] else av))
                    for pi, av in enumerate(arg_vars)
                ]
                if "." in entry["symbol"]:
                    _, meth = entry["symbol"].split(".", 1)
                    bcall = f"{arg_vars[0]}.{meth}({', '.join(call_args[1:])})"
                else:
                    bcall = f"{entry['symbol']}({', '.join(call_args)})"
                if kind == "OK":
                    lines.extend("    " + s for s in _blood_assert_eq_val(bcall, payload["ret"], res_ty, schemas, counter))
                    mi = 0
                    for pi, mval in enumerate(mut_ref):
                        if mval:
                            lines.extend("    " + s for s in _blood_assert_eq_val(arg_vars[pi], payload["mut"][mi], params[pi], schemas, counter))
                            mi += 1
                else:
                    lines.append(f"    let _r = {bcall}")
            else:
                if "." in entry["symbol"]:
                    _, meth = entry["symbol"].split(".", 1)
                    bcall = f"{bargs_lits[0]}.{meth}({', '.join(bargs_lits[1:])})"
                else:
                    bcall = f"{entry['symbol']}({', '.join(bargs_lits)})"
                if kind == "OK":
                    lines.extend("    " + s for s in _blood_assert_eq_val(bcall, payload, res_ty, schemas, counter))
                else:
                    lines.append(f"    let _r = {bcall}")
            tblocks.append(f'test "c{i}" {{\n' + "\n".join(lines) + "\n}")

        (bpkg / "fuzz.blood").write_text(low["blood_code"] + "\n\n" + "\n\n".join(tblocks) + "\n", encoding="utf-8")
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
            return {
                "seed": seed, "family": family, "status": "mismatch",
                "mismatches": [{
                    "seed": seed, "family": family, "kind": "blood_compile_error",
                    "src": src, "diag": bout[-500:],
                }],
            }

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

        mismatches = []
        passed_values = 0
        passed_traps = 0
        for i, (row, (kind, payload)) in enumerate(zip(inputs, rust_outcomes)):
            bfail = failed_map.get(i)
            if kind == "OK":
                if bfail is None:
                    passed_values += 1
                else:
                    mismatches.append({
                        "seed": seed, "family": family, "case": i,
                        "kind": "value_or_unexpected_trap",
                        "rust": (kind, payload), "blood_fail": bfail,
                        "args": row, "src": src,
                    })
            else:
                if bfail is None:
                    mismatches.append({
                        "seed": seed, "family": family, "case": i,
                        "kind": "missed_trap",
                        "rust_panic": payload, "blood": "returned normally!",
                        "args": row, "src": src,
                    })
                else:
                    btrap = _classify_blood_trap(bfail)
                    if btrap == payload or (payload == "panic_other" and btrap != "non_trap_fail"):
                        passed_traps += 1
                    else:
                        mismatches.append({
                            "seed": seed, "family": family, "case": i,
                            "kind": "trap_kind_mismatch",
                            "rust_panic": payload, "blood_trap": btrap,
                            "blood_fail": bfail, "args": row, "src": src,
                        })
        return {
            "seed": seed, "family": family, "status": "ok" if not mismatches else "mismatch",
            "passed_values": passed_values, "passed_traps": passed_traps, "mismatches": mismatches,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=110)
    parser.add_argument("--seed-start", type=int, default=3000)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "reports" / "stage1_fuzz_report.json")
    args = parser.parse_args()

    seeds = [args.seed_start + i for i in range(args.count)]
    specs = [(s, _gen_program(s)) for s in seeds]
    print(f"Running extended differential fuzz on {len(specs)} programs (11 families, seeds {seeds[0]}..{seeds[-1]}, jobs={args.jobs})...", flush=True)

    by_family: dict[str, dict[str, int]] = {}
    mismatches: list[dict[str, Any]] = []
    blocked_reasons: list[dict[str, Any]] = []
    passed_values = 0
    passed_traps = 0
    blocked_lowering = 0
    blocked_compile = 0

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for idx, r in enumerate(pool.map(_run_one_program, specs), 1):
            fam = r["family"]
            st = by_family.setdefault(fam, {"programs": 0, "ok": 0, "blocked_low": 0, "blocked_cmp": 0, "values": 0, "traps": 0, "mismatches": 0})
            st["programs"] += 1
            if r["status"] == "blocked_lowering":
                blocked_lowering += 1
                st["blocked_low"] += 1
                if len(blocked_reasons) < 20:
                    blocked_reasons.append({"seed": r["seed"], "family": fam, "reason": r["reason"]})
            elif r["status"] == "blocked_compile":
                blocked_compile += 1
                st["blocked_cmp"] += 1
                if len(blocked_reasons) < 20:
                    blocked_reasons.append({"seed": r["seed"], "family": fam, "reason": r["reason"]})
            else:
                pv = r.get("passed_values", 0)
                pt = r.get("passed_traps", 0)
                passed_values += pv
                passed_traps += pt
                st["values"] += pv
                st["traps"] += pt
                mms = r.get("mismatches", [])
                if mms:
                    st["mismatches"] += len(mms)
                    mismatches.extend(mms)
                else:
                    st["ok"] += 1
            if idx % 20 == 0 or idx == len(specs):
                print(f"  [{idx}/{len(specs)}] values={passed_values} traps={passed_traps} blocked_low={blocked_lowering} blocked_cmp={blocked_compile} mismatches={len(mismatches)}", flush=True)

    res = {
        "total_programs": len(specs),
        "seeds": [seeds[0], seeds[-1]],
        "blocked_lowering": blocked_lowering,
        "blocked_compile": blocked_compile,
        "passed_values": passed_values,
        "passed_traps": passed_traps,
        "mismatch_count": len(mismatches),
        "by_family": by_family,
        "blocked_samples": blocked_reasons,
        "mismatches": mismatches,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(
        f"FUZZ SUMMARY: programs={res['total_programs']} "
        f"blocked_low={blocked_lowering} blocked_cmp={blocked_compile} "
        f"passed_values={passed_values} passed_traps={passed_traps} "
        f"mismatches={len(mismatches)}",
        flush=True,
    )
    for fam, st in sorted(by_family.items()):
        print(f"  {fam:15s}: ok={st['ok']}/{st['programs']} vals={st['values']} traps={st['traps']} blk={st['blocked_low']}+{st['blocked_cmp']} mm={st['mismatches']}", flush=True)
    for mm in mismatches[:10]:
        print(f"  MISMATCH seed={mm['seed']} ({mm['family']}) kind={mm['kind']}: {mm.get('rust') or mm.get('rust_panic')} vs {mm.get('blood') or mm.get('blood_fail') or mm.get('diag','')[:120]}", flush=True)
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
