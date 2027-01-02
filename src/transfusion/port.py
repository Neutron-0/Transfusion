"""Deterministic Rust-to-Blood single-function port with Rust oracle and --network=none sandbox."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .core import Problem, atomic, mkdir, require, wire
from .rust_ir import (
    detect_rust_edition,
    extract_rust_ir,
    lower_rust_ir_to_blood,
    parse_map_type,
    parse_option_type,
    parse_result_type,
    parse_set_type,
    parse_slice_type,
    parse_tuple_type,
    parse_vec_type,
)
from .translate import translate
from .translate_cases import cases as generate_cases

DEFAULT_SANDBOX_IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or "tf-sandbox:latest"


@dataclass
class PortCase:
    args: list[Any]
    expected: Any


def _parse_rust_debug_str(raw: str) -> str:
    """Decode a Rust Debug-formatted string literal (handles \\0, \\', \\xHH, \\u{...})."""
    s = raw.strip()
    if len(s) < 2 or s[0] != '"' or s[-1] != '"':
        return json.loads(s)
    out: list[str] = []
    i = 1
    end = len(s) - 1
    while i < end:
        ch = s[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= end:
            raise Problem(f"truncated escape in Rust debug string: {raw!r}")
        esc = s[i]
        if esc == "n":
            out.append("\n")
        elif esc == "r":
            out.append("\r")
        elif esc == "t":
            out.append("\t")
        elif esc == "\\":
            out.append("\\")
        elif esc == '"':
            out.append('"')
        elif esc == "'":
            out.append("'")
        elif esc == "0":
            out.append("\0")
        elif esc == "x" and i + 2 < end:
            out.append(chr(int(s[i + 1:i + 3], 16)))
            i += 2
        elif esc == "u" and i + 1 < end and s[i + 1] == "{":
            close = s.index("}", i + 2)
            out.append(chr(int(s[i + 2:close], 16)))
            i = close
        else:
            out.append(esc)
        i += 1
    return "".join(out)


def _escape_rust_str(s: str) -> str:
    """Format a Python string as a valid Rust/Blood string literal (using \\0 and \\u{...})."""
    out = ['"']
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\0":
            out.append("\\0")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{{{ord(ch):x}}}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _escape_rust_char(value: Any) -> str:
    """Format a Python int code point or 1-char string as a valid Rust char literal."""
    if isinstance(value, str):
        if len(value) != 1:
            raise Problem(f"invalid char literal value: {value!r}")
        code = ord(value)
    elif isinstance(value, bool):
        raise Problem(f"invalid char literal value: {value!r}")
    else:
        code = int(value)
    if code < 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        raise Problem(f"char code point out of Unicode scalar range: {code}")
    ch = chr(code)
    if ch == "\\":
        return "'\\\\'"
    if ch == "'":
        return "'\\''"
    if ch == "\n":
        return "'\\n'"
    if ch == "\r":
        return "'\\r'"
    if ch == "\t":
        return "'\\t'"
    if ch == "\0":
        return "'\\0'"
    if code < 0x20 or code == 0x7F or code > 0x7E:
        return f"'\\u{{{code:x}}}'"
    return f"'{ch}'"


def _rle_bytes(value: list[int]) -> list[tuple[int, int]]:
    """Run-length encode a byte list as (byte_val, count) runs."""
    if not value:
        return []
    runs: list[tuple[int, int]] = []
    cur = int(value[0])
    cnt = 1
    for x in value[1:]:
        b = int(x)
        if b == cur:
            cnt += 1
        else:
            runs.append((cur, cnt))
            cur = b
            cnt = 1
    runs.append((cur, cnt))
    return runs


def _rust_bytes_rle(value: list[int]) -> str:
    runs = _rle_bytes(value)
    stmts = ["let mut __b: Vec<u8> = Vec::with_capacity(%d);" % len(value)]
    for b, cnt in runs:
        if cnt == 1:
            stmts.append(f"__b.push({b}_u8);")
        else:
            stmts.append(f"__b.extend(std::iter::repeat({b}_u8).take({cnt}));")
    return "{ " + " ".join(stmts) + " __b }"


def _blood_literal(value: Any, kind: str) -> str:
    if isinstance(value, dict) and "__option__" in value:
        if value["__option__"] == "None":
            return ".None"
        return f".Some({_blood_literal(value['value'], value['ty'])})"
    if isinstance(value, dict) and "__result__" in value:
        if value["__result__"] == "Ok":
            return f".Ok({_blood_literal(value['value'], value['ty'])})"
        return f".Err({_blood_literal(value['value'], value['ty'])})"
    if isinstance(value, dict) and "__map__" in value:
        k_ty = _blood_ty_name(value["kty"])
        v_ty = _blood_ty_name(value["vty"])
        entries = value["__map__"]
        if not entries:
            return f"Map.new<{k_ty}, {v_ty}>()"
        inserts = "\n    ".join(
            f"__m.replace(move {_blood_literal(k, value['kty'])}, move {_blood_literal(v, value['vty'])})"
            for k, v in entries
        )
        return f"{{\n    let __m = Map.new<{k_ty}, {v_ty}>()\n    {inserts}\n    __m\n}}"
    if isinstance(value, dict) and "__set__" in value:
        e_ty = _blood_ty_name(value["ty"])
        entries = value["__set__"]
        if not entries:
            return f"Set.new<{e_ty}>()"
        inserts = "\n    ".join(
            f"__s.insert(move {_blood_literal(x, value['ty'])})"
            for x in entries
        )
        return f"{{\n    let __s = Set.new<{e_ty}>()\n    {inserts}\n    __s\n}}"
    if isinstance(value, dict) and "__enum__" in value:
        fields = value.get("fields")
        named = value.get("named_fields")
        if named is not None:
            args = ", ".join(f"{k}: {_blood_literal(v, t)}" for k, (v, t) in named.items())
            return f"{value['__enum__']}.{value['variant']} {{ {args} }}"
        if fields:
            args = ", ".join(_blood_literal(v, t) for v, t in fields)
            return f"{value['__enum__']}.{value['variant']}({args})"
        return f"{value['__enum__']}.{value['variant']}"
    if isinstance(value, dict) and "__ctor__" in value:
        cargs = ", ".join(_blood_literal(a, t) for a, t in zip(value.get("args", []), value.get("arg_types", [])))
        return f"{value['struct']}.{value['__ctor__']}({cargs})"
    if isinstance(value, dict) and "__struct__" in value:
        fields = ", ".join(f"{'r#' + k if k == 'region' else k}: {_blood_literal(v, t)}" for k, (v, t) in value["fields"].items())
        return f"{value['__struct__']} {{ {fields} }}"
    if isinstance(value, dict) and "__tuple__" in value:
        elems = ", ".join(_blood_literal(v, t) for v, t in value["__tuple__"])
        if len(value["__tuple__"]) == 1:
            return f"({elems},)"
        return f"({elems})"
    if kind == "bool":
        return "true" if value else "false"
    if kind == "char":
        if isinstance(value, str):
            if len(value) != 1:
                raise Problem(f"invalid char literal value: {value!r}")
            code = ord(value)
        elif isinstance(value, bool):
            raise Problem(f"invalid char literal value: {value!r}")
        else:
            code = int(value)
        if code < 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            raise Problem(f"char code point out of Unicode scalar range: {code}")
        return f"{code}u32"
    if kind in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"):
        return f"{int(value)}{kind}"
    if kind == "usize":
        return f"{int(value)}u64"
    if kind == "isize":
        return f"{int(value)}i64"
    if kind == "f64":
        fv = float(value)
        if math.isnan(fv):
            return "(0.0f64 / 0.0f64)"
        if math.isinf(fv):
            return "(1.0f64 / 0.0f64)" if fv > 0 else "(-1.0f64 / 0.0f64)"
        if fv == 0.0 and math.copysign(1.0, fv) < 0:
            return "(-0.0f64)"
        return f"{fv}f64"
    if kind in ("str", "String", "&str", "std::string::String", "alloc::string::String"):
        return _escape_rust_str(str(value))
    if kind == "&[u8]":
        if len(value) > 64:
            runs = _rle_bytes(value)
            stmts = ["let __b = Vec.new<u8>()"]
            for ri, (b, cnt) in enumerate(runs):
                if cnt == 1:
                    stmts.append(f"__b.push({b}u8)")
                else:
                    iv = f"__r{ri}"
                    stmts.append(f"let {iv} = 0u64\n    while {iv} < {cnt}u64 {{ __b.push({b}u8); {iv} = {iv} + 1u64 }}")
            return "{\n    " + "\n    ".join(stmts) + "\n    __b\n}"
        items = ", ".join(f"{int(b)}u8" for b in value)
        return f"[{items}]"
    fm = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64); (\d+)\]", kind)
    if fm:
        elem = fm.group(1)
        items = ", ".join(f"{int(x)}{elem}" for x in value)
        return f"[{items}]"
    vec_inner = parse_vec_type(kind)
    if vec_inner is not None:
        if not value:
            return f"Vec.new<{_blood_ty_name(vec_inner)}>()"
        pushes = "\n    ".join(f"__v.push({_blood_literal(x, vec_inner)})" for x in value)
        return f"{{\n    let __v = Vec.new<{_blood_ty_name(vec_inner)}>()\n    {pushes}\n    __v\n}}"
    slice_inner = parse_slice_type(kind)
    if slice_inner is not None:
        items = ", ".join(_blood_literal(x, slice_inner) for x in value)
        return f"[{items}]"
    map_pair = parse_map_type(kind)
    if map_pair is not None:
        k_ty, v_ty = map_pair
        items = value["__map__"] if isinstance(value, dict) and "__map__" in value else value
        if not items:
            return f"Map.new<{_blood_ty_name(k_ty)}, {_blood_ty_name(v_ty)}>()"
        inserts = "\n    ".join(
            f"__m.replace(move {_blood_literal(k, k_ty)}, move {_blood_literal(v, v_ty)})"
            for k, v in items
        )
        return f"{{\n    let __m = Map.new<{_blood_ty_name(k_ty)}, {_blood_ty_name(v_ty)}>()\n    {inserts}\n    __m\n}}"
    set_inner = parse_set_type(kind)
    if set_inner is not None:
        items = value["__set__"] if isinstance(value, dict) and "__set__" in value else value
        if not items:
            return f"Set.new<{_blood_ty_name(set_inner)}>()"
        inserts = "\n    ".join(
            f"__s.insert(move {_blood_literal(x, set_inner)})"
            for x in items
        )
        return f"{{\n    let __s = Set.new<{_blood_ty_name(set_inner)}>()\n    {inserts}\n    __s\n}}"
    if kind.startswith("Map<") and kind.endswith(">"):
        inner = kind[4:-1]
        depth = 0
        split_at = -1
        for i, ch in enumerate(inner):
            if ch == "<":
                depth += 1
            elif ch == ">":
                depth -= 1
            elif ch == "," and depth == 0:
                split_at = i
                break
        if split_at != -1:
            k_ty = inner[:split_at].strip()
            v_ty = inner[split_at + 1:].strip()
            items = value["__map__"] if isinstance(value, dict) and "__map__" in value else value
            if not items:
                return f"Map.new<{_blood_ty_name(k_ty)}, {_blood_ty_name(v_ty)}>()"
            inserts = "\n    ".join(
                f"__m.replace(move {_blood_literal(k, k_ty)}, move {_blood_literal(v, v_ty)})"
                for k, v in items
            )
            return f"{{\n    let __m = Map.new<{_blood_ty_name(k_ty)}, {_blood_ty_name(v_ty)}>()\n    {inserts}\n    __m\n}}"
    if kind.startswith("Set<") and kind.endswith(">"):
        e_ty = kind[4:-1].strip()
        items = value["__set__"] if isinstance(value, dict) and "__set__" in value else value
        if not items:
            return f"Set.new<{_blood_ty_name(e_ty)}>()"
        inserts = "\n    ".join(
            f"__s.insert(move {_blood_literal(x, e_ty)})"
            for x in items
        )
        return f"{{\n    let __s = Set.new<{_blood_ty_name(e_ty)}>()\n    {inserts}\n    __s\n}}"
    if kind == "()":
        return "()"
    raise Problem(f"unsupported Blood literal type: {kind}")


