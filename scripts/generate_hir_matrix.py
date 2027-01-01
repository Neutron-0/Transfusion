#!/usr/bin/env python3
"""Generate the authoritative HIR coverage matrix from the pinned rustc in Docker.

Extracts all variants of `hir::{ItemKind, ExprKind, PatKind, StmtKind, TyKind}`
directly from `rustc-src/rust/compiler/rustc_hir/src/hir.rs` inside the pinned
Docker sandbox image, records whether each variant is `handled` (with handler
location) or `blocked` (with explicit blocker reason), and writes:
  - docs/reports/hir_coverage_matrix.json
  - docs/reports/hir_coverage_matrix.md
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "tf-sandbox-clean:latest"
TOOLCHAIN = "nightly-2026-12-20"
OUT_JSON = ROOT / "docs" / "reports" / "hir_coverage_matrix.json"
OUT_MD = ROOT / "docs" / "reports" / "hir_coverage_matrix.md"

# Every variant must have status in {"handled", "blocked"} plus a non-empty
# `handler` (for handled) or `blocker` (for blocked) and `notes`.
MATRIX_SPEC: dict[str, dict[str, dict[str, str]]] = {
    "ItemKind": {
        "ExternCrate": {"status": "blocked", "blocker": "external crate linkage not lowered directly; std-only crates resolved by rustc"},
        "Use": {"status": "handled", "handler": "rustc_ir.rs:StmtKind::Item (resolved in HIR; skipped at runtime)"},
        "Static": {"status": "blocked", "blocker": "static items (global mutable/const storage) unsupported"},
        "Const": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Path (const_ref inline lowering)"},
        "Fn": {"status": "handled", "handler": "rustc_ir.rs:Extract::after_analysis ItemKind::Fn"},
        "Macro": {"status": "handled", "handler": "rustc_ir.rs:already expanded before HIR after_analysis"},
        "Mod": {"status": "handled", "handler": "rustc_ir.rs:tcx.hir_free_items flattens modules; rust_cli_convert.py mangles paths"},
        "ForeignMod": {"status": "blocked", "blocker": "extern FFI blocks unsupported (unsafe/ABI boundary)"},
        "GlobalAsm": {"status": "blocked", "blocker": "global_asm! unsupported (unsafe target-specific assembly)"},
        "TyAlias": {"status": "handled", "handler": "rustc_ir.rs:tcx typeck resolves aliases transparently in ty_str"},
        "Enum": {"status": "handled", "handler": "rustc_ir.rs:Extract::after_analysis ItemKind::Enum"},
        "Struct": {"status": "handled", "handler": "rustc_ir.rs:Extract::after_analysis ItemKind::Struct"},
        "Union": {"status": "blocked", "blocker": "unsafe untagged unions unsupported"},
        "Trait": {"status": "blocked", "blocker": "arbitrary user trait definitions not yet lowered (only Default/Hasher impls)"},
        "TraitAlias": {"status": "blocked", "blocker": "unstable trait_alias feature unsupported"},
        "Impl": {"status": "handled", "handler": "rustc_ir.rs:Extract::after_analysis ItemKind::Impl (inherent + Default/Hasher + local trait impls w/ assoc_types)"},
        "TestBinderConstraints": {"status": "blocked", "blocker": "rustc internal binder constraint item unsupported"},
    },
    "ExprKind": {
        "ConstBlock": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::ConstBlock (inline const body lowering)"},
        "Array": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Array"},
        "Call": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Call"},
        "MethodCall": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::MethodCall"},
        "Use": {"status": "blocked", "blocker": "ergonomic_clones .use expression unsupported"},
        "Tup": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Tup"},
        "Binary": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Binary"},
        "Unary": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Unary"},
        "Lit": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Lit"},
        "Cast": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Cast"},
        "Type": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Type (unwrap type ascription)"},
        "DropTemps": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::DropTemps"},
        "Let": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::If (if_let desugar)"},
        "If": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::If"},
        "Loop": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Loop"},
        "Match": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Match (incl. TryDesugar & ForLoopDesugar)"},
        "Closure": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Closure (iterator callbacks; stored closures blocked)"},
        "Block": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Block"},
        "Assign": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Assign"},
        "AssignOp": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::AssignOp"},
        "Field": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Field"},
        "Index": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Index"},
        "Path": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Path"},
        "AddrOf": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::AddrOf"},
        "Break": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Break (labeled breaks blocked in rust_ir.py)"},
        "Continue": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Continue (labeled continues blocked in rust_ir.py)"},
        "Ret": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Ret"},
        "Become": {"status": "blocked", "blocker": "unstable explicit tail-call become expression unsupported"},
        "InlineAsm": {"status": "blocked", "blocker": "inline asm! unsupported (unsafe target-specific assembly)"},
        "OffsetOf": {"status": "blocked", "blocker": "offset_of! layout expression unsupported"},
        "RawHandle": {"status": "blocked", "blocker": "rustc internal raw handle expression unsupported"},
        "Struct": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Struct (struct update ..base blocked)"},
        "Repeat": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Repeat"},
        "Yield": {"status": "blocked", "blocker": "coroutines/generators (yield) unsupported"},
        "UnsafeBinderCast": {"status": "blocked", "blocker": "unstable unsafe binder cast unsupported"},
        "ViewProjection": {"status": "blocked", "blocker": "rustc internal view projection expression unsupported"},
        "Err": {"status": "blocked", "blocker": "compile-error recovery node unsupported"},
    },
    "PatKind": {
        "Missing": {"status": "blocked", "blocker": "missing parameter pattern recovery node unsupported"},
        "Wild": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Wild"},
        "Binding": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Binding"},
        "Struct": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Struct (.. rest blocked)"},
        "TupleStruct": {"status": "handled", "handler": "rustc_ir.rs:PatKind::TupleStruct (.. rest blocked)"},
        "Or": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Or"},
        "Never": {"status": "blocked", "blocker": "never pattern (!) unsupported"},
        "Tuple": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Tuple (.. rest blocked)"},
        "Deref": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Deref (unwrap deref pattern)"},
        "Ref": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Ref"},
        "Expr": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Expr (lit + path)"},
        "Guard": {"status": "handled", "handler": "rustc_ir.rs:ExprKind::Match arm.guard (inline PatKind::Guard blocked)"},
        "Range": {"status": "handled", "handler": "rustc_ir.rs:PatKind::Range"},
        "Slice": {"status": "blocked", "blocker": "slice destructuring pattern [a, .., b] unsupported"},
        "Err": {"status": "blocked", "blocker": "compile-error recovery pattern unsupported"},
    },
    "StmtKind": {
        "Let": {"status": "handled", "handler": "rustc_ir.rs:StmtKind::Let (incl. let_else & let_pat)"},
        "Item": {"status": "handled", "handler": "rustc_ir.rs:StmtKind::Item (Const/Use allowed; others blocked)"},
        "Expr": {"status": "handled", "handler": "rustc_ir.rs:StmtKind::Expr"},
        "Semi": {"status": "handled", "handler": "rustc_ir.rs:StmtKind::Semi"},
    },
    "TyKind": {
        "InferDelegation": {"status": "blocked", "blocker": "unstable fn delegation inferred type unsupported"},
        "Slice": {"status": "handled", "handler": "rustc_ir.rs:ty_str ty::Slice (&[u8] / Vec<T>)"},
        "Array": {"status": "blocked", "blocker": "fixed-size array type [T; N] not yet lowered generally"},
        "Ptr": {"status": "blocked", "blocker": "raw pointer types (*const T / *mut T) unsupported (unsafe)"},
        "Ref": {"status": "handled", "handler": "rustc_ir.rs:ty_str ty::Ref (&str, &[u8], &T, &mut T)"},
        "FnPtr": {"status": "blocked", "blocker": "function pointer types fn(...) -> ... unsupported"},
        "UnsafeBinder": {"status": "blocked", "blocker": "unstable unsafe<'a> binder type unsupported"},
        "Never": {"status": "handled", "handler": "hir_rewrites.py:rewrite_never_and_const_statics (! -> () diverging)"},
        "Tup": {"status": "handled", "handler": "rustc_ir.rs:ty_str ty::Tuple"},
        "Path": {"status": "handled", "handler": "rustc_ir.rs:ty_str ty::Adt / ty::Param / primitives"},
        "OpaqueDef": {"status": "handled", "handler": "rustc_ir.rs:classify_generics (impl Into<String> / impl AsRef<[u8]> params; returns blocked)"},
        "TraitAscription": {"status": "blocked", "blocker": "rustc internal trait ascription type unsupported"},
        "TraitObject": {"status": "handled", "handler": "hir_rewrites.py:rewrite_dyn_to_enum (closed-world dyn Trait -> tagged enum)"},
        "Err": {"status": "blocked", "blocker": "compile-error recovery type unsupported"},
        "Pat": {"status": "blocked", "blocker": "unstable pattern types unsupported"},
        "FieldOf": {"status": "blocked", "blocker": "rustc internal field_of type unsupported"},
        "View": {"status": "blocked", "blocker": "rustc internal view type unsupported"},
        "Infer": {"status": "handled", "handler": "rustc_ir.rs:tcx typeck resolves inferred types before ty_str"},
    },
}


def extract_hir_enums_from_docker() -> tuple[str, dict[str, list[str]]]:
    py_code = """
