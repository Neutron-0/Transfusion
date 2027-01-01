"""Step 1 GATE test: unified monomorphization pass + Blood 0.0.25 parity vs real std.

Tests:
  1. Split (char delimiter) vs std::str::Split
  2. Chars + Peekable vs std::str::Chars + std::iter::Peekable
  3. slice Iter vs std::slice::Iter
  4. map + filter + find with capturing closures vs real std iterator chain
  5. slice IterMut (Option<&mut T> return) — honestly blocked by Blood 0.0.25
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.monomorphize import monomorphize_hir


def _has_docker_sandbox() -> bool:
    try:
        r = subprocess.run(
            ["docker", "image", "inspect", "tf-sandbox-clean:latest"],
            capture_output=True, timeout=15,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _run_in_docker(files: dict[str, str], cmd: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="tf-mono-gate-") as tmp:
        work = Path(tmp)
        for rel, content in files.items():
            p = work / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8", newline="\n")
        return subprocess.run(
            ["docker", "run", "--rm", "--network=none", "-v", f"{work.resolve()}:/work", "-w", "/work",
             "tf-sandbox-clean:latest", "sh", "-c", cmd],
            capture_output=True, text=True, timeout=120,
        )


def _sample_generic_hir() -> dict:
    return {
        "crate": "mono_gate",
        "structs": [
            {
                "name": "MySplit",
                "type_params": [],
                "fields": [
                    {"name": "rest", "ty": "str"},
                    {"name": "sep", "ty": "u8"},
                    {"name": "done", "ty": "bool"},
                ],
                "blocked_reason": None,
            },
            {
                "name": "MyChars",
                "type_params": [],
                "fields": [
                    {"name": "s", "ty": "str"},
                    {"name": "pos", "ty": "u64"},
                ],
                "blocked_reason": None,
            },
            {
                "name": "MyPeekable",
                "type_params": [{"name": "I", "bounds": ["MyIter"]}],
                "fields": [
                    {"name": "iter", "ty": "I"},
                    {"name": "has_peek", "ty": "bool"},
                    {"name": "peeked", "ty": "I::Item"},
                ],
                "blocked_reason": None,
            },
            {
                "name": "MySliceIter",
                "type_params": [{"name": "T", "bounds": []}],
                "fields": [
                    {"name": "slice", "ty": "Vec<T>"},
                    {"name": "pos", "ty": "u64"},
                ],
                "blocked_reason": None,
            },
            {
                "name": "MySliceIterMut",
                "type_params": [{"name": "T", "bounds": []}],
                "fields": [
                    {"name": "slice", "ty": "Vec<T>"},
                    {"name": "pos", "ty": "u64"},
                ],
                "blocked_reason": None,
            },
            {
                "name": "MyMap",
                "type_params": [{"name": "I", "bounds": ["MyIter"]}, {"name": "F", "bounds": []}],
                "fields": [
                    {"name": "iter", "ty": "I"},
                    {"name": "f", "ty": "F"},
                ],
                "blocked_reason": None,
            },
        ],
        "enums": [],
        "methods": [
            {
                "type": "MySplit",
                "self_ty": "MySplit",
                "name": "next",
                "trait": "MyIter",
                "assoc_types": {"Item": "str"},
                "type_params": [],
                "params": [{"name": "self", "ty": "&mut MySplit"}],
                "result": "Option<Self::Item>",
                "body": {"kind": "unit", "ty": "()"},
                "blocked_reason": None,
            },
            {
                "type": "MyChars",
                "self_ty": "MyChars",
                "name": "next",
                "trait": "MyIter",
                "assoc_types": {"Item": "u32"},
                "type_params": [],
                "params": [{"name": "self", "ty": "&mut MyChars"}],
                "result": "Option<Self::Item>",
                "body": {"kind": "unit", "ty": "()"},
                "blocked_reason": None,
            },
            {
                "type": "MyPeekable",
                "self_ty": "MyPeekable<I>",
                "name": "next",
                "trait": "MyIter",
                "assoc_types": {"Item": "I::Item"},
                "type_params": [{"name": "I", "bounds": ["MyIter"]}],
                "params": [{"name": "self", "ty": "&mut MyPeekable<I>"}],
                "result": "Option<I::Item>",
                "body": {"kind": "method_call", "method": "next", "recv": {"kind": "field", "base": {"kind": "local", "name": "self", "ty": "MyPeekable<I>"}, "field": "iter", "ty": "I"}, "args": [], "ty": "Option<I::Item>"},
                "blocked_reason": None,
            },
            {
                "type": "MySliceIter",
                "self_ty": "MySliceIter<T>",
                "name": "next",
                "trait": "MyIter",
                "assoc_types": {"Item": "T"},
                "type_params": [{"name": "T", "bounds": []}],
                "params": [{"name": "self", "ty": "&mut MySliceIter<T>"}],
                "result": "Option<T>",
                "body": {"kind": "unit", "ty": "()"},
                "blocked_reason": None,
            },
            {
                "type": "MySliceIterMut",
                "self_ty": "MySliceIterMut<T>",
                "name": "next",
                "trait": "MyIter",
                "assoc_types": {"Item": "&mut T"},
                "type_params": [{"name": "T", "bounds": []}],
                "params": [{"name": "self", "ty": "&mut MySliceIterMut<T>"}],
                "result": "Option<&mut T>",
                "body": {"kind": "unit", "ty": "()"},
                "blocked_reason": None,
            },
        ],
        "functions": [
            {
                "name": "gate_entry",
                "type_params": [],
                "params": [{"name": "factor", "ty": "i64"}],
                "result": "Option<i64>",
                "body": {
                    "kind": "block",
                    "stmts": [
                        {
                            "kind": "let",
                            "name": "pk",
                            "ty": "MyPeekable<MyChars>",
                            "init": {"kind": "struct_lit", "path": "MyPeekable<MyChars>", "ty": "MyPeekable<MyChars>", "fields": []},
                        },
                        {
                            "kind": "let",
                            "name": "c",
                            "ty": "Option<u32>",
                            "init": {"kind": "method_call", "method": "next", "recv": {"kind": "local", "name": "pk", "ty": "MyPeekable<MyChars>"}, "args": [], "ty": "Option<u32>"},
                        },
                        {
                            "kind": "let",
                            "name": "it",
                            "ty": "MySliceIter<i64>",
                            "init": {"kind": "struct_lit", "path": "MySliceIter<i64>", "ty": "MySliceIter<i64>", "fields": []},
                        },
                        {
                            "kind": "let",
                            "name": "x",
                            "ty": "Option<i64>",
                            "init": {"kind": "method_call", "method": "next", "recv": {"kind": "local", "name": "it", "ty": "MySliceIter<i64>"}, "args": [], "ty": "Option<i64>"},
                        },
                        {
                            "kind": "let",
                            "name": "itm",
                            "ty": "MySliceIterMut<i64>",
                            "init": {"kind": "struct_lit", "path": "MySliceIterMut<i64>", "ty": "MySliceIterMut<i64>", "fields": []},
                        },
                        {
                            "kind": "let",
                            "name": "xm",
                            "ty": "Option<&mut i64>",
                            "init": {"kind": "method_call", "method": "next", "recv": {"kind": "local", "name": "itm", "ty": "MySliceIterMut<i64>"}, "args": [], "ty": "Option<&mut i64>"},
                        },
                        {
                            "kind": "let",
                            "name": "f",
                            "ty": "fn(i64) -> i64",
                            "init": {
                                "kind": "closure",
                                "params": ["v"],
                                "param_tys": ["i64"],
                                "ret_ty": "i64",
                                "body": {
                                    "kind": "bin",
                                    "op": "*",
                                    "left": {"kind": "local", "name": "v", "ty": "i64"},
                                    "right": {"kind": "local", "name": "factor", "ty": "i64"},
                                    "ty": "i64",
                                },
                            },
                        },
                        {
                            "kind": "let",
                            "name": "y",
                            "ty": "i64",
                            "init": {"kind": "method_call", "method": "call", "recv": {"kind": "local", "name": "f", "ty": "_Closure_0"}, "args": [{"kind": "lit", "ty": "i64", "value": "3"}], "ty": "i64"},
                        },
                    ],
                    "tail": {"kind": "local", "name": "x", "ty": "Option<i64>"},
                },
                "blocked_reason": None,
            }
        ],
    }


class MonomorphGateTests(unittest.TestCase):
    def test_monomorphize_specializes_assoc_types_closures_and_reports_mut_ref_limit(self) -> None:
        res = monomorphize_hir(_sample_generic_hir())
        st_names = {s["name"] for s in res["structs"]}
        self.assertIn("MyPeekable__MyChars", st_names)
        self.assertIn("MySliceIter__i64", st_names)
        self.assertIn("_Closure_0", st_names)

        # Verify associated type `I::Item` resolved to `u32` on `MyPeekable__MyChars`.
        peek_st = next(s for s in res["structs"] if s["name"] == "MyPeekable__MyChars")
        peeked_field = next(f for f in peek_st["fields"] if f["name"] == "peeked")
        self.assertEqual(peeked_field["ty"], "u32")

        # Verify capturing closure struct captured `factor: i64`.
        clo_st = next(s for s in res["structs"] if s["name"] == "_Closure_0")
        self.assertEqual([(f["name"], f["ty"]) for f in clo_st["fields"]], [("factor", "i64")])

        # Verify `Option<&mut i64>` return is honestly reported as a Blood 0.0.25 limit.
        self.assertTrue(res["monomorph_errors"])
        self.assertEqual(res["monomorph_errors"][0]["kind"], "blood_limit_mut_ref_return")
        self.assertIn("MySliceIterMut__i64.next", res["monomorph_errors"][0]["item"])

    @unittest.skipUnless(_has_docker_sandbox(), "Docker sandbox unavailable")
    def test_blood_parity_vs_std_and_mut_ref_rejection(self) -> None:
        rust_oracle = r'''
fn main() {
    // 1. Split
    let parts: Vec<&str> = "a,b,,c".split(',').collect();
    assert_eq!(parts, vec!["a", "b", "", "c"]);
    // 2. Chars + Peekable (ASCII + 2-byte + 3-byte UTF-8)
    let mut pk = "é中a".chars().peekable();
    assert_eq!(pk.peek().copied(), Some('é'));
    assert_eq!(pk.next(), Some('é'));
    assert_eq!(pk.next(), Some('中'));
    assert_eq!(pk.next(), Some('a'));
    assert_eq!(pk.next(), None);
    // 3. slice Iter
    let xs = vec![1i64, 2, 3, 4, 5];
    let sum: i64 = xs.iter().copied().sum();
    assert_eq!(sum, 15);
    // 4. map + filter + find with capturing closures
    let factor = 3i64;
    let threshold = 6i64;
    let found = xs.iter().copied().map(|x| x * factor).filter(|y| *y > threshold).find(|z| *z % 2 == 0);
    assert_eq!(found, Some(12));
    println!("STD_OK");
}
'''
        blood_prog = r'''
// 1. Monomorphized Split (char delimiter)
struct MySplit { rest: str, sep: u8, done: bool }
fn MySplit.next(mut s: MySplit) -> Option<str> {
    if s.done {
        return .None;
    }
    let i: u64 = 0u64;
    let n = s.rest.len();
    while i < n {
        if s.rest.byte(i) == s.sep {
            let part = s.rest[0u64..i].clone();
            s.rest = s.rest[(i + 1u64)..n].clone();
            return .Some { value: part };
        }
        i = i + 1u64;
    }
    s.done = true;
    .Some { value: s.rest.clone() }
}

// 2. Monomorphized Chars + Peekable__Chars
struct MyChars { s: str, pos: u64 }
fn MyChars.next(mut c: MyChars) -> Option<u32> {
    let n = c.s.len();
    if c.pos >= n {
        return .None;
    }
    let b0 = c.s.byte(c.pos).to_u32();
    if b0 < 0x80u32 {
        c.pos = c.pos + 1u64;
        return .Some { value: b0 };
    }
    if b0 < 0xE0u32 {
        let b1 = c.s.byte(c.pos + 1u64).to_u32();
        c.pos = c.pos + 2u64;
        return .Some { value: ((b0 & 0x1Fu32) << 6) | (b1 & 0x3Fu32) };
    }
    if b0 < 0xF0u32 {
        let b1 = c.s.byte(c.pos + 1u64).to_u32();
        let b2 = c.s.byte(c.pos + 2u64).to_u32();
        c.pos = c.pos + 3u64;
        return .Some { value: ((b0 & 0x0Fu32) << 12) | ((b1 & 0x3Fu32) << 6) | (b2 & 0x3Fu32) };
    }
    let b1 = c.s.byte(c.pos + 1u64).to_u32();
    let b2 = c.s.byte(c.pos + 2u64).to_u32();
    let b3 = c.s.byte(c.pos + 3u64).to_u32();
    c.pos = c.pos + 4u64;
    .Some { value: ((b0 & 0x07u32) << 18) | ((b1 & 0x3Fu32) << 12) | ((b2 & 0x3Fu32) << 6) | (b3 & 0x3Fu32) }
}

struct MyPeekable__MyChars { iter: MyChars, has_peek: bool, peeked: u32 }
fn MyPeekable__MyChars.peek(mut p: MyPeekable__MyChars) -> Option<u32> {
    if !p.has_peek {
        match MyChars.next(mut p.iter) {
            .Some { value: v } => { p.peeked = v; p.has_peek = true; }
            .None => {}
        }
    }
    if p.has_peek { .Some { value: p.peeked } } else { .None }
}
fn MyPeekable__MyChars.next(mut p: MyPeekable__MyChars) -> Option<u32> {
    if p.has_peek {
        p.has_peek = false;
        .Some { value: p.peeked }
    } else {
        MyChars.next(mut p.iter)
    }
}

// 3. Monomorphized SliceIter__i64
struct MySliceIter__i64 { slice: Vec<i64>, pos: u64 }
fn MySliceIter__i64.next(mut it: MySliceIter__i64) -> Option<i64> {
    if it.pos >= it.slice.len() {
        .None
    } else {
        let v = it.slice[it.pos];
        it.pos = it.pos + 1u64;
        .Some { value: v }
    }
}

// 4. Defunctionalized capturing closures + Map + Filter + find
struct _Closure_0 { factor: i64 }
fn _Closure_0.call(env: _Closure_0, x: i64) -> i64 { x * env.factor }
struct _Closure_1 { threshold: i64 }
fn _Closure_1.call(env: _Closure_1, y: i64) -> bool { y > env.threshold }
struct _Closure_2 { _empty: u8 }
fn _Closure_2.call(env: _Closure_2, z: i64) -> bool { z % 2i64 == 0i64 }

struct MyMap__MySliceIter__i64___Closure_0 { iter: MySliceIter__i64, f: _Closure_0 }
fn MyMap__MySliceIter__i64___Closure_0.next(mut m: MyMap__MySliceIter__i64___Closure_0) -> Option<i64> {
    match MySliceIter__i64.next(mut m.iter) {
        .Some { value: x } => .Some { value: _Closure_0.call(m.f, x) },
        .None => .None,
    }
}

struct MyFilter__Map___Closure_1 { iter: MyMap__MySliceIter__i64___Closure_0, pred: _Closure_1 }
fn MyFilter__Map___Closure_1.next(mut fl: MyFilter__Map___Closure_1) -> Option<i64> {
    loop {
        match MyMap__MySliceIter__i64___Closure_0.next(mut fl.iter) {
            .Some { value: x } => {
                if _Closure_1.call(fl.pred, x) {
                    return .Some { value: x };
                }
            }
            .None => { return .None; }
        }
    }
}

fn my_find(mut iter: MyFilter__Map___Closure_1, pred: _Closure_2) -> Option<i64> {
    loop {
        match MyFilter__Map___Closure_1.next(mut iter) {
            .Some { value: x } => {
                if _Closure_2.call(pred, x) {
                    return .Some { value: x };
                }
            }
            .None => { return .None; }
        }
    }
}

fn main() -> u8 {
    // 1. Split "a,b,,c" by ','
    let sp = MySplit { rest: "a,b,,c", sep: 44u8, done: false };
    let parts: Vec<str> = Vec.new();
    loop {
        match MySplit.next(mut sp) {
            .Some { value: p } => { parts.push(p); }
            .None => { break; }
        }
    }
    if parts.len() != 4u64 { return 1u8; }
    if parts[0u64] != "a" || parts[1u64] != "b" || parts[2u64] != "" || parts[3u64] != "c" { return 2u8; }

    // 2. Chars + Peekable on "é中a"
    let pk = MyPeekable__MyChars { iter: MyChars { s: "é中a", pos: 0u64 }, has_peek: false, peeked: 0u32 };
    let p0 = match MyPeekable__MyChars.peek(mut pk) { .Some { value: v } => v, .None => 0u32 };
    let c0 = match MyPeekable__MyChars.next(mut pk) { .Some { value: v } => v, .None => 0u32 };
    let c1 = match MyPeekable__MyChars.next(mut pk) { .Some { value: v } => v, .None => 0u32 };
    let c2 = match MyPeekable__MyChars.next(mut pk) { .Some { value: v } => v, .None => 0u32 };
    let c3 = match MyPeekable__MyChars.next(mut pk) { .Some { value: v } => v, .None => 0u32 };
    if p0 != 0xE9u32 || c0 != 0xE9u32 || c1 != 0x4E2Du32 || c2 != 0x61u32 || c3 != 0u32 { return 3u8; }

    // 3. SliceIter sum
    let xs: Vec<i64> = Vec.new();
    xs.push(1i64); xs.push(2i64); xs.push(3i64); xs.push(4i64); xs.push(5i64);
    let it = MySliceIter__i64 { slice: xs.clone(), pos: 0u64 };
    let sum: i64 = 0i64;
    loop {
        match MySliceIter__i64.next(mut it) {
            .Some { value: v } => { sum = sum + v; }
            .None => { break; }
        }
    }
    if sum != 15i64 { return 4u8; }

    // 4. Map + Filter + Find
    let mapped = MyMap__MySliceIter__i64___Closure_0 {
        iter: MySliceIter__i64 { slice: xs, pos: 0u64 },
        f: _Closure_0 { factor: 3i64 },
    };
    let filtered = MyFilter__Map___Closure_1 {
        iter: mapped,
        pred: _Closure_1 { threshold: 6i64 },
    };
    let found = my_find(mut filtered, _Closure_2 { _empty: 0u8 });
    match found {
        .Some { value: v } => if v == 12i64 { 0u8 } else { 5u8 },
        .None => 6u8,
    }
}
'''
        blood_mut_ref = r'''
struct SliceMut { buf: Vec<i64>, pos: u64 }
fn SliceMut.next(mut s: SliceMut) -> Option<&mut i64> { .None }
fn main() -> u8 { 0u8 }
'''
        res = _run_in_docker(
            {
                "oracle.rs": rust_oracle,
                "pkg/package.blood": 'name = "gate"\n',
                "pkg/main.blood": blood_prog,
                "mut_ref.blood": blood_mut_ref,
            },
            "rustc oracle.rs -o /tmp/oracle && /tmp/oracle && "
            "blood run pkg/main.blood && echo BLOOD_PARITY_OK && "
            "if blood run mut_ref.blood >/tmp/mr.err 2>&1; then exit 99; fi && "
            "grep -q 'no `&mut`' /tmp/mr.err && echo MUT_REF_REJECTED_OK",
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("STD_OK", res.stdout)
        self.assertIn("BLOOD_PARITY_OK", res.stdout)
        self.assertIn("MUT_REF_REJECTED_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