def _blood_ty_name(rust_ty: str) -> str:
    if rust_ty in ("&str", "String", "std::string::String", "alloc::string::String"):
        return "str"
    if rust_ty == "usize":
        return "u64"
    if rust_ty == "isize":
        return "i64"
    if "::" in rust_ty and not rust_ty.startswith(("std::", "core::", "alloc::")):
        return rust_ty.split("::")[-1]
    return rust_ty


def _rust_literal(value: Any, kind: str) -> str:
    if isinstance(value, dict) and "__option__" in value:
        if value["__option__"] == "None":
            return "None"
        return f"Some({_rust_literal(value['value'], value['ty'])})"
    if isinstance(value, dict) and "__result__" in value:
        if value["__result__"] == "Ok":
            return f"Ok({_rust_literal(value['value'], value['ty'])})"
        return f"Err({_rust_literal(value['value'], value['ty'])})"
    if isinstance(value, dict) and "__map__" in value:
        entries = value["__map__"]
        if not entries:
            return "std::collections::HashMap::new()"
        inserts = " ".join(
            f"__m.insert({_rust_literal(k, value['kty'])}, {_rust_literal(v, value['vty'])});"
            for k, v in entries
        )
        return f"{{ let mut __m = std::collections::HashMap::new(); {inserts} __m }}"
    if isinstance(value, dict) and "__set__" in value:
        entries = value["__set__"]
        if not entries:
            return "std::collections::HashSet::new()"
        inserts = " ".join(
            f"__s.insert({_rust_literal(x, value['ty'])});"
            for x in entries
        )
        return f"{{ let mut __s = std::collections::HashSet::new(); {inserts} __s }}"
    if isinstance(value, dict) and "__enum__" in value:
        fields = value.get("fields")
        named = value.get("named_fields")
        if named is not None:
            args = ", ".join(f"{k}: {_rust_literal(v, t)}" for k, (v, t) in named.items())
            return f"{value['__enum__']}::{value['variant']} {{ {args} }}"
        if fields:
            args = ", ".join(_rust_literal(v, t) for v, t in fields)
            return f"{value['__enum__']}::{value['variant']}({args})"
        return f"{value['__enum__']}::{value['variant']}"
    if isinstance(value, dict) and "__ctor__" in value:
        cargs = ", ".join(_blood_literal(a, t) for a, t in zip(value.get("args", []), value.get("arg_types", [])))
        return f"{value['struct']}.{value['__ctor__']}({cargs})"
    if isinstance(value, dict) and "__struct__" in value:
        fields = ", ".join(f"{k}: {_rust_literal(v, t)}" for k, (v, t) in value["fields"].items())
        return f"{value['__struct__']} {{ {fields} }}"
    if kind == "bool":
        return "true" if value else "false"
    if kind == "char":
        return _escape_rust_char(value)
    if kind in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize"):
        return f"{int(value)}_{kind}"
    if kind == "f64":
        fv = float(value)
        if math.isnan(fv):
            return "f64::NAN"
        if math.isinf(fv):
            return "f64::INFINITY" if fv > 0 else "f64::NEG_INFINITY"
        if fv == 0.0 and math.copysign(1.0, fv) < 0:
            return "-0.0_f64"
        return f"{fv}_f64"
    if kind in ("str", "&str"):
        return _escape_rust_str(str(value))
    if kind in ("String", "std::string::String", "alloc::string::String"):
        return f"String::from({_escape_rust_str(str(value))})"
    if kind == "&[u8]":
        if len(value) > 64:
            return f"&{_rust_bytes_rle(value)}"
        items = ", ".join(f"{int(b)}_u8" for b in value)
        return f"&[{items}]"
    fm = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64); (\d+)\]", kind)
    if fm:
        elem = fm.group(1)
        items = ", ".join(f"{int(x)}_{elem}" for x in value)
        return f"[{items}]"
    vec_inner = parse_vec_type(kind)
    if vec_inner is not None:
        items = ", ".join(_rust_literal(x, vec_inner) for x in value)
        return f"vec![{items}]"
    slice_inner = parse_slice_type(kind)
    if slice_inner is not None:
        items = ", ".join(_rust_literal(x, slice_inner) for x in value)
        return f"&[{items}]"
    map_pair = parse_map_type(kind)
    if map_pair is not None:
        k_ty, v_ty = map_pair
        entries = value["__map__"] if isinstance(value, dict) and "__map__" in value else value
        if not entries:
            return "std::collections::HashMap::new()"
        inserts = " ".join(
            f"__m.insert({_rust_literal(k, k_ty)}, {_rust_literal(v, v_ty)});"
            for k, v in entries
        )
        return f"{{ let mut __m = std::collections::HashMap::new(); {inserts} __m }}"
    set_inner = parse_set_type(kind)
    if set_inner is not None:
        entries = value["__set__"] if isinstance(value, dict) and "__set__" in value else value
        if not entries:
            return "std::collections::HashSet::new()"
        inserts = " ".join(
            f"__s.insert({_rust_literal(x, set_inner)});"
            for x in entries
        )
        return f"{{ let mut __s = std::collections::HashSet::new(); {inserts} __s }}"
    if kind == "()":
        return "()"
    raise Problem(f"unsupported Rust literal type: {kind}")


