"""Rust format! template decoding and exact integer parse helper emission (split from rust_ir.py)."""
from __future__ import annotations

import json
from typing import Any

from .core import Problem
from .rust_ir_types import _INT_TYPES, parse_result_type

_STR_LIKE_TYPES = ("str", "String", "std::string::String", "alloc::string::String", "&str")
_PARSE_INT_ERR_TYPES = ("std::num::ParseIntError", "core::num::ParseIntError", "ParseIntError")
_PARSE_INT_BOUNDS: dict[str, tuple[bool, int, int, str]] = {
    "i8": (True, 127, 128, "(-127i8 - 1i8)"),
    "i16": (True, 32767, 32768, "(-32767i16 - 1i16)"),
    "i32": (True, 2147483647, 2147483648, "(-2147483647i32 - 1i32)"),
    "i64": (True, 9223372036854775807, 9223372036854775808, "(-9223372036854775807i64 - 1i64)"),
    "u8": (False, 255, 0, "0u8"),
    "u16": (False, 65535, 0, "0u16"),
    "u32": (False, 4294967295, 0, "0u32"),
    "u64": (False, 18446744073709551615, 0, "0u64"),
}

def _unwrap_empty_blocks(node: dict[str, Any]) -> dict[str, Any]:
    cur = node
    while cur.get("kind") == "block" and not cur.get("stmts") and cur.get("tail") is not None:
        cur = cur["tail"]
    return cur


def _parse_int_target(res_ty: str) -> str | None:
    rt = parse_result_type(res_ty)
    if not rt:
        return None
    ok_ty, err_ty = rt
    if err_ty.strip() not in _PARSE_INT_ERR_TYPES:
        return None
    norm = _norm_int_ty(ok_ty.strip())
    if norm in _PARSE_INT_BOUNDS:
        return norm
    return None


def _norm_int_ty(ty: str) -> str:
    if ty == "isize":
        return "i64"
    if ty == "usize":
        return "u64"
    return ty


def _decode_fmt_template(bs: list[int]) -> list[tuple[str, Any]] | None:
    """Strictly decode rustc Arguments::new bytecode template.

    Allows only:
    - 1 <= b < 0x80: literal UTF-8 piece of length b
    - 0xC0: next positional default {} (Display) argument
    - trailing 0x00 terminator
    Returns None for any format flag, width, precision, positional reorder, or long chunk.
    """
    if not isinstance(bs, list) or not bs or bs[-1] != 0:
        return None
    pieces: list[tuple[str, Any]] = []
    i = 0
    arg_idx = 0
    n = len(bs)
    while i < n:
        b = bs[i]
        if not isinstance(b, int) or b < 0 or b > 255:
            return None
        if b == 0:
            if i != n - 1:
                return None
            break
        if 1 <= b < 0x80:
            end = i + 1 + b
            if end >= n:
                return None
            try:
                text = bytes(bs[i + 1 : end]).decode("utf-8")
            except UnicodeDecodeError:
                return None
            pieces.append(("lit", text))
            i = end
        elif b == 0xC0:
            pieces.append(("arg", arg_idx))
            arg_idx += 1
            i += 1
        elif (
            b == 0xC3
            and i + 7 < n
            and bs[i + 1 : i + 7] == [0x20, 0x00, 0x00, 0x69, 0x02, 0x00]
        ):
            # Exact Rust core::fmt::rt encoding for zero-padded width-2 (`{:02x}` / `{:02X}`).
            pieces.append(("arg_02", arg_idx))
            arg_idx += 1
            i += 7
        else:
            return None
    return pieces


