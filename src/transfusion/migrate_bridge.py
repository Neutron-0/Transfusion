"""C ABI bridge planning & wrapper generation for `transfusion migrate`.

Interface:
- `parse_rust_params(params_str)` -> list of (name, rust_type) or None
- `c_abi_param_info(rust_ty)` -> param ABI descriptor dict or None
- `c_abi_ret_info(rust_ty)` -> return ABI descriptor dict or None
- `blood_sig_matches(blood_code, fn_name, expected_params)` -> (blood_fn, param_types, ret_type) or None
- `build_export_wrapper(...)` -> Blood `@export` wrapper source or None
- `build_rust_extern_decl(...)` -> Rust `extern "C"` declaration line
- `build_rust_call_body(...)` -> Rust call-site wrapper body checking `tfb_last_trap_code()`
"""
from __future__ import annotations

import re

# Safe C ABI scalar types (Rust name -> (Blood type, C/Rust extern type)).
SCALAR_MAP: dict[str, tuple[str, str]] = {
    "i8": ("i8", "i8"),
    "i16": ("i16", "i16"),
    "i32": ("i32", "i32"),
    "i64": ("i64", "i64"),
    "isize": ("i64", "i64"),
    "u8": ("u8", "u8"),
    "u16": ("u16", "u16"),
    "u32": ("u32", "u32"),
    "u64": ("u64", "u64"),
    "usize": ("u64", "u64"),
    "f32": ("f32", "f32"),
    "f64": ("f64", "f64"),
    "bool": ("u8", "u8"),
    "char": ("u32", "u32"),
}

UNIT_TYPES = {"()", ""}


def parse_rust_params(params_str: str) -> list[tuple[str, str]] | None:
    """Parse simple `name: Type, ...` parameter list (rejects self, generics, patterns)."""
    s = params_str.strip()
    if not s:
        return []
    out: list[tuple[str, str]] = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part or "self" in part.split(":", 1)[0].split():
            return None
        name, ty = part.split(":", 1)
        name = name.strip()
        if name.startswith("mut "):
            name = name[4:].strip()
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", name):
            return None
        ty = re.sub(r"\s+", " ", ty.strip())
        out.append((name, ty))
    return out


def c_abi_param_info(rust_ty: str) -> dict[str, str] | None:
    """Map a Rust parameter type to C ABI bridge info, or None if not safe."""
    t = re.sub(r"\s+", " ", rust_ty.strip())
    if t in SCALAR_MAP:
        b_ty, c_ty = SCALAR_MAP[t]
        return {"kind": "scalar", "rust_ty": t, "blood_ty": b_ty, "c_ty": c_ty}
    if t in ("&str", "&'static str"):
        return {"kind": "str", "rust_ty": t, "blood_ty": "[u8]", "c_ty": "*const u8, usize"}
    if t in ("&[u8]", "&'static [u8]"):
        return {"kind": "bytes", "rust_ty": t, "blood_ty": "[u8]", "c_ty": "*const u8, usize"}
    return None


def c_abi_ret_info(rust_ty: str) -> dict[str, str] | None:
    """Map a Rust return type to C ABI bridge info, or None if not safe."""
    t = re.sub(r"\s+", " ", rust_ty.strip())
    if t in UNIT_TYPES:
        return {"kind": "unit", "rust_ty": "()", "blood_ty": "", "c_ty": "()"}
    if t in SCALAR_MAP:
        b_ty, c_ty = SCALAR_MAP[t]
        return {"kind": "scalar", "rust_ty": t, "blood_ty": b_ty, "c_ty": c_ty}
    return None


def blood_sig_matches(blood_code: str, fn_name: str, expected_params: int) -> tuple[str, list[str], str] | None:
    """Find `pub fn [port_]<fn_name>(...)` in lowered Blood code and confirm no needs/fails."""
    for candidate_name in (f"port_{fn_name}", fn_name):
        pat = re.compile(
            r"(?m)^(?:pub\s+)?fn\s+"
            + re.escape(candidate_name)
            + r"\s*\(([^)]*)\)\s*(?:->\s*([^\s{]+))?\s*([^{]*)\{"
        )
        m = pat.search(blood_code)
        if not m:
            continue
        tail = m.group(3) or ""
        if "needs" in tail or "fails" in tail:
            return None
        raw_params = [p.strip() for p in m.group(1).split(",") if p.strip()]
        if len(raw_params) != expected_params:
            continue
        ptypes = []
        ok = True
        for rp in raw_params:
            if ":" not in rp:
                ok = False
                break
            ptypes.append(rp.split(":", 1)[1].strip())
        if not ok:
            continue
        ret_ty = (m.group(2) or "").strip()
        return candidate_name, ptypes, ret_ty
    return None