def _check_docker(image: str) -> None:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem(f"Docker sandbox unavailable: {exc}") from exc
    require(proc.returncode == 0,
            f"Docker sandbox image {image!r} unavailable or daemon stopped: {proc.stderr.strip()}")


def _run_in_sandbox(sandbox_dir: Path, cmd: str, *, image: str = DEFAULT_SANDBOX_IMAGE,
                    timeout: int = 60) -> subprocess.CompletedProcess[str]:
    _check_docker(image)
    mount = f"{sandbox_dir.resolve()}:/work"
    try:
        return subprocess.run(
            ["docker", "--rm", "run"] if False else
            ["docker", "run", "--rm", "--network=none", "-v", mount, "-w", "/work", image,
             "sh", "-c", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise Problem(f"sandbox timed out after {timeout}s") from exc


def _format_rust_call(function_name: str, args_lits: list[str], param_types: list[str], raw_args: list[Any]) -> str:
    if "." in function_name:
        ty_name, meth = function_name.split(".", 1)
        a0 = raw_args[0] if raw_args and isinstance(raw_args[0], dict) else None
        a0_ty = (a0.get("__enum__") or a0.get("__struct__") or a0.get("struct")) if a0 else None
        if param_types and a0_ty == ty_name:
            return f"({args_lits[0]}).{meth}({', '.join(args_lits[1:])})"
        return f"{ty_name}::{meth}({', '.join(args_lits)})"
    return f"{function_name}({', '.join(args_lits)})"


def _format_blood_call(
    symbol: str,
    args_lits: list[str],
    raw_args: list[Any],
    moved_params: list[bool] | None = None,
) -> str:
    if moved_params:
        args_lits = [
            (f"move {lit}" if i < len(moved_params) and moved_params[i] else lit)
            for i, lit in enumerate(args_lits)
        ]
    if "." in symbol:
        ty_name, meth = symbol.split(".", 1)
        a0 = raw_args[0] if raw_args and isinstance(raw_args[0], dict) else None
        a0_ty = (a0.get("__enum__") or a0.get("__struct__") or a0.get("struct")) if a0 else None
        if a0_ty == ty_name and not (moved_params and moved_params[0]):
            return f"({args_lits[0]}).{meth}({', '.join(args_lits[1:])})"
        return f"{ty_name}.{meth}({', '.join(args_lits)})"
    return f"{symbol}({', '.join(args_lits)})"


MIN_NONFINITE_CASES = 64
MAX_EXHAUSTIVE_CASES = 256
_MAX_SIZE_FROM_CONST = 256
_MAX_BYTE_SLICE_CONST = 16384
_SAFE_INT = 2**53 - 1
_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "i8": (-128, 127),
    "u8": (0, 255),
    "i16": (-32768, 32767),
    "u16": (0, 65535),
    "i32": (-2**31, 2**31 - 1),
    "u32": (0, 2**32 - 1),
    "i64": (-_SAFE_INT, _SAFE_INT),
    "u64": (0, _SAFE_INT),
    "isize": (-_SAFE_INT, _SAFE_INT),
    "usize": (0, _SAFE_INT),
}


def extract_ir_constants(ir_or_node: Any) -> list[int]:
    """Extract integer literal constants from a rustc_ir dict or AST node."""
    found: set[int] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
            return
        if not isinstance(node, dict):
            return
        if node.get("kind") == "lit" and node.get("ty") in _INT_BOUNDS:
            raw = node.get("value")
            try:
                if isinstance(raw, bool):
                    return
                found.add(int(raw))
            except (TypeError, ValueError):
                pass
            return
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v)

    _walk(ir_or_node)
    return sorted(found)


def extract_ir_shift_widths(ir_or_node: Any) -> list[int]:
    """Extract constant shift counts from `<<`/`>>` (and `<<=`/`>>=`) nodes in rustc_ir."""
    found: set[int] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
            return
        if not isinstance(node, dict):
            return
        if node.get("kind") in ("bin", "assign_op") and node.get("op") in ("<<", ">>", "<<=", ">>="):
            rhs = node.get("right") if node.get("kind") == "bin" else node.get("rhs")
            if isinstance(rhs, dict) and rhs.get("kind") == "lit" and rhs.get("ty") in _INT_BOUNDS:
                raw = rhs.get("value")
                try:
                    if not isinstance(raw, bool):
                        s = int(raw)
                        if 1 <= s < 64:
                            found.add(s)
                except (TypeError, ValueError):
                    pass
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v)

    _walk(ir_or_node)
    return sorted(found)


def extract_ir_str_constants(ir_or_node: Any) -> list[str]:
    """Extract string literal constants from a rustc_ir dict or AST node."""
    found: list[str] = []
    seen: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
            return
        if not isinstance(node, dict):
            return
        if node.get("kind") == "lit" and node.get("ty") == "str" and isinstance(node.get("value"), str):
            v = node["value"]
            if len(v) <= 256 and v not in seen:
                seen.add(v)
                found.append(v)
            return
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v)

    _walk(ir_or_node)
    return found


def extract_ir_bytes_constants(ir_or_node: Any) -> list[list[int]]:
    """Extract byte-string literal constants (`b"..."`) from a rustc_ir dict or AST node."""
    found: list[list[int]] = []
    seen: set[tuple[int, ...]] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
            return
        if not isinstance(node, dict):
            return
        if node.get("kind") == "lit" and node.get("ty") == "&[u8]" and isinstance(node.get("value"), list):
            raw = node["value"]
            if len(raw) <= 256 and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 255 for x in raw):
                key = tuple(raw)
                if key not in seen:
                    seen.add(key)
                    found.append(list(key))
            return
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v)

    _walk(ir_or_node)
    return found