def _lower_fmt_format(
    arg_node: dict[str, Any],
    known_types: set[str],
    known_enums: dict[str, list[str]],
    fn_map: dict[str, str],
    allow_enums: bool,
    type_params: set[str] | None,
    moved_fn_params: dict[str, list[bool]] | None,
) -> str:
    from .rust_ir import _lower_expr
    node = _unwrap_empty_blocks(arg_node)
    if node.get("kind") == "call":
        callee = node.get("callee", {})
        cpath = callee.get("path", "") if callee.get("kind") == "path" else ""
        if cpath.endswith("::from_str") and "fmt::Arguments" in cpath and len(node.get("args", [])) == 1:
            lit = node["args"][0]
            if lit.get("kind") == "lit" and lit.get("ty") == "str":
                return json.dumps(lit["value"], ensure_ascii=False)
        raise Problem("unsupported format! Arguments::from_str call")
    if node.get("kind") != "block":
        raise Problem("unsupported format! expansion")
    stmts = node.get("stmts") or []
    tail = _unwrap_empty_blocks(node.get("tail") or {})
    if tail.get("kind") != "call":
        raise Problem("unsupported format! Arguments::new call")
    tcallee = tail.get("callee", {})
    tpath = tcallee.get("path", "") if tcallee.get("kind") == "path" else ""
    if "fmt::Arguments" not in tpath or not tpath.endswith("::new") or len(tail.get("args", [])) != 2:
        raise Problem("unsupported format! Arguments constructor")
    tpl_arg = tail["args"][0]
    if tpl_arg.get("kind") != "lit" or tpl_arg.get("ty") != "&[u8]":
        raise Problem("unsupported format! template")
    pieces = _decode_fmt_template(tpl_arg.get("value"))
    if pieces is None:
        raise Problem("unsupported format! specifier (only plain {} Display placeholders supported)")
    if len(stmts) != 2 or stmts[0].get("kind") != "let" or stmts[1].get("kind") != "let":
        raise Problem("unsupported format! argument bindings")
    tup_init = stmts[0].get("init") or {}
    arr_init = stmts[1].get("init") or {}
    if tup_init.get("kind") != "tuple" or arr_init.get("kind") != "array":
        raise Problem("unsupported format! argument tuple/array")
    tup_elems = tup_init.get("elems") or []
    arr_elems = arr_init.get("elems") or []
    if len(tup_elems) != len(arr_elems):
        raise Problem("unsupported format! argument count mismatch")
    n_placeholders = sum(1 for kind, _ in pieces if kind in ("arg", "arg_02"))
    if n_placeholders != len(tup_elems):
        raise Problem("unsupported format! placeholder count mismatch")
    piece_kinds = [kind for kind, _ in pieces if kind in ("arg", "arg_02")]
    # Every placeholder must use new_display (for {}) or new_lower_hex/new_upper_hex (for {:02x}/{:02X}).
    # Map each placeholder index to its tuple slot so Rust's evaluation order is preserved.
    arg_modes: list[str] = []
    arg_slots: list[int] = []
    for idx, ae in enumerate(arr_elems):
        if ae.get("kind") != "call":
            raise Problem("unsupported format! argument formatter")
        ac = ae.get("callee", {})
        ap = ac.get("path", "") if ac.get("kind") == "path" else ""
        if "fmt::rt::Argument" not in ap or len(ae.get("args", [])) != 1:
            raise Problem("unsupported format! specifier (only Display {} supported)")
        pk = piece_kinds[idx]
        if pk == "arg" and ap.endswith("::new_display"):
            arg_modes.append("display")
        elif pk == "arg" and ap.endswith("::new_debug"):
            arg_modes.append("debug")
        elif pk == "arg_02" and ap.endswith("::new_lower_hex"):
            arg_modes.append("hex_lower_02")
        elif pk == "arg_02" and ap.endswith("::new_upper_hex"):
            arg_modes.append("hex_upper_02")
        else:
            raise Problem("unsupported format! specifier (only Display {} supported)")
        af = ae["args"][0]
        if af.get("kind") != "field" or not str(af.get("field")).isdigit():
            raise Problem("unsupported format! positional argument reordering unsupported")
        slot = int(af["field"])
        if slot < 0 or slot >= len(tup_elems):
            raise Problem("unsupported format! argument slot out of range")
        arg_slots.append(slot)
    slot_modes: dict[int, str] = {}
    for ph_idx, slot in enumerate(arg_slots):
        m = arg_modes[ph_idx]
        if slot in slot_modes and slot_modes[slot] != m:
            raise Problem("unsupported format! conflicting formatters on same argument")
        slot_modes[slot] = m
    # Lower every argument once in left-to-right order.
    arg_lets: list[str] = []
    slot_exprs: dict[int, str] = {}
    for idx, te in enumerate(tup_elems):
        inner = te["expr"] if te.get("kind") == "addr_of" and not te.get("mut") else te
        inner_ty = _norm_int_ty(inner.get("ty", ""))
        lowered = _lower_expr(inner, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        mode = slot_modes.get(idx, "display")
        if mode in ("hex_lower_02", "hex_upper_02"):
            if inner_ty != "u8":
                raise Problem(f"unsupported format! hex specifier argument type {inner.get('ty', '')}")
            bty = "u8"
            helper = "_tf_hex_u8_lower" if mode == "hex_lower_02" else "_tf_hex_u8_upper"
            fmt_e = f"{helper}(_fmt_arg_{idx})"
        elif mode == "debug":
            if inner_ty in _STR_LIKE_TYPES:
                bty = "str"
                fmt_e = f"_tf_debug_str(_fmt_arg_{idx})"
            elif inner_ty == "char":
                bty = "u32"
                fmt_e = f"_tf_debug_char(_fmt_arg_{idx})"
            else:
                raise Problem(f"unsupported format! Debug argument type {inner.get('ty', '')}")
        elif inner_ty in _STR_LIKE_TYPES:
            bty = "str"
            fmt_e = f"_fmt_arg_{idx}"
        elif inner_ty in _INT_TYPES:
            bty = inner_ty
            fmt_e = f"std.text.show(_fmt_arg_{idx})"
        elif inner_ty == "bool":
            bty = "bool"
            fmt_e = f"std.text.show(_fmt_arg_{idx})"
        else:
            raise Problem(f"unsupported format! Display argument type {inner.get('ty', '')}")
        arg_lets.append(f"    let _fmt_arg_{idx}: {bty} = {lowered}")
        slot_exprs[idx] = fmt_e
    arg_exprs = [slot_exprs[arg_slots[ph_idx]] for ph_idx in range(len(arg_slots))]
    lines = ["{"] + arg_lets + ['    let _fmt_out: str = ""']
    for kind, val in pieces:
        if kind == "lit":
            if val:
                lines.append(f"    _fmt_out.push({json.dumps(val, ensure_ascii=False)})")
        else:
            lines.append(f"    _fmt_out.push({arg_exprs[val]})")
    lines.append("    _fmt_out")
    lines.append("}")
    return "\n".join(lines)


def _blood_parse_int_helper(blood_ty: str) -> str:
    signed, max_pos, max_neg, min_lit = _PARSE_INT_BOUNDS[blood_ty]
    if signed:
        return (
            f"priv fn _parse_{blood_ty}(s: str) -> Result<{blood_ty}, str> {{\n"
            "    let b = std.bytes.of_str(s)\n"
            "    let n: u64 = b.len()\n"
            "    if n == 0u64 { return .Err(\"empty\") }\n"
            "    let i: u64 = 0u64\n"
            "    let neg: bool = false\n"
            "    if b[0u64] == 43u8 {\n"
            "        i = 1u64\n"
            "    } else if b[0u64] == 45u8 {\n"
            "        neg = true\n"
            "        i = 1u64\n"
            "    }\n"
            "    if i == n { return .Err(\"invalid\") }\n"
            f"    let limit: u64 = if neg {{ {max_neg}u64 }} else {{ {max_pos}u64 }}\n"
            "    let acc: u64 = 0u64\n"
            "    while i < n {\n"
            "        let ch: u8 = b[i]\n"
            "        if ch < 48u8 || ch > 57u8 { return .Err(\"invalid\") }\n"
            "        let d: u64 = (ch - 48u8).to_u64()\n"
            "        if acc > (limit - d) / 10u64 {\n"
            "            if neg { return .Err(\"neg_overflow\") } else { return .Err(\"pos_overflow\") }\n"
            "        }\n"
            "        acc = acc * 10u64 + d\n"
            "        i = i + 1u64\n"
            "    }\n"
            f"    if neg && acc == {max_neg}u64 {{ return .Ok({min_lit}) }}\n"
            f"    if neg {{ return .Ok(-(acc.to_{blood_ty}())) }}\n"
            f"    .Ok(acc.to_{blood_ty}())\n"
            "}\n\n"
        )
    return (
        f"priv fn _parse_{blood_ty}(s: str) -> Result<{blood_ty}, str> {{\n"
        "    let b = std.bytes.of_str(s)\n"
        "    let n: u64 = b.len()\n"
        "    if n == 0u64 { return .Err(\"empty\") }\n"
        "    let i: u64 = 0u64\n"
        "    if b[0u64] == 43u8 { i = 1u64 }\n"
        "    if i == n { return .Err(\"invalid\") }\n"
        f"    let limit: u64 = {max_pos}u64\n"
        "    let acc: u64 = 0u64\n"
        "    while i < n {\n"
        "        let ch: u8 = b[i]\n"
        "        if ch < 48u8 || ch > 57u8 { return .Err(\"invalid\") }\n"
        "        let d: u64 = (ch - 48u8).to_u64()\n"
        "        if acc > (limit - d) / 10u64 {\n"
        "            return .Err(\"pos_overflow\")\n"
        "        }\n"
        "        acc = acc * 10u64 + d\n"
        "        i = i + 1u64\n"
        "    }\n"
        f"    .Ok({'acc' if blood_ty == 'u64' else f'acc.to_{blood_ty}()'})\n"
        "}\n\n"
    )