import re, json, subprocess
rustc_ver = subprocess.check_output(["rustc", "--version"], text=True).strip()
path = "/opt/rustup/toolchains/nightly-2026-12-20-x86_64-unknown-linux-gnu/lib/rustlib/rustc-src/rust/compiler/rustc_hir/src/hir.rs"
text = open(path).read()
targets = ["ItemKind", "ExprKind", "PatKind", "StmtKind", "TyKind"]
out = {}
for name in targets:
    m = re.search(rf"pub enum {name}\\b[^{{]*\\{{", text)
    assert m, name
    i = m.end()
    depth = 1
    while i < len(text) and depth > 0:
        if text[i] == "{": depth += 1
        elif text[i] == "}": depth -= 1
        i += 1
    body = text[m.end():i-1]
    variants = []
    d = 0
    for line in body.splitlines():
        s = line.strip()
        if d == 0 and s and not s.startswith("//") and not s.startswith("#") and not s.startswith("/*") and not s.startswith("*"):
            vm = re.match(r"^([A-Z][A-Za-z0-9_]*)\\b", s)
            if vm:
                variants.append(vm.group(1))
        for ch in s:
            if ch == "/" and s.startswith("//"): break
            if ch in "{(": d += 1
            elif ch in "})": d -= 1
    out[name] = variants