def build_export_wrapper(
    sym: str,
    blood_fn: str,
    params: list[tuple[str, dict[str, str]]],
    blood_ptypes: list[str],
    ret_info: dict[str, str],
    blood_ret: str,
) -> str | None:
    """Emit a Blood `@export` wrapper converting C ABI scalar/slice args cleanly."""
    sig_parts: list[str] = []
    call_args: list[str] = []
    pre_stmts: list[str] = []
    for idx, ((_pname, pinfo), b_orig_ty) in enumerate(zip(params, blood_ptypes)):
        arg_name = f"_p{idx}"
        if pinfo["kind"] == "scalar":
            sig_parts.append(f"{arg_name}: {pinfo['blood_ty']}")
            rt = pinfo["rust_ty"]
            if rt == "bool" and b_orig_ty == "bool":
                call_args.append(f"({arg_name} != 0)")
            elif rt == "char" and b_orig_ty == "char":
                return None
            elif rt in ("isize", "usize"):
                if b_orig_ty in ("i64", "u64", "isize", "usize"):
                    call_args.append(arg_name if b_orig_ty == pinfo["blood_ty"] else f"{arg_name}.to_{b_orig_ty}()")
                else:
                    return None
            elif b_orig_ty == pinfo["blood_ty"]:
                call_args.append(arg_name)
            else:
                return None
        elif pinfo["kind"] == "str":
            sig_parts.append(f"{arg_name}: [u8]")
            if b_orig_ty == "str":
                return None
            elif b_orig_ty == "[u8]":
                call_args.append(arg_name)
            else:
                return None
        elif pinfo["kind"] == "bytes":
            sig_parts.append(f"{arg_name}: [u8]")
            if b_orig_ty == "[u8]":
                call_args.append(arg_name)
            else:
                return None
        else:
            return None

    call_expr = f"{blood_fn}({', '.join(call_args)})"
    if ret_info["kind"] == "unit":
        if blood_ret != "":
            return None
        body = "\n".join(pre_stmts + [f"    {call_expr}"])
        return f'@export("{sym}")\npub fn {sym}({", ".join(sig_parts)}) {{\n{body}\n}}'

    ret_b = ret_info["blood_ty"]
    rt = ret_info["rust_ty"]
    if rt == "bool" and blood_ret == "bool":
        ret_expr = f"if {call_expr} {{ 1u8 }} else {{ 0u8 }}"
    elif rt == "char":
        return None
    elif rt in ("isize", "usize") and blood_ret in ("i64", "u64", "isize", "usize"):
        ret_expr = call_expr if blood_ret == ret_b else f"({call_expr}).to_{ret_b}()"
    elif blood_ret == ret_b:
        ret_expr = call_expr
    else:
        return None

    body = "\n".join(pre_stmts + [f"    return {ret_expr}"])
    return f'@export("{sym}")\npub fn {sym}({", ".join(sig_parts)}) -> {ret_b} {{\n{body}\n}}'


def build_rust_extern_decl(sym: str, params: list[tuple[str, dict[str, str]]], ret_info: dict[str, str]) -> str:
    ps = []
    for idx, (_pname, pinfo) in enumerate(params):
        if pinfo["kind"] == "scalar":
            ps.append(f"_p{idx}: {pinfo['c_ty']}")
        else:
            ps.append(f"_p{idx}_ptr: *const u8, _p{idx}_len: usize")
    ret_s = "" if ret_info["kind"] == "unit" else f" -> {ret_info['c_ty']}"
    return f"    fn {sym}({', '.join(ps)}){ret_s};"


def build_rust_call_body(sym: str, params: list[tuple[str, dict[str, str]]], ret_info: dict[str, str]) -> str:
    args = []
    for pname, pinfo in params:
        if pinfo["kind"] == "scalar":
            rt = pinfo["rust_ty"]
            if rt == "bool":
                args.append(f"if {pname} {{ 1u8 }} else {{ 0u8 }}")
            elif rt == "isize":
                args.append(f"{pname} as i64")
            elif rt == "usize":
                args.append(f"{pname} as u64")
            elif rt == "char":
                args.append(f"{pname} as u32")
            else:
                args.append(pname)
        elif pinfo["kind"] in ("str", "bytes"):
            args.append(f"{pname}.as_ptr(), {pname}.len()")
    call = f"{sym}({', '.join(args)})"
    if ret_info["kind"] == "unit":
        conv = "_r"
    else:
        rt = ret_info["rust_ty"]
        if rt == "bool":
            conv = "_r != 0"
        elif rt == "isize":
            conv = "_r as isize"
        elif rt == "usize":
            conv = "_r as usize"
        elif rt == "char":
            conv = 'char::from_u32(_r).expect("invalid char from Blood")'
        else:
            conv = "_r"
    return (
        "{\n"
        "    unsafe {\n"
        f"        let _r = {call};\n"
        "        let _tf_code = tfb_last_trap_code();\n"
        f'        if _tf_code != 0 {{ panic!("blood trap code={{}} in {sym}", _tf_code); }}\n'
        f"        {conv}\n"
        "    }\n"
        "}"
    )
