"""Shared HIR lowering helpers used by both `transfusion port` and `transfusion convert`."""
from __future__ import annotations

from typing import Any

INT_TYPES: frozenset[str] = frozenset({
    "i8", "i16", "i32", "i64", "isize",
    "u8", "u16", "u32", "u64", "usize",
})

COPY_SCALAR_TYPES: frozenset[str] = INT_TYPES | frozenset({
    "f32", "f64", "bool", "char", "()",
})


def is_non_copy_borrowed_view(node: dict[str, Any]) -> bool:
    """True if an HIR node is a borrowed view (e.g. indexing a Vec/slice) of a non-Copy value."""
    cur = node
    while isinstance(cur, dict):
        k = cur.get("kind")
        if k in ("addr_of", "deref"):
            cur = cur.get("expr")
        elif k == "method_call" and cur.get("method") in ("as_str", "as_bytes", "to_string", "to_owned") and not (cur.get("args") or []):
            cur = cur.get("recv")
        else:
            break
    if not isinstance(cur, dict) or cur.get("kind") != "index":
        return False
    raw_ty = str(cur.get("ty") or node.get("ty") or "").strip().lstrip("&").strip()
    return raw_ty not in COPY_SCALAR_TYPES


def clone_if_borrowed_view(node: dict[str, Any], lowered: str) -> str:
    """Append `.clone()` when a non-Copy borrowed view escapes into a tuple, struct, array, or return."""
    if is_non_copy_borrowed_view(node) and not lowered.endswith(".clone()"):
        return f"{lowered}.clone()"
    return lowered


def normalize_std_cli_type(raw_ty: str) -> str:
    """Normalize common std CLI wrapper types (ExitCode, Skip<Args>, Path/PathBuf, String, io::Error)."""
    norm_ty = (
        raw_ty
        .replace("std::iter::Skip<std::env::Args>", "std::vec::Vec<std::string::String>")
        .replace("std::process::ExitCode", "u8")
        .replace("ExitCode", "u8")
        .replace("&&std::path::PathBuf", "str")
        .replace("&std::path::PathBuf", "str")
        .replace("std::path::PathBuf", "str")
        .replace("&&std::path::Path", "str")
        .replace("&std::path::Path", "str")
        .replace("std::path::Path", "str")
        .replace("&&std::string::String", "str")
        .replace("&std::string::String", "str")
        .replace("std::string::String", "str")
        .replace("&&std::io::Error", "str")
        .replace("&std::io::Error", "str")
        .replace("std::io::Error", "str")
    )
    if norm_ty in ("Error", "&Error", "Path", "&Path", "PathBuf", "&PathBuf"):
        return "str"
    return norm_ty