print(json.dumps({"rustc": rustc_ver, "enums": out}))
"""
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    proc = subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-e", f"RUSTUP_TOOLCHAIN={TOOLCHAIN}",
            IMAGE, "sh", "-c", f"echo {b64} | base64 -d | python3",
        ],
        capture_output=True, text=True, check=True, timeout=30,
    )
    data = json.loads(proc.stdout)
    return data["rustc"], data["enums"]


def build_matrix(rustc_ver: str, enums: dict[str, list[str]]) -> dict:
    categories = {}
    total = 0
    handled = 0
    blocked = 0
    missing = []

    for cat, variants in enums.items():
        spec = MATRIX_SPEC.get(cat, {})
        entries = []
        cat_h = 0
        cat_b = 0
        for v in variants:
            total += 1
            entry = spec.get(v)
            if not entry:
                missing.append(f"{cat}::{v}")
                entries.append({"variant": v, "status": "missing"})
                continue
            status = entry.get("status")
            if status == "handled":
                handled += 1
                cat_h += 1
                entries.append({"variant": v, "status": "handled", "handler": entry["handler"]})
            elif status == "blocked":
                blocked += 1
                cat_b += 1
                entries.append({"variant": v, "status": "blocked", "blocker": entry["blocker"]})
            else:
                missing.append(f"{cat}::{v}")
                entries.append({"variant": v, "status": "invalid"})
        categories[cat] = {
            "total": len(variants),
            "handled": cat_h,
            "blocked": cat_b,
            "variants": entries,
        }

    return {
        "rustc": rustc_ver,
        "toolchain": TOOLCHAIN,
        "totals": {
            "total": total,
            "handled": handled,
            "blocked": blocked,
            "missing": len(missing),
        },
        "missing": missing,
        "categories": categories,
    }


def render_md(matrix: dict) -> str:
    t = matrix["totals"]
    lines = [
        "# HIR Coverage Matrix",
        "",
        f"Generated from `{matrix['rustc']}` (`{matrix['toolchain']}`) in Docker.",
        "",
        f"**Totals:** `{t['handled']}` handled, `{t['blocked']}` blocked, `{t['missing']}` missing (of `{t['total']}` total HIR kinds).",
        "",
        "| Category | Total | Handled | Blocked |",
        "|---|---:|---:|---:|",
    ]
    for cat, info in matrix["categories"].items():
        lines.append(f"| `{cat}` | {info['total']} | {info['handled']} | {info['blocked']} |")
    lines.append("")
    for cat, info in matrix["categories"].items():
        lines.append(f"## `hir::{cat}` ({info['handled']}/{info['total']} handled)")
        lines.append("")
        lines.append("| Variant | Status | Handler / Blocker |")
        lines.append("|---|---|---|")
        for v in info["variants"]:
            detail = v.get("handler") or v.get("blocker") or "MISSING"
            lines.append(f"| `{v['variant']}` | `{v['status']}` | {detail} |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    rustc_ver, enums = extract_hir_enums_from_docker()
    matrix = build_matrix(rustc_ver, enums)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(matrix, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(matrix), encoding="utf-8")
    t = matrix["totals"]
    print(f"HIR matrix: {t['handled']} handled, {t['blocked']} blocked, {t['missing']} missing / {t['total']} total")
    if matrix["missing"]:
        print("MISSING:", ", ".join(matrix["missing"]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
