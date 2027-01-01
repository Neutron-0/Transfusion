"""Rust type parsing, normalization, and Blood identifier helpers (split from rust_ir.py)."""
from __future__ import annotations

from typing import Any

from .core import Problem

_SCALARS = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "f64", "bool", "str", "&[u8]"}
_INT_TYPES = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"}
_BIN_OPS = {"+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "&&", "||", "&", "|", "^", "<<", ">>"}

def _is_fixed_array(ty: str) -> tuple[str, int] | None:
    import re
    m = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64|isize|usize|char|bool|f64); (\d+)\]", ty)
    if m:
        return m.group(1), int(m.group(2))
    return None


def parse_box_type(ty: str) -> str | None:
    """Return inner type if ty is Box<T>, else None."""
    for prefix in ("std::boxed::Box<", "alloc::boxed::Box<", "Box<"):
        if ty.startswith(prefix) and ty.endswith(">"):
            inner = ty[len(prefix):-1].strip()
            if inner:
                return inner
    return None


def _split_top_level_type_args(s: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(s):
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(s[start:i].strip())
            start = i + 1
    parts.append(s[start:].strip())
    return parts


def parse_option_type(ty: str) -> str | None:
    """Return inner type if ty is Option<T>, else None."""
    for prefix in ("std::option::Option<", "core::option::Option<", "Option<"):
        if ty.startswith(prefix) and ty.endswith(">"):
            inner = ty[len(prefix):-1].strip()
            if inner:
                return inner
    return None


def parse_result_type(ty: str) -> tuple[str, str] | None:
    """Return (ok_ty, err_ty) if ty is Result<T, E>, else None."""
    for prefix in ("std::result::Result<", "core::result::Result<", "Result<"):
        if ty.startswith(prefix) and ty.endswith(">"):
            inner = ty[len(prefix):-1].strip()
            parts = _split_top_level_type_args(inner)
            if len(parts) == 2 and parts[0] and parts[1]:
                return parts[0], parts[1]
    return None


def parse_vec_type(ty: str) -> str | None:
    """Return element type if ty is Vec<T>, else None."""
    for prefix in ("std::vec::Vec<", "alloc::vec::Vec<", "Vec<"):
        if ty.startswith(prefix) and ty.endswith(">"):
            inner = ty[len(prefix):-1].strip()
            if inner:
                return inner
    return None


def parse_slice_type(ty: str) -> str | None:
    """Return element type if ty is &[T] or [T] (excluding fixed-size arrays), else None."""
    t = ty.strip()
    if t.startswith("&[") and t.endswith("]"):
        inner = t[2:-1].strip()
        if inner and ";" not in inner:
            return inner
    if t.startswith("[") and t.endswith("]") and ";" not in t:
        inner = t[1:-1].strip()
        if inner:
            return inner
    return None


def parse_map_type(ty: str) -> tuple[str, str] | None:
    """Return (key_ty, val_ty) for HashMap<K, V> or Map<K, V> (order-independent ops only)."""
    for prefix in ("std::collections::HashMap<", "std::collections::hash_map::HashMap<", "HashMap<", "Map<"):
        if ty.startswith(prefix) and ty.endswith(">"):
            inner = ty[len(prefix):-1].strip()
            parts = _split_top_level_type_args(inner)
            if len(parts) == 2 and parts[0] and parts[1]:
                return parts[0], parts[1]
    return None


def parse_set_type(ty: str) -> str | None:
    """Return element type for HashSet<T> or Set<T> (order-independent ops only)."""
    for prefix in ("std::collections::HashSet<", "std::collections::hash_set::HashSet<", "HashSet<", "Set<"):
        if ty.startswith(prefix) and ty.endswith(">"):
            inner = ty[len(prefix):-1].strip()
            if inner:
                return inner
    return None


def parse_tuple_type(ty: str) -> list[str] | None:
    """Return element types if ty is a non-empty tuple `(T1, T2, ...)`, else None."""
    t = ty.strip()
    if not (t.startswith("(") and t.endswith(")")) or t == "()":
        return None
    inner = t[1:-1].strip()
    if not inner:
        return None
    parts = [p.strip() for p in _split_top_level_type_args(inner) if p.strip()]
    if len(parts) >= 1:
        return parts
    return None


_BUILTIN_OPT_RES_CTORS = {
    "std::option::Option::Some": ".Some",
    "core::option::Option::Some": ".Some",
    "std::prelude::v1::Some": ".Some",
    "core::prelude::v1::Some": ".Some",
    "Option::Some": ".Some",
    "Some": ".Some",
    "std::option::Option::None": ".None",
    "core::option::Option::None": ".None",
    "std::prelude::v1::None": ".None",
    "core::prelude::v1::None": ".None",
    "Option::None": ".None",
    "None": ".None",
    "std::result::Result::Ok": ".Ok",
    "core::result::Result::Ok": ".Ok",
    "std::prelude::v1::Ok": ".Ok",
    "core::prelude::v1::Ok": ".Ok",
    "Result::Ok": ".Ok",
    "Ok": ".Ok",
    "std::result::Result::Err": ".Err",
    "core::result::Result::Err": ".Err",
    "std::prelude::v1::Err": ".Err",
    "core::prelude::v1::Err": ".Err",
    "Result::Err": ".Err",
    "Err": ".Err",
}


def _builtin_opt_res_ctor(path: str) -> str | None:
    if path in _BUILTIN_OPT_RES_CTORS:
        return _BUILTIN_OPT_RES_CTORS[path]
    if path.startswith(("std::", "core::")):
        tail = path.split("::")[-1]
        if tail in ("Some", "None", "Ok", "Err"):
            return f".{tail}"
    return None


def _normalize_inner_ty(ty: str) -> str:
    t = ty.strip()
    if t in ("&str", "&'static str", "String", "std::string::String", "alloc::string::String"):
        return "str"
    if t.startswith("&'") and t.endswith(" str"):
        return "str"
    if t == "usize":
        return "u64"
    if t == "isize":
        return "i64"
    if t == "char":
        return "u32"
    if t in ("std::cmp::Ordering", "core::cmp::Ordering", "Ordering"):
        return "Ordering"
    return t


def _parse_generic_app(ty: str) -> tuple[str, list[str]] | None:
    """Return (base_name, [arg1, ...]) for simple generic type applications like Wrap<T>."""
    lt = ty.find("<")
    if lt is None or not ty.endswith(">"):
        return None
    base = ty[:lt].strip()
    if not base or not base.replace("::", "").replace("_", "").isalnum():
        return None
    inner = ty[lt + 1:-1].strip()
    if not inner:
        return None
    args = _split_top_level_type_args(inner)
    if not all(args):
        return None
    return base, args


_BLOOD_RESERVED_IDENTS = frozenset({"region"})


def _blood_ident(name: str) -> str:
    return f"r#{name}" if name in _BLOOD_RESERVED_IDENTS else name


def _format_type_params(type_params: list[dict[str, Any]]) -> str:
    if not type_params:
        return ""
    parts = []
    for tp in type_params:
        bounds = tp.get("bounds") or []
        if bounds:
            parts.append(f"{tp['name']}: {' + '.join(bounds)}")
        else:
            parts.append(tp["name"])
    return "<" + ", ".join(parts) + ">"