def _row_key(row: list[Any]) -> str:
    return json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _dedupe_vals(vals: list[Any]) -> list[Any]:
    seen: set[str] = set()
    out: list[Any] = []
    for v in vals:
        k = json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def generate_inputs_with_meta(
    param_types: list[str],
    structs: dict[str, Any],
    enums: dict[str, Any],
    count: int = MIN_NONFINITE_CASES,
    seed: int = 42,
    low: int = -1000,
    high: int = 1000,
    constants: list[int] | None = None,
    str_constants: list[str] | None = None,
    bytes_constants: list[list[int]] | None = None,
    struct_ctors: dict[str, list[dict[str, Any]]] | None = None,
    shift_widths: list[int] | None = None,
) -> tuple[list[list[Any]], dict[str, Any]]:
    """Generate deterministic test inputs with domain metadata (exhaustive vs sampled/limited)."""
    consts = sorted(set(constants or []))
    shift_w = sorted({s for s in (shift_widths or []) if 1 <= s < 64})
    str_consts = list(dict.fromkeys(str_constants or []))
    bytes_consts = [list(b) for b in (bytes_constants or [])]
    ctors_map = struct_ctors or {}
    size_consts = sorted({
        s
        for c in consts
        if 0 <= c <= _MAX_SIZE_FROM_CONST
        for s in (c - 1, c, c + 1)
        if 0 <= s <= _MAX_SIZE_FROM_CONST
    })

    def _resolve_known(ty: str, table: dict[str, Any]) -> str | None:
        if ty in table:
            return ty
        if "::" in ty and not ty.startswith(("std::", "core::", "alloc::")):
            short = ty.split("::")[-1]
            if short in table:
                return short
        return None

    def _finite_domain(ty: str, depth: int = 0) -> list[Any] | None:
        """Return every value in ty if it is finite and <= MAX_EXHAUSTIVE_CASES, else None."""
        if depth > 4:
            return None
        if ty == "()":
            return [None]
        if ty == "bool":
            return [False, True]
        if ty in ("u8", "i8"):
            lo, hi = _INT_BOUNDS[ty]
            return list(range(lo, hi + 1))
        opt_inner = parse_option_type(ty)
        if opt_inner is not None:
            inner = _finite_domain(opt_inner, depth + 1)
            if inner is None or 1 + len(inner) > MAX_EXHAUSTIVE_CASES:
                return None
            return [{"__option__": "None"}] + [{"__option__": "Some", "value": x, "ty": opt_inner} for x in inner]
        res_pair = parse_result_type(ty)
        if res_pair is not None:
            ok_ty, err_ty = res_pair
            ok_d = _finite_domain(ok_ty, depth + 1)
            err_d = _finite_domain(err_ty, depth + 1)
            if ok_d is None or err_d is None or len(ok_d) + len(err_d) > MAX_EXHAUSTIVE_CASES:
                return None
            return (
                [{"__result__": "Ok", "value": x, "ty": ok_ty} for x in ok_d]
                + [{"__result__": "Err", "value": x, "ty": err_ty} for x in err_d]
            )
        tup_elems = parse_tuple_type(ty)
        if tup_elems is not None:
            e_doms: list[list[Any]] = []
            for et in tup_elems:
                ed = _finite_domain(et, depth + 1)
                if ed is None:
                    return None
                e_doms.append(ed)
            if math.prod(len(d) for d in e_doms) > MAX_EXHAUSTIVE_CASES:
                return None
            return [
                {"__tuple__": [(val, et) for val, et in zip(combo, tup_elems)]}
                for combo in product(*e_doms)
            ]
        ekey = _resolve_known(ty, enums)
        if ekey is not None:
            e = enums[ekey]
            variants = e.get("variants", [])
            if not variants:
                return None
            out: list[Any] = []
            for v in variants:
                vkind = v.get("kind", "unit")
                vfields = v.get("fields", [])
                if not vfields:
                    out.append({"__enum__": ekey, "variant": v["name"]})
                else:
                    f_doms: list[list[Any]] = []
                    for f in vfields:
                        fd = _finite_domain(f["ty"], depth + 1)
                        if fd is None:
                            return None
                        f_doms.append(fd)
                    if math.prod(len(d) for d in f_doms) + len(out) > MAX_EXHAUSTIVE_CASES:
                        return None
                    for combo in product(*f_doms):
                        if vkind == "tuple":
                            out.append({
                                "__enum__": ekey,
                                "variant": v["name"],
                                "fields": [(val, f["ty"]) for val, f in zip(combo, vfields)],
                            })
                        elif vkind == "struct":
                            out.append({
                                "__enum__": ekey,
                                "variant": v["name"],
                                "named_fields": {
                                    f["name"]: (val, f["ty"]) for val, f in zip(combo, vfields)
                                },
                            })
                        else:
                            return None
            return out if len(out) <= MAX_EXHAUSTIVE_CASES else None
        skey = _resolve_known(ty, structs)
        if skey is not None:
            s = structs[skey]
            fields = s.get("fields", [])
            if any(not f.get("public") for f in fields) and skey in ctors_map:
                # Build ONLY through public constructors that preserve invariants.
                return None
            if not fields:
                return None
            f_doms = []
            for f in fields:
                fd = _finite_domain(f["ty"], depth + 1)
                if fd is None:
                    return None
                f_doms.append(fd)
            if math.prod(len(d) for d in f_doms) > MAX_EXHAUSTIVE_CASES:
                return None
            return [
                {"__struct__": skey, "fields": {f["name"]: (val, f["ty"]) for val, f in zip(combo, fields)}}
                for combo in product(*f_doms)
            ]
        return None

    # 1. Exhaustive enumeration for small finite domains.
    if not param_types:
        return [[]], {"exhaustive": True, "target": 1, "domain_size": 1}

    finite_doms = [_finite_domain(t) for t in param_types]
    if all(d is not None for d in finite_doms):
        total_size = math.prod(len(d) for d in finite_doms if d is not None)
        if total_size <= MAX_EXHAUSTIVE_CASES:
            rows = [list(combo) for combo in product(*(d for d in finite_doms if d is not None))]
            return rows, {"exhaustive": True, "target": total_size, "domain_size": total_size}

    # 2. Non-finite (or large finite) domain: boundaries + constant±1 sizes + seeded random.
    target = max(count, MIN_NONFINITE_CASES)
    rng = random.Random(f"tf-ir:{seed}:{','.join(param_types)}")

    def _boundaries(ty: str, depth: int = 0) -> list[Any]:
        if depth > 5:
            raise Problem(f"recursive type depth exceeded for case generation: {ty}")
        if ty == "bool":
            return [False, True]
        if ty in _INT_BOUNDS:
            lo, hi = _INT_BOUNDS[ty]
            eff_lo = max(lo, low)
            eff_hi = min(hi, high)
            if eff_lo > eff_hi:
                eff_lo, eff_hi = lo, hi
            base = [
                0, 1, -1, 2, -2, 7, -10, 15, 16, 31, 32, 42, 63, 64,
                100, -100, 127, -127, 128, -128, 255, 256,
                eff_lo, eff_lo + 1, eff_hi - 1, eff_hi,
            ]
            near_c = [v for c in consts for v in (c, c - 1, c + 1) if lo <= v <= hi]
            shift_b: list[int] = []
            for sw in shift_w:
                pv = 1 << sw
                for cand in (pv - 1, pv, pv + 1):
                    if lo <= cand <= hi:
                        shift_b.append(cand)
            in_range_base = [v for v in base if eff_lo <= v <= eff_hi]
            return _dedupe_vals(shift_b + near_c + in_range_base)
        if ty == "f64":
            base = [-1.5, -1.0, -0.5, -0.0, 0.0, 0.5, 1.0, 3.25, float(low), float(high)]
            near_c = [float(v) for c in consts for v in (c - 1, c, c + 1)]
            return _dedupe_vals(base + near_c)
        if ty in ("str", "String", "&str", "std::string::String", "alloc::string::String"):
            base = ["", "a", "ab", "hello", "café", "🦀", "\0", "a\0b", " \t\n", "x" * 31, "x" * 32, "x" * 33]
            near_str: list[str] = []
            for sv in str_consts:
                near_str.append(sv)
                if sv:
                    near_str.append(sv[:-1])
                    near_str.append(sv + "x")
            near_s = ["x" * s for s in size_consts]
            return _dedupe_vals(near_str + base + near_s)
        if ty == "&[u8]":
            base = [[], [0], [1], [65], [65, 65], [65, 65, 65], [65, 66, 67], [65, 0, 67], [255, 0, 128], [1, 2, 3, 4, 5]]
            near_s: list[list[int]] = []
            all_bconsts = list(bytes_consts)
            for sv in str_consts:
                if len(sv) <= 64:
                    all_bconsts.append(list(sv.encode("utf-8")))
            for bv in all_bconsts:
                near_s.append(bv)
                if bv:
                    near_s.append(bv[:-1])
                    near_s.append(bv[:-1] + [(bv[-1] ^ 1) & 0xFF])
                    near_s.append([(bv[0] ^ 1) & 0xFF] + bv[1:])
                    near_s.append(bv + [0])
            for c in consts:
                if 0 < c <= _MAX_BYTE_SLICE_CONST:
                    near_s.append([65] * (c - 1) + [0])
                    near_s.append([65] * c + [0])
                    near_s.append([65] * c)
            for s in size_consts:
                if s <= 128:
                    near_s.append([65] * s)
                    if s > 0:
                        near_s.append([65] * (s - 1) + [0])
            return _dedupe_vals(near_s + base)
        fm = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64); (\d+)\]", ty)
        if fm and int(fm.group(2)) <= 64:
            elem_ty, n = fm.group(1), int(fm.group(2))
            elo, ehi = _INT_BOUNDS[elem_ty]
            base = [
                [0] * n,
                [1] * n,
                [i % min(127, ehi) for i in range(n)],
                [ehi] * n if elem_ty == "u8" else [max(elo, -1)] * n,
                [(ehi if i % 2 == 0 else elo) for i in range(n)] if n > 0 else [],
            ]
            return _dedupe_vals(base)
        opt_inner = parse_option_type(ty)
        if opt_inner is not None:
            ep = _boundaries(opt_inner, depth + 1)
            return [{"__option__": "None"}] + [{"__option__": "Some", "value": x, "ty": opt_inner} for x in ep[:6]]
        res_pair = parse_result_type(ty)
        if res_pair is not None:
            ok_ty, err_ty = res_pair
            okp = _boundaries(ok_ty, depth + 1)
            errp = _boundaries(err_ty, depth + 1)
            return (
                [{"__result__": "Ok", "value": x, "ty": ok_ty} for x in okp[:4]]
                + [{"__result__": "Err", "value": x, "ty": err_ty} for x in errp[:4]]
            )
        vec_inner = parse_vec_type(ty)
        if vec_inner is not None:
            ep = _boundaries(vec_inner, depth + 1)
            base = [[], [ep[0]], [ep[0], ep[0]], [ep[i % len(ep)] for i in range(5)]]
            for s in size_consts:
                if s <= 64:
                    base.append([ep[i % len(ep)] for i in range(s)])
            return _dedupe_vals(base)
        slice_inner = parse_slice_type(ty)
        if slice_inner is not None:
            ep = _boundaries(slice_inner, depth + 1)
            base = [[], [ep[0]], [ep[0], ep[0]], [ep[i % len(ep)] for i in range(5)]]
            for s in size_consts:
                if s <= 64:
                    base.append([ep[i % len(ep)] for i in range(s)])
            return _dedupe_vals(base)
        map_pair = parse_map_type(ty)
        if map_pair is not None:
            k_ty, v_ty = map_pair
            kp = _boundaries(k_ty, depth + 1)
            vp = _boundaries(v_ty, depth + 1)
            base = [
                {"__map__": [], "kty": k_ty, "vty": v_ty},
                {"__map__": [(kp[0], vp[0])], "kty": k_ty, "vty": v_ty},
                {"__map__": [(kp[0], vp[0]), (kp[0], vp[1 % len(vp)])], "kty": k_ty, "vty": v_ty},
                {"__map__": [(kp[i % len(kp)], vp[i % len(vp)]) for i in range(min(4, len(kp)))], "kty": k_ty, "vty": v_ty},
            ]
            return _dedupe_vals(base)
        set_inner = parse_set_type(ty)
        if set_inner is not None:
            ep = _boundaries(set_inner, depth + 1)
            base = [
                {"__set__": [], "ty": set_inner},
                {"__set__": [ep[0]], "ty": set_inner},
                {"__set__": [ep[0], ep[0]], "ty": set_inner},
                {"__set__": ep[:min(4, len(ep))], "ty": set_inner},
            ]
            return _dedupe_vals(base)
        if ty == "()":
            return [None]
        tup_elems = parse_tuple_type(ty)
        if tup_elems is not None:
            e_pools = [_boundaries(et, depth + 1) for et in tup_elems]
            limit = min(12, max(len(p) for p in e_pools))
            return [
                {"__tuple__": [(p[idx % len(p)], et) for et, p in zip(tup_elems, e_pools)]}
                for idx in range(limit)
            ]
        ekey = _resolve_known(ty, enums)
        if ekey is not None:
            e = enums[ekey]
            variants = e.get("variants", [])
            if variants:
                out: list[Any] = []
                for v in variants:
                    vkind = v.get("kind", "unit")
                    vfields = v.get("fields", [])
                    if not vfields:
                        out.append({"__enum__": ekey, "variant": v["name"]})
                    elif vkind == "tuple":
                        f_pools = [_boundaries(f["ty"], depth + 1) for f in vfields]
                        limit = min(8, max(len(p) for p in f_pools))
                        for idx in range(limit):
                            out.append({
                                "__enum__": ekey,
                                "variant": v["name"],
                                "fields": [(p[idx % len(p)], f["ty"]) for f, p in zip(vfields, f_pools)],
                            })
                    elif vkind == "struct":
                        f_pools = [_boundaries(f["ty"], depth + 1) for f in vfields]
                        limit = min(8, max(len(p) for p in f_pools))
                        for idx in range(limit):
                            out.append({
                                "__enum__": ekey,
                                "variant": v["name"],
                                "named_fields": {
                                    f["name"]: (p[idx % len(p)], f["ty"]) for f, p in zip(vfields, f_pools)
                                },
                            })
                if out:
                    return _dedupe_vals(out)
        skey = _resolve_known(ty, structs)
        if skey is not None:
            s = structs[skey]
            fields = s.get("fields", [])
            if any(not f.get("public") for f in fields) and skey in ctors_map:
                out_ctors: list[Any] = []
                for ctor in ctors_map[skey]:
                    cparams = ctor.get("params", [])
                    if not cparams:
                        out_ctors.append({
                            "__ctor__": ctor["name"],
                            "struct": skey,
                            "args": [],
                            "arg_types": [],
                        })
                    else:
                        apools = [_boundaries(pt, depth + 1) for pt in cparams]
                        limit = min(32, max(len(p) for p in apools))
                        for idx in range(limit):
                            out_ctors.append({
                                "__ctor__": ctor["name"],
                                "struct": skey,
                                "args": [p[idx % len(p)] for p in apools],
                                "arg_types": list(cparams),
                                "orig_arg_types": list(ctor.get("orig_params") or cparams),
                            })
                if out_ctors:
                    return _dedupe_vals(out_ctors)
            if fields:
                f_pools = [_boundaries(f["ty"], depth + 1) for f in fields]
                limit = min(12, max(len(p) for p in f_pools))
                out = []
                for idx in range(limit):
                    fmap = {f["name"]: (p[idx % len(p)], f["ty"]) for f, p in zip(fields, f_pools)}
                    out.append({"__struct__": skey, "fields": fmap})
                return _dedupe_vals(out)
        raise Problem(f"unsupported parameter type for automatic case generation: {ty}")

    def _rand_len(cap: int = 32) -> int:
        if size_consts and rng.random() < 0.35:
            c = rng.choice(size_consts)
            if c <= cap:
                return c
        r = rng.random()
        if r < 0.1:
            return 0
        if r < 0.6:
            return rng.randint(1, min(8, cap))
        return rng.randint(1, cap)

    def _random_val(ty: str, depth: int = 0) -> Any:
        if depth > 5:
            raise Problem(f"recursive type depth exceeded for case generation: {ty}")
        if ty == "()":
            return None
        if ty == "bool":
            return rng.choice((False, True))
        if ty in _INT_BOUNDS:
            lo, hi = _INT_BOUNDS[ty]
            eff_lo = max(lo, low)
            eff_hi = min(hi, high)
            if eff_lo > eff_hi:
                eff_lo, eff_hi = lo, hi
            if consts and rng.random() < 0.25:
                c = rng.choice(consts)
                cand = c + rng.randint(-2, 2)
                if eff_lo <= cand <= eff_hi:
                    return cand
            return rng.randint(eff_lo, eff_hi)
        if ty == "f64":
            return rng.uniform(float(low), float(high))
        if ty in ("str", "String", "&str", "std::string::String", "alloc::string::String"):
            alphabet = "aAbBcC0123456789 _-\t\n\0é文🦀"
            return "".join(rng.choices(alphabet, k=_rand_len(48)))
        if ty == "&[u8]":
            n = _rand_len(64)
            return [rng.randint(0, 255) for _ in range(n)]
        fm = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64); (\d+)\]", ty)
        if fm and int(fm.group(2)) <= 64:
            elem_ty, n = fm.group(1), int(fm.group(2))
            elo, ehi = _INT_BOUNDS[elem_ty]
            return [rng.randint(elo, ehi) for _ in range(n)]
        opt_inner = parse_option_type(ty)
        if opt_inner is not None:
            if rng.random() < 0.25:
                return {"__option__": "None"}
            return {"__option__": "Some", "value": _random_val(opt_inner, depth + 1), "ty": opt_inner}
        res_pair = parse_result_type(ty)
        if res_pair is not None:
            ok_ty, err_ty = res_pair
            if rng.random() < 0.5:
                return {"__result__": "Ok", "value": _random_val(ok_ty, depth + 1), "ty": ok_ty}
            return {"__result__": "Err", "value": _random_val(err_ty, depth + 1), "ty": err_ty}
        vec_inner = parse_vec_type(ty)
        if vec_inner is not None:
            return [_random_val(vec_inner, depth + 1) for _ in range(_rand_len(24))]
        slice_inner = parse_slice_type(ty)
        if slice_inner is not None:
            return [_random_val(slice_inner, depth + 1) for _ in range(_rand_len(24))]
        map_pair = parse_map_type(ty)
        if map_pair is not None:
            k_ty, v_ty = map_pair
            entries = [(_random_val(k_ty, depth + 1), _random_val(v_ty, depth + 1)) for _ in range(_rand_len(8))]
            return {"__map__": entries, "kty": k_ty, "vty": v_ty}
        set_inner = parse_set_type(ty)
        if set_inner is not None:
            entries = [_random_val(set_inner, depth + 1) for _ in range(_rand_len(8))]
            return {"__set__": entries, "ty": set_inner}
        tup_elems = parse_tuple_type(ty)
        if tup_elems is not None:
            return {"__tuple__": [(_random_val(et, depth + 1), et) for et in tup_elems]}
        ekey = _resolve_known(ty, enums)
        if ekey is not None:
            e = enums[ekey]
            variants = e.get("variants", [])
            if variants:
                v = rng.choice(variants)
                vkind = v.get("kind", "unit")
                vfields = v.get("fields", [])
                if not vfields:
                    return {"__enum__": ekey, "variant": v["name"]}
                if vkind == "tuple":
                    return {
                        "__enum__": ekey,
                        "variant": v["name"],
                        "fields": [(_random_val(f["ty"], depth + 1), f["ty"]) for f in vfields],
                    }
                if vkind == "struct":
                    return {
                        "__enum__": ekey,
                        "variant": v["name"],
                        "named_fields": {
                            f["name"]: (_random_val(f["ty"], depth + 1), f["ty"]) for f in vfields
                        },
                    }
        skey = _resolve_known(ty, structs)
        if skey is not None:
            s = structs[skey]
            fields = s.get("fields", [])
            if any(not f.get("public") for f in fields) and skey in ctors_map:
                ctor = rng.choice(ctors_map[skey])
                cparams = ctor.get("params", [])
                return {
                    "__ctor__": ctor["name"],
                    "struct": skey,
                    "args": [_random_val(pt, depth + 1) for pt in cparams],
                    "arg_types": list(cparams),
                    "orig_arg_types": list(ctor.get("orig_params") or cparams),
                }
            if fields:
                return {
                    "__struct__": skey,
                    "fields": {f["name"]: (_random_val(f["ty"], depth + 1), f["ty"]) for f in fields},
                }
        raise Problem(f"unsupported parameter type for automatic case generation: {ty}")

    pools = [_boundaries(t) for t in param_types]
    rows: list[list[Any]] = []
    seen: set[str] = set()

    def _add(row: list[Any]) -> None:
        k = _row_key(row)
        if k not in seen:
            seen.add(k)
            rows.append(row)

    max_pool = max(len(p) for p in pools)
    for i in range(max_pool):
        _add([p[i % len(p)] for p in pools])

    max_attempts = max(target * 20, 500)
    attempts = 0
    while len(rows) < target and attempts < max_attempts:
        attempts += 1
        _add([_random_val(t) for t in param_types])

    return rows, {"exhaustive": False, "target": target, "domain_size": None}


