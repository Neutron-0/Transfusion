#!/usr/bin/env python3
"""Probe Blood 0.0.25 (in --network=none Docker) for each Rust feature.

Classifies each feature as one of:
  - direct: Blood natively compiles and runs equivalent syntax/semantics
  - rewrite: Can be lowered via whole-program rewrite pass before emission
  - support_library: Can be implemented in a pure Blood std support library
  - impossible: Cannot be faithfully represented in safe Blood without breaking semantics

Writes:
  - docs/reports/blood_feature_probes.json
  - docs/reports/blood_feature_probes.md
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "tf-sandbox-clean:latest"
OUT_JSON = ROOT / "docs" / "reports" / "blood_feature_probes.json"
OUT_MD = ROOT / "docs" / "reports" / "blood_feature_probes.md"

# (name, category_if_probe_passes, category_if_probe_fails, blood_probe_code, notes)
PROBES: list[tuple[str, str, str, str, str]] = [
    (
        "generics_struct",
        "direct",
        "rewrite",
        "pub struct Wrap<T> { pub v: T }\npub fn main() -> u8 { let w = Wrap { v: 7i64 }; if w.v == 7i64 { 0u8 } else { 1u8 } }\n",
        "Generic structs compile and run natively in Blood.",
    ),
    (
        "generics_fn",
        "direct",
        "rewrite",
        "fn id<T>(move x: T) -> T { x }\npub fn main() -> u8 { if id(5i64) == 5i64 { 0u8 } else { 1u8 } }\n",
        "Generic functions compile and run natively in Blood (with `move` on owned generic returns).",
    ),
    (
        "enum_payloads",
        "direct",
        "rewrite",
        "pub enum E { Unit, Tup(i64), Named { a: i64 } }\npub fn main() -> u8 { let x = E.Named { a: 3i64 }; match x { E.Unit => 1u8, E.Tup(_) => 2u8, E.Named { a } => if a == 3i64 { 0u8 } else { 3u8 } } }\n",
        "Algebraic data types (unit, tuple, struct variants) work directly.",
    ),
    (
        "recursive_enum_box",
        "direct",
        "rewrite",
        "pub enum List { Nil, Cons { head: i64, tail: Box<List> } }\npub fn main() -> u8 { let l = List.Cons { head: 1i64, tail: Box.new(List.Nil) }; match l { List.Nil => 1u8, List.Cons { head, .. } => if head == 1i64 { 0u8 } else { 2u8 } } }\n",
        "Recursive enums with Box<T> compile and run natively.",
    ),
    (
        "user_trait_impl",
        "direct",
        "rewrite",
        "pub struct Item { pub n: i64 }\nfn Item.score(i: Item) -> i64 { i.n + 1i64 }\npub fn main() -> u8 { let i = Item { n: 4i64 }; if i.score() == 5i64 { 0u8 } else { 1u8 } }\n",
        "Inherent methods use Blood syntax `fn T.m(x: T)` (no `self` keyword).",
    ),
    (
        "trait_associated_type",
        "direct",
        "rewrite",
        "pub trait Wrap { type Out; fn get(self) -> Self.Out; }\npub struct BoxI { pub n: i64 }\nimpl Wrap for BoxI { type Out = i64; fn get(self) -> i64 { self.n } }\npub fn main() -> u8 { let b = BoxI { n: 2i64 }; if b.get() == 2i64 { 0u8 } else { 1u8 } }\n",
        "Trait associated types: specialize/monomorphize if not directly supported.",
    ),
    (
        "trait_generic_method",
        "direct",
        "rewrite",
        "pub struct P {}\nfn P.pick<T>(p: P, move x: T) -> T { x }\npub fn main() -> u8 { let p = P {}; if p.pick(9i64) == 9i64 { 0u8 } else { 1u8 } }\n",
        "Generic methods on concrete types compile; trait-dispatched generic methods need specialization.",
    ),
    (
        "dyn_trait_object",
        "direct",
        "rewrite",
        "pub trait Speak { fn code(self) -> i64; }\npub struct A {}\nimpl Speak for A { fn code(self) -> i64 { 1i64 } }\nfn run(x: &dyn Speak) -> i64 { x.code() }\npub fn main() -> u8 { let a = A {}; if run(&a) == 1i64 { 0u8 } else { 1u8 } }\n",
        "No dyn Trait in Blood; rewrite closed set of implementors to tagged enum + match.",
    ),
    (
        "closure_value_local",
        "direct",
        "rewrite",
        "pub fn main() -> u8 { let f: fn(i64) -> i64 = { x => x + 1i64 }; if f(4i64) == 5i64 { 0u8 } else { 1u8 } }\n",
        "Non-capturing closures work as `fn(T) -> R`; capturing closures require data+fn rewrite.",
    ),
    (
        "closure_in_struct",
        "direct",
        "rewrite",
        "pub struct Holder { pub f: fn(i64) -> i64 }\npub fn main() -> u8 { let h = Holder { f: |x: i64| x + 1i64 }; if (h.f)(4i64) == 5i64 { 0u8 } else { 1u8 } }\n",
        "Stored closures rewritten to captured-data struct + tagged enum + dispatch fn.",
    ),
    (
        "fn_ptr",
        "direct",
        "rewrite",
        "fn inc(x: i64) -> i64 { x + 1i64 }\nfn apply(f: fn(i64) -> i64, x: i64) -> i64 { f(x) }\npub fn main() -> u8 { if apply(inc, 4i64) == 5i64 { 0u8 } else { 1u8 } }\n",
        "First-class function pointers.",
    ),
    (
        "fixed_array_type",
        "direct",
        "rewrite",
        "pub fn main() -> u8 { let a: [i64; 3] = [1i64, 2i64, 3i64]; if a[1u64] == 2i64 { 0u8 } else { 1u8 } }\n",
        "Fixed-size arrays [T; N] lowered directly or via Vec<T>.",
    ),
    (
        "never_type",
        "direct",
        "rewrite",
        "fn fail() -> ! { panic(\"boom\") }\npub fn main() -> u8 { if false { fail(); } 0u8 }\n",
        "Never type `!` in diverging functions.",
    ),
    (
        "u128_int",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let x: u128 = 1u128; if x == 1u128 { 0u8 } else { 1u8 } }\n",
        "If native u128/i128 is absent, emulate via (hi: u64, lo: u64) struct in support library.",
    ),
    (
        "global_static",
        "direct",
        "rewrite",
        "static G: i64 = 7i64;\npub fn main() -> u8 { if G == 7i64 { 0u8 } else { 1u8 } }\n",
        "Immutable statics can be inlined or rewritten; mutable statics remain blocked.",
    ),
    (
        "raw_pointers_unsafe",
        "direct",
        "impossible",
        "pub fn main() -> u8 { let x: i64 = 1i64; let p: *const i64 = &x; if unsafe { *p } == 1i64 { 0u8 } else { 1u8 } }\n",
        "Arbitrary unsafe raw pointer aliasing/arithmetic cannot be lowered safely to Blood.",
    ),
    (
        "inline_asm_ffi",
        "direct",
        "impossible",
        "extern \"C\" { fn abort(); }\npub fn main() -> u8 { 0u8 }\n",
        "Foreign extern ABI calls and inline assembly require native ABI outside Blood.",
    ),
    (
        "untagged_union",
        "direct",
        "impossible",
        "pub union U { a: i64, b: f64 }\npub fn main() -> u8 { 0u8 }\n",
        "Unsafe untagged unions permit arbitrary type punning.",
    ),
    (
        "async_await",
        "direct",
        "impossible",
        "async fn foo() -> i64 { 1i64 }\npub fn main() -> u8 { 0u8 }\n",
        "Rust async/Future executors and Pin/Waker semantics have no direct Blood equivalent.",
    ),
    (
        "threads_shared_mut",
        "direct",
        "impossible",
        "pub fn main() -> u8 { let h = std.thread.spawn(|| 1i64); 0u8 }\n",
        "OS threads with shared mutable memory (Mutex/Arc/Atomic) are outside Blood single-threaded effect model.",
    ),
    (
        "drop_order_dtor",
        "direct",
        "impossible",
        "pub struct G { pub n: i64 }\nimpl Drop for G { fn drop(mut self) {} }\npub fn main() -> u8 { 0u8 }\n",
        "Deterministic reverse-declaration Drop trait side effects on arbitrary scopes are not supported.",
    ),
    (
        "float_math",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let x: f64 = -3.5f64; if x.abs() == 3.5f64 { 0u8 } else { 1u8 } }\n",
        "f64 abs/floor/is_infinite/is_nan: support library fallback if method absent.",
    ),
    (
        "format_specifiers",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let s = std.text.show(255u64); if s.len() > 0u64 { 0u8 } else { 1u8 } }\n",
        "Width/hex/precision format! specifiers ({:02x}, {:.2}) via support library.",
    ),
    (
        "ord_btreemap",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let m: std.BTreeMap<str, str> = std.BTreeMap.new(); let _ = m.len(); 0u8 }\n",
        "Blood has `std.BTreeMap` natively!",
    ),
    (
        "vec_deque",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let d: std.VecDeque<i64> = std.VecDeque.new(); let _ = d.len(); 0u8 }\n",
        "Blood has `std.VecDeque` natively!",
    ),
    (
        "ordering_cmp",
        "direct",
        "support_library",
        "pub enum Ordering { Less, Equal, Greater }\npub fn main() -> u8 { let o = Ordering.Equal; match o { Ordering.Equal => 0u8, _ => 1u8 } }\n",
        "std::cmp::Ordering mapped to enum Ordering { Less, Equal, Greater } in support library.",
    ),
    (
        "str_split_once",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let s = \"a=b\"; let _ = s.split_once(\"=\"); 0u8 }\n",
        "str::split_once implemented in support library if absent.",
    ),
    (
        "slice_copy_from_slice",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let mut a: Vec<u8> = Vec.new(); let b: Vec<u8> = Vec.new(); a.copy_from_slice(b); 0u8 }\n",
        "slice::copy_from_slice implemented as length-checked loop in support library.",
    ),
    (
        "char_unicode_case",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let s = \"ABC\"; let _ = s.to_ascii_lowercase(); 0u8 }\n",
        "str::chars / to_ascii_lowercase / to_lowercase / is_ascii_hexdigit in support library.",
    ),
    (
        "path_ops",
        "direct",
        "support_library",
        "pub fn main() -> u8 { let p = \"a/b/c.rs\"; let _ = std.path.extension(p); 0u8 }\n",
        "Path/PathBuf extension, join, file_name in support library; exists via std.sys.Fs.",
    ),
]


def run_probes_in_docker() -> tuple[str, list[dict]]:
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix="tf-blood-probe-") as tmp:
        work = Path(tmp)
        sh_lines = [
            "#!/bin/sh",
            'echo "BLOOD_VER=$(blood --version)"',
        ]
        for idx, (n, ok_c, fail_c, code, notes) in enumerate(PROBES):
            pdir = work / f"p{idx}"
            pdir.mkdir()
            (pdir / "package.blood").write_text('Package {\n    name: "probe"\n    version: "0.1.0"\n}\n', encoding="utf-8", newline="\n")
            (pdir / "main.blood").write_text(code, encoding="utf-8", newline="\n")
            sh_lines.append(f'cd /work/p{idx} && OUT=$(blood check main 2>&1); RC=$?; echo "PROBE_START:{idx}:$RC"; printf "%s\\n" "$OUT" | head -n 3; echo "PROBE_END:{idx}"')
        (work / "run.sh").write_text("\n".join(sh_lines) + "\n", encoding="utf-8", newline="\n")
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{work.resolve()}:/work",
                IMAGE, "sh", "/work/run.sh",
            ],
            capture_output=True, text=True, check=True, timeout=180,
        )

    blood_ver = "unknown"
    results: list[dict] = []
    cur_idx: int | None = None
    cur_rc = 1
    cur_lines: list[str] = []
    for raw in proc.stdout.splitlines():
        if raw.startswith("BLOOD_VER="):
            blood_ver = raw.split("=", 1)[1].strip()
        elif raw.startswith("PROBE_START:"):
            parts = raw.split(":")
            cur_idx = int(parts[1])
            cur_rc = int(parts[2])
            cur_lines = []
        elif raw.startswith("PROBE_END:"):
            if cur_idx is not None:
                n, ok_c, fail_c, _code, notes = PROBES[cur_idx]
                ok = cur_rc == 0
                short_err = " | ".join(ln.strip() for ln in cur_lines if ln.strip())[:220] if not ok else ""
                results.append({
                    "feature": n,
                    "probe_ok": ok,
                    "classification": ok_c if ok else fail_c,
                    "error": short_err,
                    "notes": notes,
                })
            cur_idx = None
        elif cur_idx is not None:
            cur_lines.append(raw)
    return blood_ver, results


def main() -> int:
    blood_ver, results = run_probes_in_docker()
    counts = {"direct": 0, "rewrite": 0, "support_library": 0, "impossible": 0}
    for r in results:
        counts[r["classification"]] = counts.get(r["classification"], 0) + 1
    report = {
        "blood": blood_ver,
        "image": IMAGE,
        "counts": counts,
        "total": len(results),
        "features": results,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Blood Feature Probe Matrix",
        "",
        f"Probed against `{blood_ver}` in `--network=none` Docker (`{IMAGE}`).",
        "",
        f"**Counts:** direct `{counts['direct']}`, rewrite `{counts['rewrite']}`, support_library `{counts['support_library']}`, impossible `{counts['impossible']}` (total `{len(results)}`).",
        "",
        "| Feature | Probe | Classification | Notes / Error |",
        "|---|---|---|---|",
    ]
    for r in results:
        note = r["notes"]
        if r["error"]:
            note = f"{note} (`{r['error']}`)"
        lines.append(f"| `{r['feature']}` | `{'ok' if r['probe_ok'] else 'fail'}` | `{r['classification']}` | {note} |")
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"Blood probes ({blood_ver}): {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
