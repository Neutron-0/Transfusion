"""Hybrid Rust-to-Blood porting: verified functions become native Blood;
safe-ABI blocked functions stay in Rust behind `extern "C"` + `catch_unwind`;
unsafe-ABI signatures are explicitly blocked.

Never labels bridged Rust code as converted.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .core import atomic, mkdir
from .crate_port import (
    _split_top_level_blood_blocks,
    default_eval_cache_dir,
    default_vendor_cache_dir,
    evaluate_cargo_root,
)
from .port import DEFAULT_SANDBOX_IMAGE

_SCALAR_TO_ABI: dict[str, tuple[str, str]] = {
    "i8": ("i8", "i8"),
    "i16": ("i16", "i16"),
    "i32": ("i32", "i32"),
    "i64": ("i64", "i64"),
    "u8": ("u8", "u8"),
    "u16": ("u16", "u16"),
    "u32": ("u32", "u32"),
    "u64": ("u64", "u64"),
    "isize": ("isize", "i64"),
    "usize": ("usize", "u64"),
    "f32": ("f32", "f32"),
    "f64": ("f64", "f64"),
    "bool": ("bool", "bool"),
}

_UNIT_TYPES = {"()", ""}


def _clean_ty(ty: str) -> str:
    return re.sub(r"\s+", " ", ty.strip())


def check_c_abi_signature(
    params: list[tuple[str, str]],
    ret_type: str,
    *,
    is_unsafe: bool = False,
    is_async: bool = False,
    has_generics: bool = False,
) -> dict[str, Any]:
    """Validate whether a Rust function signature can safely cross a C ABI boundary.

    Returns dict with keys:
      - safe: bool
      - reason: str (empty when safe)
      - rust_params: list of Rust extern "C" parameter specs
      - blood_params: list of Blood extern service parameter specs
      - rust_ret: Rust extern "C" return type
      - blood_ret: Blood extern service return type
      - conversions: list of Rust wrapper conversion descriptors
    """
    if is_unsafe:
        return {"safe": False, "reason": "unsafe fn cannot be bridged across C ABI"}
    if is_async:
        return {"safe": False, "reason": "async fn cannot be bridged across C ABI"}
    if has_generics:
        return {"safe": False, "reason": "generic/trait-bounded fn cannot cross C ABI"}

    rust_params: list[str] = []
    blood_params: list[str] = []
    conversions: list[dict[str, str]] = []

    for pname, raw_ty in params:
        ty = _clean_ty(raw_ty)
        # Reject raw pointers explicitly
        if ty.startswith("*const") or ty.startswith("*mut"):
            return {"safe": False, "reason": f"raw pointer parameter '{pname}: {ty}' cannot cross C ABI safely"}
        # Reject lifetimes in param types
        if "'" in ty:
            return {"safe": False, "reason": f"lifetime parameter '{pname}: {ty}' cannot cross C ABI safely"}
        # Reject closures / trait objects / generics
        if any(tok in ty for tok in ("dyn ", "impl ", "Fn(", "FnMut(", "FnOnce(")):
            return {"safe": False, "reason": f"non-concrete parameter '{pname}: {ty}' cannot cross C ABI safely"}
        # Reject heap / enum / compound Rust types that cannot safely cross C ABI
        if any(ty.startswith(p) for p in ("Option<", "Result<", "Vec<", "Box<", "HashMap<", "BTreeMap<", "Arc<", "Rc<", "String")):
            return {"safe": False, "reason": f"non-C-ABI parameter '{pname}: {ty}' cannot cross C ABI safely"}

        if ty in _SCALAR_TO_ABI:
            r_ty, b_ty = _SCALAR_TO_ABI[ty]
            rust_params.append(f"{pname}: {r_ty}")
            blood_params.append(f"{pname}: {b_ty}")
            conversions.append({"name": pname, "kind": "scalar", "ty": r_ty})
        elif ty == "&str":
            rust_params.append(f"{pname}_ptr: *const u8, {pname}_len: usize")
            blood_params.append(f"{pname}: [u8]")
            conversions.append({"name": pname, "kind": "str_slice"})
        elif ty == "&[u8]":
            rust_params.append(f"{pname}_ptr: *const u8, {pname}_len: usize")
            blood_params.append(f"{pname}: [u8]")
            conversions.append({"name": pname, "kind": "bytes_slice"})
        elif ty == "&mut [u8]":
            rust_params.append(f"{pname}_ptr: *mut u8, {pname}_len: usize")
            blood_params.append(f"mut {pname}: [u8]")
            conversions.append({"name": pname, "kind": "mut_bytes_slice"})
        else:
            return {"safe": False, "reason": f"unsupported C-ABI parameter type '{pname}: {ty}'"}

    rt = _clean_ty(ret_type)
    if rt in _UNIT_TYPES:
        rust_ret, blood_ret = "()", "()"
    elif rt in _SCALAR_TO_ABI:
        rust_ret, blood_ret = _SCALAR_TO_ABI[rt]
    else:
        return {"safe": False, "reason": f"return type '{rt}' cannot cross C ABI safely"}

    return {
        "safe": True,
        "reason": "",
        "rust_params": rust_params,
        "blood_params": blood_params,
        "rust_ret": rust_ret,
        "blood_ret": blood_ret,
        "conversions": conversions,
    }


def _panic_default_for_ret(rust_ret: str) -> str:
    if rust_ret == "()":
        return "()"
    if rust_ret == "bool":
        return "false"
    if rust_ret in ("f32", "f64"):
        return "0.0"
    if rust_ret.startswith("i"):
        return "-1"
    return "0"


def _parse_pub_fns_in_file(src_path: Path) -> list[dict[str, Any]]:
    """Extract top-level pub fn signatures and non-empty body line counts from a .rs file."""
    text = src_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    out: list[dict[str, Any]] = []
    pat = re.compile(
        r"^(?P<vis>pub(?:\([^)]*\))?\s+)?"
        r"(?P<async>async\s+)?"
        r"(?P<unsafe>unsafe\s+)?"
        r"fn\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
        r"(?P<generics><[^>]*>)?\s*\("
    )
    i = 0
    while i < len(lines):
        m = pat.match(lines[i].strip())
        if not m:
            i += 1
            continue
        start = i
        # Collect signature up to '{'
        sig_buf = lines[i]
        j = i
        while "{" not in sig_buf and j + 1 < len(lines):
            j += 1
            sig_buf += " " + lines[j].strip()
        if "{" not in sig_buf:
            i += 1
            continue
        sig_head = sig_buf.split("{", 1)[0].strip()
        # Count balanced braces to find end of function
        depth = 0
        k = i
        started = False
        while k < len(lines):
            for ch in lines[k]:
                if ch == "{":
                    depth += 1
                    started = True
                elif ch == "}":
                    depth -= 1
            if started and depth == 0:
                break
            k += 1
        body_lines = sum(
            1 for ln in lines[start : k + 1]
            if ln.strip() and not ln.strip().startswith("//")
        )
        # Parse params and return type
        paren_start = sig_head.find("(")
        paren_end = sig_head.rfind(")")
        params: list[tuple[str, str]] = []
        if paren_start >= 0 and paren_end > paren_start:
            raw_params = sig_head[paren_start + 1 : paren_end].strip()
            if raw_params:
                for part in _split_top_level_commas(raw_params):
                    if ":" in part:
                        pn, pt = part.split(":", 1)
                        params.append((pn.strip(), pt.strip()))
        ret_type = "()"
        after = sig_head[paren_end + 1 :].strip() if paren_end >= 0 else ""
        if after.startswith("->"):
            ret_type = after[2:].strip()
        out.append({
            "name": m.group("name"),
            "is_pub": bool(m.group("vis")),
            "is_async": bool(m.group("async")),
            "is_unsafe": bool(m.group("unsafe")),
            "has_generics": bool(m.group("generics")),
            "params": params,
            "ret_type": ret_type,
            "lines": body_lines,
            "start_line": start + 1,
            "end_line": k + 1,
        })
        i = k + 1
    return out


def _split_top_level_commas(s: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in s:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def emit_rust_bridge_cdylib(
    crate_name: str,
    bridged: list[dict[str, Any]],
    out_dir: Path,
) -> Path:
    """Generate a Rust cdylib wrapper crate exposing safe extern 'C' shims with catch_unwind."""
    bridge_dir = out_dir / "rust_bridge"
    mkdir(bridge_dir / "src")
    cargo_toml = (
        f'[package]\n'
        f'name = "{crate_name}_bridge"\n'
        f'version = "0.1.0"\n'
        f'edition = "2021"\n\n'
        f'[lib]\n'
        f'crate-type = ["cdylib"]\n\n'
        f'[dependencies]\n'
        f'{crate_name} = {{ path = "../orig_crate" }}\n'
    )
    rs_lines = [
        "// Auto-generated C-ABI bridge for UNCONVERTED Rust functions.",
        "// These functions remain in Rust and are NOT converted to Blood.",
        "use std::panic::{catch_unwind, AssertUnwindSafe};",
        "",
    ]
    for fn in bridged:
        abi = fn["abi"]
        sym = fn["c_symbol"]
        mod_path = fn["rust_path"]
        rs_params = ", ".join(abi["rust_params"])
        rs_ret = abi["rust_ret"]
        panic_val = _panic_default_for_ret(rs_ret)
        rs_lines.append("#[no_mangle]")
        rs_lines.append(f'pub extern "C" fn {sym}({rs_params}) -> {rs_ret} {{')
        rs_lines.append("    catch_unwind(AssertUnwindSafe(|| {")
        call_args: list[str] = []
        for conv in abi["conversions"]:
            n = conv["name"]
            kind = conv["kind"]
            if kind == "scalar":
                call_args.append(n)
            elif kind == "str_slice":
                rs_lines.append(f"        let __{n}_bytes = if {n}_len == 0 {{ &[] }} else {{ unsafe {{ std::slice::from_raw_parts({n}_ptr, {n}_len) }} }};")
                rs_lines.append(f"        let __{n} = match std::str::from_utf8(__{n}_bytes) {{ Ok(s) => s, Err(_) => return {panic_val} }};")
                call_args.append(f"__{n}")
            elif kind == "bytes_slice":
                rs_lines.append(f"        let __{n} = if {n}_len == 0 {{ &[] }} else {{ unsafe {{ std::slice::from_raw_parts({n}_ptr, {n}_len) }} }};")
                call_args.append(f"__{n}")
            elif kind == "mut_bytes_slice":
                rs_lines.append(f"        let __{n} = if {n}_len == 0 {{ &mut [] }} else {{ unsafe {{ std::slice::from_raw_parts_mut({n}_ptr, {n}_len) }} }};")
                call_args.append(f"__{n}")
        rs_lines.append(f"        {mod_path}({', '.join(call_args)})")
        rs_lines.append(f"    }})).unwrap_or({panic_val})")
        rs_lines.append("}")
        rs_lines.append("")

    atomic(bridge_dir / "Cargo.toml", cargo_toml.encode("utf-8"))
    atomic(bridge_dir / "src" / "lib.rs", ("\n".join(rs_lines) + "\n").encode("utf-8"))
    return bridge_dir


def emit_blood_extern_service(bridged: list[dict[str, Any]], service_name: str = "RustBridge") -> str:
    """Generate the Blood `extern service` declaration for bridged Rust functions."""
    lines = [
        "// Auto-generated C-ABI bindings to UNCONVERTED Rust functions.",
        f"pub extern service {service_name} {{",
    ]
    for fn in bridged:
        b_params = ", ".join(fn["abi"]["blood_params"])
        b_ret = fn["abi"]["blood_ret"]
        lines.append(f'    fn {fn["name"]}({b_params}) -> {b_ret} = "{fn["c_symbol"]}";')
    lines.append("}")
    return "\n".join(lines) + "\n"