def _generate_inputs_for_ir(
    param_types: list[str],
    structs: dict[str, Any],
    enums: dict[str, Any],
    count: int,
    seed: int,
    low: int,
    high: int,
) -> list[list[Any]]:
    """Generate deterministic test inputs from resolved rustc_driver parameter types."""
    rows, _ = generate_inputs_with_meta(param_types, structs, enums, count, seed, low, high)
    return rows


def record_rust_cases(
    source_path: Path,
    function_name: str,
    param_types: list[str],
    result_type: str,
    inputs: list[list[Any]],
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> list[PortCase]:
    """Compile and run the original Rust function inside --network=none container."""
    require(inputs, "at least one input row is required")
    rust_src = source_path.read_text(encoding="utf-8")
    edition = detect_rust_edition(source_path)
    lines = [
        "#![allow(dead_code)]",
        rust_src,
        "fn main() {",
    ]
    opt_inner = parse_option_type(result_type)
    fmt = "{:?}" if (result_type in ("bool", "str", "String", "()") or opt_inner is not None) else "{}"
    for row in inputs:
        require(len(row) == len(param_types),
                f"expected {len(param_types)} arguments, got {len(row)}")
        args = ", ".join(_rust_literal(v, t) for v, t in zip(row, param_types))
        call = _format_rust_call(function_name, [_rust_literal(v, t) for v, t in zip(row, param_types)], param_types, row)
        lines.append(f'    println!("{fmt}", {call});')
    lines.append("}")

    with TemporaryDirectory(prefix="tf-rust-oracle-") as tmp:
        root = Path(tmp)
        driver = root / "oracle.rs"
        driver.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = _run_in_sandbox(
            root,
            f"rustc --edition {edition} -C overflow-checks=yes oracle.rs -o oracle && ./oracle",
            image=image,
        )
        require(proc.returncode == 0,
                f"original Rust oracle failed in sandbox: {(proc.stdout + proc.stderr).strip()}")

    raw_lines = [ln.rstrip("\r\n") for ln in proc.stdout.splitlines() if ln.strip() != ""]
    require(len(raw_lines) == len(inputs),
            f"expected {len(inputs)} outputs from Rust oracle, got {len(raw_lines)}")
    recorded: list[PortCase] = []
    for row, out in zip(inputs, raw_lines):
        s = out.strip()
        if opt_inner is not None:
            if s == "None":
                val: Any = {"__option__": "None"}
            elif s.startswith("Some(") and s.endswith(")"):
                inner_s = s[5:-1].strip()
                if opt_inner == "bool":
                    ival: Any = inner_s == "true"
                elif opt_inner == "f64":
                    ival = float(inner_s)
                elif opt_inner in ("str", "String", "&str", "std::string::String", "alloc::string::String"):
                    ival = _parse_rust_debug_str(inner_s)
                elif opt_inner == "()":
                    ival = None
                else:
                    ival = int(inner_s)
                val = {"__option__": "Some", "value": ival, "ty": opt_inner}
            else:
                raise Problem(f"unexpected Option output from Rust oracle: {s}")
        elif result_type == "bool":
            val = s == "true"
        elif result_type == "f64":
            val = float(s)
        elif result_type in ("str", "String", "&str", "std::string::String", "alloc::string::String"):
            val = _parse_rust_debug_str(s)
        elif result_type == "()":
            val = None
        else:
            val = int(s)
        recorded.append(PortCase(args=list(row), expected=val))
    return recorded


def _verify_blood_package(
    pkg_dir: Path,
    symbol: str,
    param_types: list[str],
    result_type: str,
    cases: list[PortCase],
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    moved_params: list[bool] | None = None,
    mut_ref_params: list[bool] | None = None,
) -> tuple[bool, str]:
    """Run blood check + blood test inside --network=none container."""
    require(cases, "at least one test case is required")
    with TemporaryDirectory(prefix="tf-port-sandbox-") as tmp:
        work = Path(tmp) / "pkg"
        shutil.copytree(pkg_dir, work)
        blood_files = sorted(
            p for p in ((work / "src").glob("*.blood") if (work / "src").is_dir() else work.glob("*.blood"))
            if p.name != "package.blood"
        )
        require(blood_files, f"no .blood source found in {pkg_dir}")
        target_file = blood_files[0]
        base_code = target_file.read_text(encoding="utf-8")

        counter = [0]

        def _next_tmp(prefix: str) -> str:
            counter[0] += 1
            return f"_{prefix}{counter[0]}"

        def _emit_blood_asserts(expr: str, expected: Any, ty: str, indent: str = "    ") -> list[str]:
            if ty == "()":
                return []
            if isinstance(expected, dict) and "__option__" in expected:
                rv = _next_tmp("opt")
                if expected["__option__"] == "None":
                    return [
                        f"{indent}let {rv} = {expr}",
                        f"{indent}assert match {rv} {{ .None => true, .Some(_) => false, }}",
                    ]
                vv = _next_tmp("v")
                sub = _emit_blood_bool(vv, expected["value"], expected["ty"])
                return [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert match {rv} {{ .Some({vv}) => {sub}, .None => false, }}",
                ]
            if isinstance(expected, dict) and "__result__" in expected:
                rv = _next_tmp("res")
                if expected["__result__"] == "Ok":
                    vv = _next_tmp("ok")
                    sub = "true" if expected["ty"] == "()" else _emit_blood_bool(vv, expected["value"], expected["ty"])
                    return [
                        f"{indent}let {rv} = {expr}",
                        f"{indent}assert match {rv} {{ .Ok({vv}) => {sub}, .Err(_) => false, }}",
                    ]
                ev = _next_tmp("err")
                sub = "true" if expected["ty"] == "()" else _emit_blood_bool(ev, expected["value"], expected["ty"])
                return [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert match {rv} {{ .Err({ev}) => {sub}, .Ok(_) => false, }}",
                ]
            if isinstance(expected, dict) and "__map__" in expected:
                rv = _next_tmp("map")
                entries = expected["__map__"]
                out = [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert {rv}.len() == {len(entries)}u64",
                ]
                for k, v in entries:
                    k_lit = _blood_literal(k, expected["kty"])
                    mv = _next_tmp("mv")
                    sub = _emit_blood_bool(mv, v, expected["vty"])
                    out.append(f"{indent}assert match {rv}.lookup({k_lit}) {{ .Some({mv}) => {sub}, .None => false, }}")
                return out
            if isinstance(expected, dict) and "__set__" in expected:
                rv = _next_tmp("set")
                entries = expected["__set__"]
                out = [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert {rv}.len() == {len(entries)}u64",
                ]
                for x in entries:
                    x_lit = _blood_literal(x, expected["ty"])
                    out.append(f"{indent}assert {rv}.contains({x_lit})")
                return out
            if isinstance(expected, dict) and "__vec__" in expected:
                rv = _next_tmp("vec")
                items = expected["__vec__"]
                is_slice_ret = parse_slice_type(ty) is not None
                out = [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert {rv}.len() == {len(items)}u64",
                ]
                for i, x in enumerate(items):
                    if is_slice_ret:
                        out.append(f"{indent}assert {_emit_blood_bool(f'{rv}[{i}u64]', x, expected['ty'])}")
                    else:
                        ev = _next_tmp("ve")
                        sub = _emit_blood_bool(ev, x, expected["ty"])
                        out.append(f"{indent}assert match {rv}.get_cloned({i}u64) {{ .Some({ev}) => {sub}, .None => false, }}")
                return out
            if isinstance(expected, dict) and "__struct__" in expected:
                rv = _next_tmp("st")
                out = [f"{indent}let {rv} = {expr}"]
                for fname, (fval, fty) in expected["fields"].items():
                    bf = f"r#{fname}" if fname == "region" else fname
                    out.extend(_emit_blood_asserts(f"{rv}.{bf}", fval, fty, indent))
                return out
            if isinstance(expected, dict) and "__enum__" in expected:
                rv = _next_tmp("en")
                return [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert {_emit_blood_bool(rv, expected, ty)}",
                ]
            if isinstance(expected, dict) and "__tuple__" in expected:
                elems = expected["__tuple__"]
                vars_ = [_next_tmp("tp") for _ in elems]
                pat = f"({', '.join(vars_)},)" if len(vars_) == 1 else f"({', '.join(vars_)})"
                out = [f"{indent}let {pat} = {expr}"]
                for var, (eval_, ety) in zip(vars_, elems):
                    out.extend(_emit_blood_asserts(var, eval_, ety, indent))
                return out
            if ty == "f64":
                fv = float(expected)
                if math.isnan(fv):
                    rv = _next_tmp("f")
                    return [f"{indent}let {rv} = {expr}", f"{indent}assert {rv} != {rv}"]
                bits = struct.unpack("<Q", struct.pack("<d", fv))[0]
                return [f"{indent}assert ({expr}).to_bits() == {bits}u64"]
            return [f"{indent}assert {expr} == {_blood_literal(expected, ty)}"]

        def _emit_blood_bool(expr: str, expected: Any, ty: str) -> str:
            if ty == "()":
                return "true"
            if isinstance(expected, dict) and "__option__" in expected:
                if expected["__option__"] == "None":
                    return f"(match {expr} {{ .None => true, .Some(_) => false, }})"
                vv = _next_tmp("v")
                return f"(match {expr} {{ .Some({vv}) => {_emit_blood_bool(vv, expected['value'], expected['ty'])}, .None => false, }})"
            if isinstance(expected, dict) and "__result__" in expected:
                if expected["__result__"] == "Ok":
                    vv = _next_tmp("ok")
                    sub = "true" if expected["ty"] == "()" else _emit_blood_bool(vv, expected["value"], expected["ty"])
                    return f"(match {expr} {{ .Ok({vv}) => {sub}, .Err(_) => false, }})"
                ev = _next_tmp("err")
                sub = "true" if expected["ty"] == "()" else _emit_blood_bool(ev, expected["value"], expected["ty"])
                return f"(match {expr} {{ .Err({ev}) => {sub}, .Ok(_) => false, }})"
            if isinstance(expected, dict) and "__map__" in expected:
                entries = expected["__map__"]
                checks = [f"({expr}.len() == {len(entries)}u64)"]
                for k, v in entries:
                    k_lit = _blood_literal(k, expected["kty"])
                    mv = _next_tmp("mv")
                    sub = _emit_blood_bool(mv, v, expected["vty"])
                    checks.append(f"(match {expr}.lookup({k_lit}) {{ .Some({mv}) => {sub}, .None => false, }})")
                return "(" + " && ".join(checks) + ")"
            if isinstance(expected, dict) and "__set__" in expected:
                entries = expected["__set__"]
                checks = [f"({expr}.len() == {len(entries)}u64)"]
                for x in entries:
                    checks.append(f"{expr}.contains({_blood_literal(x, expected['ty'])})")
                return "(" + " && ".join(checks) + ")"
            if isinstance(expected, dict) and "__vec__" in expected:
                items = expected["__vec__"]
                is_slice_ret = parse_slice_type(ty) is not None
                checks = [f"({expr}.len() == {len(items)}u64)"]
                for i, x in enumerate(items):
                    if is_slice_ret:
                        checks.append(_emit_blood_bool(f"{expr}[{i}u64]", x, expected["ty"]))
                    else:
                        ev = _next_tmp("ve")
                        sub = _emit_blood_bool(ev, x, expected["ty"])
                        checks.append(f"(match {expr}.get_cloned({i}u64) {{ .Some({ev}) => {sub}, .None => false, }})")
                return "(" + " && ".join(checks) + ")"
            if isinstance(expected, dict) and "__struct__" in expected:
                checks = [
                    _emit_blood_bool(f"{expr}.{'r#' + fname if fname == 'region' else fname}", fval, fty)
                    for fname, (fval, fty) in expected["fields"].items()
                ]
                return "(" + " && ".join(checks) + ")" if checks else "true"
            if isinstance(expected, dict) and "__enum__" in expected:
                ename = expected["__enum__"]
                vname = expected["variant"]
                named = expected.get("named_fields")
                fields = expected.get("fields")
                if named is not None:
                    bmap = {k: _next_tmp("ef") for k in named}
                    pats = ", ".join(f"{k}: {bmap[k]}" for k in named)
                    checks = [_emit_blood_bool(bmap[k], v, t) for k, (v, t) in named.items()]
                    body = " && ".join(checks) if checks else "true"
                    return f"(match {expr} {{ {ename}.{vname} {{ {pats} }} => {body}, _ => false, }})"
                if fields:
                    binds = [_next_tmp("ef") for _ in fields]
                    checks = [_emit_blood_bool(b, v, t) for b, (v, t) in zip(binds, fields)]
                    body = " && ".join(checks) if checks else "true"
                    return f"(match {expr} {{ {ename}.{vname}({', '.join(binds)}) => {body}, _ => false, }})"
                return f"(match {expr} {{ {ename}.{vname} => true, _ => false, }})"
            if isinstance(expected, dict) and "__tuple__" in expected:
                elems = expected["__tuple__"]
                vars_ = [_next_tmp("tp") for _ in elems]
                pat = f"({', '.join(vars_)},)" if len(vars_) == 1 else f"({', '.join(vars_)})"
                checks = [_emit_blood_bool(var, eval_, ety) for var, (eval_, ety) in zip(vars_, elems)]
                body = " && ".join(checks) if checks else "true"
                return f"(match {expr} {{ {pat} => {body}, }})"
            if ty == "f64":
                fv = float(expected)
                if math.isnan(fv):
                    return f"({expr} != {expr})"
                bits = struct.unpack("<Q", struct.pack("<d", fv))[0]
                return f"(({expr}).to_bits() == {bits}u64)"
            return f"({expr} == {_blood_literal(expected, ty)})"

        chunk_size = 16
        test_blocks: list[str] = []
        for ci in range(0, len(cases), chunk_size):
            chunk = cases[ci:ci + chunk_size]
            assertions: list[str] = []
            for case in chunk:
                call_lits: list[str] = []
                pre_stmts: list[str] = []
                for v, t in zip(case.args, param_types):
                    if t == "&[u8]" and isinstance(v, list) and len(v) > 64:
                        bv = _next_tmp("bv")
                        pre_stmts.append(f"    let {bv} = {_blood_literal(v, t)}")
                        call_lits.append(f"{bv}.view_of()")
                    else:
                        call_lits.append(_blood_literal(v, t))
                assertions.extend(pre_stmts)
                if mut_ref_params and any(mut_ref_params):
                    arg_vars = [_next_tmp("ma") for _ in call_lits]
                    for av, alit, pty in zip(arg_vars, call_lits, param_types):
                        if alit == ".None" or alit.startswith(".Some(") or alit.startswith(".Ok(") or alit.startswith(".Err("):
                            assertions.append(f"    let {av}: {_blood_ty_name(pty)} = {alit}")
                        else:
                            assertions.append(f"    let {av} = {alit}")
                    call_args = [
                        (f"mut {av}" if i < len(mut_ref_params) and mut_ref_params[i] else (f"move {av}" if moved_params and i < len(moved_params) and moved_params[i] else av))
                        for i, av in enumerate(arg_vars)
                    ]
                    if "." in symbol and case.args and isinstance(case.args[0], dict) and not (moved_params and moved_params[0]):
                        ty_name, meth = symbol.split(".", 1)
                        a0_ty = case.args[0].get("__enum__") or case.args[0].get("__struct__") or case.args[0].get("struct")
                        if a0_ty == ty_name:
                            call = f"{arg_vars[0]}.{meth}({', '.join(call_args[1:])})"
                        else:
                            call = f"{symbol}({', '.join(call_args)})"
                    else:
                        call = f"{symbol}({', '.join(call_args)})"
                    exp = case.expected
                    ret_exp = exp["__ret__"] if isinstance(exp, dict) and "__ret__" in exp else exp
                    if result_type == "()":
                        assertions.append(f"    {call}")
                    else:
                        assertions.extend(_emit_blood_asserts(call, ret_exp, result_type))
                    if isinstance(exp, dict) and "__mut__" in exp:
                        for mi, mval in sorted(exp["__mut__"].items()):
                            assertions.extend(_emit_blood_asserts(arg_vars[int(mi)], mval, param_types[int(mi)]))
                else:
                    call = _format_blood_call(symbol, call_lits, case.args, moved_params=moved_params)
                    if result_type == "()":
                        assertions.append(f"    {call}")
                    else:
                        assertions.extend(_emit_blood_asserts(call, case.expected, result_type))
            tname = "rust_oracle_cases" if len(cases) <= chunk_size else f"rust_oracle_cases_{ci // chunk_size}"
            test_blocks.append(f'test "{tname}" {{\n' + "\n".join(assertions) + "\n}")

        test_code = base_code + "\n\n" + "\n\n".join(test_blocks) + "\n"
        target_file.write_text(test_code, encoding="utf-8")
        proc = _run_in_sandbox(work, "blood check && blood test", image=image)
        if proc.returncode != 0:
            diag = (proc.stdout + "\n" + proc.stderr).strip()[-1500:]
            return False, diag
    return True, ""


def _is_docker_error(exc: Problem) -> bool:
    msg = str(exc)
    return "Docker sandbox unavailable" in msg or "Docker sandbox image" in msg


def port_single_function(
    source_path: Path,
    out_dir: Path,
    function_name: str,
    *,
    inputs: list[list[Any]] | None = None,
    count: int = 64,
    seed: int = 42,
    low: int = -1000,
    high: int = 1000,
    image: str = DEFAULT_SANDBOX_IMAGE,
    candidate_override: str | None = None,
    allow_enums: bool = True,
    pre_ir: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Port one pure Rust function or method deterministically, record original Rust outputs, and verify in sandbox."""
    source_path = source_path.resolve()
    require(source_path.is_file(), f"source file not found: {source_path}")
    mkdir(out_dir)

    if "." in function_name:
        fn_info: dict[str, Any] | None = {"name": function_name, "reason": "method requires rustc_ir"}
        trans_dir = out_dir / "translated"
    else:
        trans_dir = out_dir / "translated"
        report = translate(source_path, trans_dir, functions=[function_name], languages={"rust"})
        fn_info = next(
            (fn for f in report.get("files", []) for fn in f.get("functions", []) if fn["name"] == function_name),
            None,
        )
    if fn_info is None:
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": f"function {function_name!r} not found in {source_path.name}",
            "not_covered": ["all inputs (function missing)"],
        }
        atomic(out_dir / "port_report.json", wire(result) + b"\n")
        return result

    if fn_info.get("reason") or not fn_info.get("symbol"):
        reason = fn_info.get("reason") or ""
        if any(w in reason for w in ("async", "unsafe", "extern")):
            result = {
                "function": function_name,
                "status": "blocked",
                "method": "translator",
                "reason": reason,
                "not_covered": ["deterministic translator blocked"],
            }
            atomic(out_dir / "port_report.json", wire(result) + b"\n")
            return result
        # Fall back to compiler-backed rustc_driver IR for structs / enums / match / slices / methods.
        try:
            ir = pre_ir if pre_ir is not None else extract_rust_ir(source_path, image=image)
            lowered = lower_rust_ir_to_blood(ir, allow_enums=allow_enums)
        except Problem as exc:
            if _is_docker_error(exc):
                raise
            lowered = {"functions": {}, "methods": {}, "blocked": [{"name": function_name, "reason": str(exc)}]}
        ir_fn = lowered["functions"].get(function_name) or lowered.get("methods", {}).get(function_name)
        if ir_fn is not None:
            ir_pkg = out_dir / "ir_port"
            mkdir(ir_pkg)
            atomic(ir_pkg / "package.blood",
                   b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
            atomic(ir_pkg / "port.blood", lowered["blood_code"].encode("utf-8"))
            param_types = ir_fn["params"]
            result_type = ir_fn["result"]
            try:
                if inputs is None:
                    ir_structs = {s["name"]: s for s in ir.get("structs", [])}
                    ir_enums = {e["name"]: e for e in ir.get("enums", [])}
                    inputs = _generate_inputs_for_ir(
                        param_types, ir_structs, ir_enums, count, seed, low, high,
                    )
                recorded = record_rust_cases(source_path, function_name, param_types, result_type, inputs, image=image)
            except Problem as exc:
                if _is_docker_error(exc):
                    raise
                result = {
                    "function": function_name,
                    "status": "blocked",
                    "method": "rustc_ir",
                    "reason": str(exc),
                    "not_covered": ["oracle compilation or input generation failed"],
                }
                atomic(out_dir / "port_report.json", wire(result) + b"\n")
                return result
            ok, diag = _verify_blood_package(
                ir_pkg, ir_fn["symbol"], param_types, result_type, recorded, image=image,
            )
            if ok:
                result = {
                    "function": function_name,
                    "status": "verified",
                    "method": "rustc_ir",
                    "symbol": ir_fn["symbol"],
                    "cases_passed": len(recorded),
                    "oracle": "rustc",
                    "structs": lowered["structs"],
                    "enums": lowered["enums"],
                    "package": str(ir_pkg),
                    "not_covered": [
                        f"inputs outside {len(recorded)} sampled edge and generated cases",
                        "side effects, concurrency, or callers outside this single-function slice",
                    ],
                }
            else:
                result = {
                    "function": function_name,
                    "status": "blocked",
                    "method": "rustc_ir",
                    "reason": f"failed sandbox verification against Rust oracle: {diag}",
                    "not_covered": ["failed sandbox verification"],
                }
            atomic(out_dir / "port_report.json", wire(result) + b"\n")
            return result

        ir_reason = next(
            (b["reason"] for b in lowered["blocked"] if b["name"] == function_name),
            fn_info.get("reason") or "unsupported by deterministic translator",
        )
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": ir_reason,
            "not_covered": ["deterministic translator blocked"],
        }
        atomic(out_dir / "port_report.json", wire(result) + b"\n")
        return result

    pkg_dir = trans_dir / "port"
    spec_path = trans_dir / "caller" / "spec.json"
    spec_fn = {}
    if spec_path.is_file():
        spec_fn = json.loads(spec_path.read_text(encoding="utf-8")).get("functions", {}).get(function_name, {})
    param_types = spec_fn.get("params") or fn_info.get("params") or []
    result_type = spec_fn.get("result") or fn_info.get("result") or ""
    if not param_types or not result_type:
        m = re.search(
            rf"\bfn\s+{re.escape(function_name)}\s*\(([^)]*)\)\s*->\s*(i32|u32|i64|u64|f64|bool)\b",
            source_path.read_text(encoding="utf-8"),
        )
        if m:
            raw_params = [p.strip() for p in m.group(1).split(",") if p.strip()]
            param_types = [p.split(":")[-1].strip() for p in raw_params]
            result_type = m.group(2)

    if inputs is None:
        batch, = generate_cases({function_name: {"params": param_types}}, count, seed, low, high)
        inputs = batch["inputs"]

    try:
        recorded = record_rust_cases(source_path, function_name, param_types, result_type, inputs, image=image)
    except Problem as exc:
        if _is_docker_error(exc):
            raise
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": str(exc),
            "not_covered": ["original Rust oracle failed to compile"],
        }
        atomic(out_dir / "port_report.json", wire(result) + b"\n")
        return result

    blood_files = sorted(p for p in pkg_dir.glob("*.blood") if p.name != "package.blood")
    if candidate_override is not None and blood_files:
        blood_files[0].write_text(candidate_override, encoding="utf-8")

    ok, diag = _verify_blood_package(
        pkg_dir, fn_info["symbol"], param_types, result_type, recorded, image=image,
    )
    if ok:
        result = {
            "function": function_name,
            "status": "verified",
            "method": "translator",
            "symbol": fn_info["symbol"],
            "cases_passed": len(recorded),
            "oracle": "rustc",
            "package": str(pkg_dir),
            "not_covered": [
                f"inputs outside {len(recorded)} sampled edge and generated cases",
                "side effects, concurrency, or callers outside this single-function slice",
            ],
        }
    else:
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": f"failed sandbox verification against Rust oracle: {diag}",
            "not_covered": ["failed sandbox verification"],
        }
    atomic(out_dir / "port_report.json", wire(result) + b"\n")
    return result
