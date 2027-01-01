"""Compiler-backed Rust IR extraction (rustc_driver) and Blood lowering."""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
from typing import Any

from .core import Problem, require

DEFAULT_SANDBOX_IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or "tf-sandbox:latest"
_THREAD_CTX = threading.local()
RUSTC_IR_RS = Path(__file__).resolve().parent / "rustc_ir.rs"
RUSTC_COUNT_RS = Path(__file__).resolve().parent / "rustc_count.rs"
_SCALARS = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "f64", "bool", "str", "&[u8]"}
_INT_TYPES = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"}
_BIN_OPS = {"+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "&&", "||", "&", "|", "^", "<<", ">>"}


def detect_rust_edition(source_path: Path) -> str:
    """Detect Rust edition from nearest Cargo.toml, defaulting to 2021."""
    import re
    cur = source_path.resolve().parent
    for _ in range(6):
        manifest = cur / "Cargo.toml"
        if manifest.is_file():
            m = re.search(r'(?m)^\s*edition\s*=\s*"(2015|2018|2021|2024)"',
                          manifest.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1)
        if cur.parent == cur:
            break
        cur = cur.parent
    return "2021"


def _run_sandbox(work: Path, cmd: str, image: str = DEFAULT_SANDBOX_IMAGE, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            ["docker", "run", "--rm", "--network=none", "-v", f"{work.resolve()}:/work", "-w", "/work", image,
             "sh", "-c", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem(f"Docker sandbox unavailable: {exc}") from exc
    return proc


def count_crate_functions(crate_root: Path, *, image: str = DEFAULT_SANDBOX_IMAGE) -> dict[str, Any]:
    """Count and discover Rust functions via rustc_parse AST visitor inside --network=none sandbox."""
    crate_root = crate_root.resolve()
    require(crate_root.is_dir(), f"crate root not found: {crate_root}")
    rs_files = sorted(
        p for p in crate_root.rglob("*.rs")
        if "target" not in p.parts
    )
    if not rs_files:
        return {"prod_fns": 0, "test_fns": 0, "parse_errors": [], "functions": []}
    with TemporaryDirectory(prefix="tf-rustc-count-") as tmp:
        work = Path(tmp)
        shutil.copyfile(RUSTC_COUNT_RS, work / "rustc_count.rs")
        rel_paths = ["/crate/" + p.relative_to(crate_root).as_posix() for p in rs_files]
        (work / "files.txt").write_text("\n".join(rel_paths) + "\n", encoding="utf-8")
        try:
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{work.resolve()}:/work",
                    "-v", f"{crate_root}:/crate:ro",
                    "-w", "/work", image, "sh", "-c",
                    'SYSROOT=$(rustc --print sysroot) && rustc rustc_count.rs -o rustc_count && '
                    'LD_LIBRARY_PATH="$SYSROOT/lib" ./rustc_count @/work/files.txt',
                ],
                capture_output=True, text=True, timeout=180,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise Problem(f"Docker sandbox unavailable: {exc}") from exc
        require(proc.returncode == 0,
                f"rustc_count failed in sandbox: {(proc.stdout + proc.stderr).strip()}")
        for line in reversed(proc.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                data = json.loads(line)
                for fn in data.get("functions", []):
                    f = fn.get("file", "")
                    if f.startswith("/crate/"):
                        fn["file"] = f[len("/crate/"):]
                return data
        raise Problem("rustc_count produced no JSON output")


def extract_rust_ir(source_path: Path, *, image: str = DEFAULT_SANDBOX_IMAGE, edition: str | None = None) -> dict[str, Any]:
    """Run rustc_ir inside --network=none container to extract type-checked HIR JSON."""
    source_path = source_path.resolve()
    require(source_path.is_file(), f"source file not found: {source_path}")
    ed = edition or detect_rust_edition(source_path)
    with TemporaryDirectory(prefix="tf-rustc-ir-") as tmp:
        work = Path(tmp)
        shutil.copyfile(RUSTC_IR_RS, work / "rustc_ir.rs")
        shutil.copyfile(source_path, work / "input.rs")
        proc = _run_sandbox(
            work,
            f'SYSROOT=$(rustc --print sysroot) && rustc rustc_ir.rs -o rustc_ir && '
            f'LD_LIBRARY_PATH="$SYSROOT/lib" ./rustc_ir input.rs --crate-type lib --edition {ed}',
            image=image,
        )
        require(proc.returncode == 0,
                f"rustc_ir failed in sandbox: {(proc.stdout + proc.stderr).strip()}")
        for line in reversed(proc.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                return json.loads(line)
        raise Problem("rustc_ir produced no JSON output")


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


def _mentions_any_type_param(ty: str, tparams: set[str]) -> bool:
    if not tparams:
        return False
    if ty in tparams:
        return True
    tup_elems = parse_tuple_type(ty)
    if tup_elems is not None:
        return any(_mentions_any_type_param(et, tparams) for et in tup_elems)
    opt_inner = parse_option_type(ty)
    if opt_inner is not None:
        return _mentions_any_type_param(opt_inner, tparams)
    res_pair = parse_result_type(ty)
    if res_pair is not None:
        return _mentions_any_type_param(res_pair[0], tparams) or _mentions_any_type_param(res_pair[1], tparams)
    vec_inner = parse_vec_type(ty)
    if vec_inner is not None:
        return _mentions_any_type_param(vec_inner, tparams)
    slice_inner = parse_slice_type(ty)
    if slice_inner is not None:
        return _mentions_any_type_param(slice_inner, tparams)
    map_pair = parse_map_type(ty)
    if map_pair is not None:
        return _mentions_any_type_param(map_pair[0], tparams) or _mentions_any_type_param(map_pair[1], tparams)
    set_inner = parse_set_type(ty)
    if set_inner is not None:
        return _mentions_any_type_param(set_inner, tparams)
    gen = _parse_generic_app(ty)
    if gen is not None:
        return any(_mentions_any_type_param(a, tparams) for a in gen[1])
    return False


def _pat_bindings(pat: dict[str, Any]) -> set[str]:
    kind = pat.get("kind")
    if kind == "bind":
        return {pat["name"]}
    out: set[str] = set()
    for p in pat.get("pats", []):
        out |= _pat_bindings(p)
    for f in pat.get("fields", []):
        out |= _pat_bindings(f.get("pat", {}))
    return out


def _root_local(node: dict[str, Any]) -> str | None:
    while node.get("kind") in ("field", "addr_of"):
        if node["kind"] == "addr_of" and node.get("mut"):
            return None
        node = node["base"] if node["kind"] == "field" else node["expr"]
    if node.get("kind") == "local":
        return "me" if node["name"] == "self" else node["name"]
    return None


def _collect_moved_locals(node: dict[str, Any] | None, *, in_move_pos: bool) -> set[str]:
    """Conservatively identify local bindings whose value is moved into a return/container/call."""
    if not isinstance(node, dict):
        return set()
    kind = node.get("kind")
    moved: set[str] = set()
    if kind == "local":
        if in_move_pos:
            moved.add("me" if node["name"] == "self" else node["name"])
        return moved
    if kind == "field":
        if in_move_pos:
            root = _root_local(node)
            if root is not None:
                moved.add(root)
        moved |= _collect_moved_locals(node.get("base"), in_move_pos=False)
        return moved
    if kind == "addr_of":
        return _collect_moved_locals(node.get("expr"), in_move_pos=in_move_pos)
    if kind == "if":
        moved |= _collect_moved_locals(node.get("cond"), in_move_pos=False)
        moved |= _collect_moved_locals(node.get("then"), in_move_pos=in_move_pos)
        moved |= _collect_moved_locals(node.get("else"), in_move_pos=in_move_pos)
        return moved
    if kind == "return":
        moved |= _collect_moved_locals(node.get("expr"), in_move_pos=True)
        return moved
    if kind == "block":
        let_deps: list[tuple[str, dict[str, Any]]] = []
        for st in node.get("stmts", []):
            if st.get("kind") == "let":
                init = st.get("init")
                moved |= _collect_moved_locals(init, in_move_pos=False)
                if isinstance(init, dict):
                    let_deps.append((st["name"], init))
            elif st.get("kind") == "expr_stmt":
                moved |= _collect_moved_locals(st.get("expr"), in_move_pos=False)
        moved |= _collect_moved_locals(node.get("tail"), in_move_pos=in_move_pos)
        changed = True
        while changed:
            changed = False
            for name, init in let_deps:
                if name in moved:
                    new_m = _collect_moved_locals(init, in_move_pos=True) - moved
                    if new_m:
                        moved |= new_m
                        changed = True
        return moved
    if kind == "struct_lit":
        for f in node.get("fields", []):
            moved |= _collect_moved_locals(f.get("expr"), in_move_pos=True)
        return moved
    if kind == "call":
        callee = node.get("callee", {})
        is_ctor = callee.get("kind") == "ctor" or (
            callee.get("kind") == "path" and _builtin_opt_res_ctor(callee.get("path", "")) is not None
        )
        moved |= _collect_moved_locals(callee, in_move_pos=False)
        for a in node.get("args", []):
            moved |= _collect_moved_locals(a, in_move_pos=True if is_ctor or in_move_pos else True)
        return moved
    if kind == "match":
        scrut = node.get("scrut")
        scrut_moved = False
        for arm in node.get("arms", []):
            arm_moved = _collect_moved_locals(arm.get("body"), in_move_pos=in_move_pos)
            binds = _pat_bindings(arm.get("pat", {}))
            if binds & arm_moved:
                scrut_moved = True
            moved |= (arm_moved - binds)
        moved |= _collect_moved_locals(scrut, in_move_pos=scrut_moved)
        return moved
    if kind == "try_op":
        moved |= _collect_moved_locals(node.get("expr"), in_move_pos=in_move_pos)
        return moved
    if kind == "closure":
        binds = set(node.get("params", []))
        moved |= _collect_moved_locals(node.get("body"), in_move_pos=True) - binds
        return moved
    if kind == "method_call":
        meth = node.get("method", "")
        if meth in ("len", "is_empty", "contains", "contains_key", "first", "last", "get"):
            moved |= _collect_moved_locals(node.get("recv"), in_move_pos=False)
            for a in node.get("args", []):
                moved |= _collect_moved_locals(a, in_move_pos=False)
        else:
            moved |= _collect_moved_locals(node.get("recv"), in_move_pos=True)
            for a in node.get("args", []):
                moved |= _collect_moved_locals(a, in_move_pos=True)
        return moved
    if kind in ("bin",):
        moved |= _collect_moved_locals(node.get("left"), in_move_pos=False)
        moved |= _collect_moved_locals(node.get("right"), in_move_pos=False)
        return moved
    if kind in ("unary", "cast"):
        moved |= _collect_moved_locals(node.get("expr"), in_move_pos=False)
        return moved
    if kind == "index":
        moved |= _collect_moved_locals(node.get("base"), in_move_pos=False)
        moved |= _collect_moved_locals(node.get("idx"), in_move_pos=False)
        return moved
    if kind in ("assign", "assign_op"):
        moved |= _collect_moved_locals(node.get("lhs"), in_move_pos=False)
        moved |= _collect_moved_locals(node.get("rhs"), in_move_pos=True)
        return moved
    if kind == "loop":
        moved |= _collect_moved_locals(node.get("body"), in_move_pos=False)
        return moved
    return moved


def _is_non_copy_blood_ty(ty: str, non_copy_structs: set[str], non_copy_enums: set[str]) -> bool:
    t = ty.strip()
    if t in ("str", "String", "std::string::String", "alloc::string::String"):
        return True
    if t in non_copy_structs or t in non_copy_enums:
        return True
    if parse_vec_type(t) is not None or parse_map_type(t) is not None or parse_set_type(t) is not None:
        return True
    opt = parse_option_type(t)
    if opt is not None:
        return _is_non_copy_blood_ty(opt, non_copy_structs, non_copy_enums)
    res = parse_result_type(t)
    if res is not None:
        return _is_non_copy_blood_ty(res[0], non_copy_structs, non_copy_enums) or _is_non_copy_blood_ty(res[1], non_copy_structs, non_copy_enums)
    tup = parse_tuple_type(t)
    if tup is not None:
        return any(_is_non_copy_blood_ty(e, non_copy_structs, non_copy_enums) for e in tup)
    return False


def _extract_monomorph_params(raw_tps: Any) -> tuple[dict[str, tuple[str, str]], list[Any]]:
    """Split type params into ({name: (blood_ty, rust_orig_ty)}, remaining_type_params)."""
    mono: dict[str, tuple[str, str]] = {}
    rem: list[Any] = []
    for tp in raw_tps or []:
        if isinstance(tp, dict) and tp.get("bounds") == ["Into:str"]:
            mono[tp["name"]] = ("str", "&str")
        elif isinstance(tp, dict) and tp.get("bounds") == ["AsRef:[u8]"]:
            mono[tp["name"]] = ("&[u8]", "&[u8]")
        else:
            rem.append(tp)
    return mono, rem


def _check_ty(
    ty: str,
    known_types: set[str],
    *,
    allow_string: bool = True,
    type_params: frozenset[str] | set[str] = frozenset(),
) -> str:
    t = ty.strip()
    if t in ("String", "std::string::String", "alloc::string::String") and allow_string:
        return "str"
    if t in ("&str", "&'static str") or (t.startswith("&'") and t.endswith(" str")):
        return "str"
    if t in ("std::cmp::Ordering", "core::cmp::Ordering", "Ordering"):
        return "Ordering"
    if t == "char":
        return "u32"
    if t == "usize":
        return "u64"
    if t == "isize":
        return "i64"
    if t in type_params:
        return t
    if t in _SCALARS or t in known_types or t == "()":
        return t
    arr = _is_fixed_array(t)
    if arr is not None:
        elem_t, arr_n = arr
        norm_e = _normalize_inner_ty(elem_t)
        return f"[{norm_e}; {arr_n}]"
    if "::" in t:
        short = t.split("::")[-1]
        if short in known_types:
            return short
    box_inner = parse_box_type(t)
    if box_inner is not None:
        inner_checked = _check_ty(_normalize_inner_ty(box_inner), known_types, allow_string=allow_string, type_params=type_params)
        return f"Box<{inner_checked}>"
    ty = t
    tup_elems = parse_tuple_type(ty)
    if tup_elems is not None:
        checked = [_check_ty(et, known_types, allow_string=allow_string, type_params=type_params) for et in tup_elems]
        return f"({checked[0]},)" if len(checked) == 1 else f"({', '.join(checked)})"
    opt_inner = parse_option_type(ty)
    if opt_inner is not None:
        norm_opt = _normalize_inner_ty(opt_inner)
        if norm_opt.startswith("&") and not norm_opt.startswith("&mut "):
            deref = _normalize_inner_ty(norm_opt[1:].strip())
            if deref in known_types or deref in _SCALARS or _is_fixed_array(deref) is not None or deref in type_params:
                norm_opt = deref
            elif "::" in deref and deref.split("::")[-1] in known_types:
                norm_opt = deref.split("::")[-1]
        inner_checked = _check_ty(norm_opt, known_types, allow_string=allow_string, type_params=type_params)
        return f"Option<{inner_checked}>"
    res_pair = parse_result_type(ty)
    if res_pair is not None:
        ok_ty, err_ty = res_pair
        ok_checked = _check_ty(_normalize_inner_ty(ok_ty), known_types, allow_string=allow_string, type_params=type_params)
        err_checked = _check_ty(_normalize_inner_ty(err_ty), known_types, allow_string=allow_string, type_params=type_params)
        return f"Result<{ok_checked}, {err_checked}>"
    vec_inner = parse_vec_type(ty)
    if vec_inner is not None:
        inner_checked = _check_ty(_normalize_inner_ty(vec_inner), known_types, allow_string=allow_string, type_params=type_params)
        return f"Vec<{inner_checked}>"
    slice_inner = parse_slice_type(ty)
    if slice_inner is not None:
        inner_checked = _check_ty(_normalize_inner_ty(slice_inner), known_types, allow_string=allow_string, type_params=type_params)
        return f"[{inner_checked}]"
    map_pair = parse_map_type(ty)
    if map_pair is not None:
        k_ty = _check_ty(_normalize_inner_ty(map_pair[0]), known_types, allow_string=allow_string, type_params=type_params)
        v_ty = _check_ty(_normalize_inner_ty(map_pair[1]), known_types, allow_string=allow_string, type_params=type_params)
        return f"Map<{k_ty}, {v_ty}>"
    set_inner = parse_set_type(ty)
    if set_inner is not None:
        inner_checked = _check_ty(_normalize_inner_ty(set_inner), known_types, allow_string=allow_string, type_params=type_params)
        return f"Set<{inner_checked}>"
    gen = _parse_generic_app(ty)
    if gen is not None:
        base, args = gen
        short_base = base.split("::")[-1]
        if short_base in known_types:
            checked_args = [
                _check_ty(_normalize_inner_ty(a), known_types, allow_string=allow_string, type_params=type_params)
                for a in args
            ]
            return f"{short_base}<{', '.join(checked_args)}>"
    raise Problem(f"unsupported Rust type {ty}")


def _lower_pat(pat: dict[str, Any], known_enums: dict[str, dict[str, Any]], known_structs: set[str] | None = None) -> str:
    kind = pat["kind"]
    if kind == "bind":
        return pat["name"]
    if kind == "wild":
        return "_"
    if kind == "tuple":
        inner = ", ".join(_lower_pat(p, known_enums, known_structs) for p in pat.get("pats", []))
        return f"({inner},)" if len(pat.get("pats", [])) == 1 else f"({inner})"
    if kind == "lit":
        ty = pat["ty"]
        val = pat["value"]
        if ty in _INT_TYPES:
            return f"{val}{ty}"
        if ty == "char":
            return f"{int(val)}u32"
        if ty == "bool":
            return val
        if ty == "str":
            return json.dumps(val, ensure_ascii=False)
        raise Problem(f"unsupported literal pattern type {ty}")
    if kind == "path":
        raw_p = pat["path"]
        builtin = _builtin_opt_res_ctor(raw_p)
        if builtin is not None:
            return builtin
        p = raw_p.replace("::", ".")
        parts = p.split(".")
        if len(parts) >= 2 and parts[-2] in known_enums:
            return f"{parts[-2]}.{parts[-1]}"
        if parts[0] in known_enums:
            return p
        raise Problem(f"unsupported pattern path {p}")
    if kind == "tuple_struct":
        # Path is like `mod::Shape::Circle` -> `Shape.Circle`, `Option::Some` -> `.Some`, or tuple struct `FnvHasher(x)` -> `FnvHasher { f0: x }`
        raw_p = pat["path"]
        builtin = _builtin_opt_res_ctor(raw_p)
        if builtin is not None:
            inner = ", ".join(_lower_pat(p, known_enums, known_structs) for p in pat["pats"])
            return f"{builtin}({inner})"
        parts = raw_p.replace("::", ".").split(".")
        short_last = parts[-1]
        if known_structs is not None and short_last in known_structs and short_last not in known_enums:
            fs = ", ".join(f"f{i}: {_lower_pat(p, known_enums, known_structs)}" for i, p in enumerate(pat["pats"]))
            return f"{short_last} {{ {fs} }}"
        enum_name = parts[-2] if len(parts) >= 2 else parts[0]
        if enum_name not in known_enums:
            raise Problem(f"unsupported pattern enum {enum_name}")
        inner = ", ".join(_lower_pat(p, known_enums, known_structs) for p in pat["pats"])
        return f"{enum_name}.{parts[-1]}({inner})"
    if kind == "struct":
        parts = pat["path"].replace("::", ".").split(".")
        short_last = parts[-1]
        if known_structs is not None and short_last in known_structs and short_last not in known_enums:
            fs = ", ".join(f"{f['name']}: {_lower_pat(f['pat'], known_enums, known_structs)}" for f in pat["fields"])
            return f"{short_last} {{ {fs} }}"
        enum_name = parts[-2] if len(parts) >= 2 else parts[0]
        if enum_name not in known_enums:
            raise Problem(f"unsupported pattern struct/enum {enum_name}")
        fs = ", ".join(f"{f['name']}: {_lower_pat(f['pat'], known_enums, known_structs)}" for f in pat["fields"])
        return f"{enum_name}.{parts[-1]} {{ {fs} }}"
    raise Problem(pat.get("reason") or f"unsupported pattern {kind}")


def _is_field_chain(node: dict[str, Any]) -> bool:
    while node.get("kind") == "addr_of" and not node.get("mut"):
        node = node["expr"]
    if node.get("kind") != "field":
        return False
    cur = node["base"]
    while cur.get("kind") == "field":
        cur = cur["base"]
    return cur.get("kind") == "local"


def _unwrap_plain_block(node: dict[str, Any]) -> dict[str, Any]:
    while node.get("kind") == "block" and not node.get("stmts") and node.get("tail") is not None:
        node = node["tail"]
    return node


def _lower_str_return(
    node: dict[str, Any],
    known_types: set[str],
    known_enums: dict[str, dict[str, Any]],
    fn_map: dict[str, str],
    allow_enums: bool,
) -> str:
    inner = _unwrap_plain_block(node)
    if inner.get("kind") == "lit":
        return "{\n    " + _lower_expr(inner, known_types, known_enums, fn_map, allow_enums) + "\n}"
    if inner.get("kind") == "match" and all(
        a.get("body") is not None and _unwrap_plain_block(a["body"]).get("kind") == "lit"
        for a in inner.get("arms", [])
    ):
        return "{\n    " + _lower_expr(inner, known_types, known_enums, fn_map, allow_enums) + "\n}"
    if _is_field_chain(inner):
        expr = _lower_expr(inner, known_types, known_enums, fn_map, allow_enums)
        return "{\n    " + f"{expr}.clone()" + "\n}"
    raise Problem("&str return is not a plain field projection")


def _extract_pat_bindings(pat: dict[str, Any]) -> list[str]:
    kind = pat.get("kind")
    if kind in ("bind", "binding"):
        return [pat["name"]]
    if kind == "tuple_struct":
        out: list[str] = []
        for p in pat.get("pats", []):
            out.extend(_extract_pat_bindings(p))
        return out
    if kind == "struct":
        out = []
        for f in pat.get("fields", []):
            out.extend(_extract_pat_bindings(f["pat"]))
        return out
    return []


def _lower_closure_inline(
    clos: dict[str, Any],
    arg_exprs: list[str],
    known_types: set[str],
    known_enums: dict[str, dict[str, Any]],
    fn_map: dict[str, str],
    allow_enums: bool,
    type_params: set[str],
    moved_fn_params: dict[str, list[bool]] | None,
) -> str:
    params = clos.get("params", [])
    if len(params) != len(arg_exprs):
        raise Problem("closure arity mismatch")
    bindings = [f"let {p} = {a}" for p, a in zip(params, arg_exprs) if p != "_"]
    body_s = _lower_expr(clos["body"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
    if not bindings:
        return body_s
    return "{\n    " + "\n    ".join(bindings) + f"\n    {body_s}\n}}"


def _try_lower_opt_res_combinator(
    node: dict[str, Any],
    known_types: set[str],
    known_enums: dict[str, dict[str, Any]],
    fn_map: dict[str, str],
    allow_enums: bool,
    type_params: set[str],
    moved_fn_params: dict[str, list[bool]] | None,
) -> str | None:
    meth = node.get("method", "")
    args = node.get("args", [])
    recv_node = node.get("recv", {})
    recv_ty = recv_node.get("ty", "")
    opt_in = parse_option_type(recv_ty)
    res_p = parse_result_type(recv_ty)
    if opt_in is None and res_p is None:
        return None

    recv = _lower_expr(recv_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
    res_ty = _check_ty(node["ty"], known_types, type_params=type_params)

    def _typed_match(body: str) -> str:
        return f"{{\n    let _mr: {res_ty} = {body}\n    _mr\n}}"

    if opt_in is not None:
        if meth == "is_some" and not args:
            return f"(match {recv} {{ .Some(_) => true, .None => false, }})"
        if meth == "is_none" and not args:
            return f"(match {recv} {{ .Some(_) => false, .None => true, }})"
        if meth == "unwrap_or" and len(args) == 1:
            d = _lower_expr(args[0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return f"(match {recv} {{ .Some(_v) => _v, .None => {d}, }})"
        if meth == "unwrap_or_else" and len(args) == 1 and args[0].get("kind") == "closure":
            d = _lower_closure_inline(args[0], [], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return f"(match {recv} {{ .Some(_v) => _v, .None => {d}, }})"
        if meth in ("unwrap", "expect") and (not args if meth == "unwrap" else len(args) == 1):
            rty = _check_ty(node.get("ty", "()"), known_types, type_params=type_params)
            if rty == "str":
                dummy = '""'
            elif rty == "bool":
                dummy = "false"
            elif rty == "f64":
                dummy = "0.0"
            elif rty in _INT_TYPES:
                dummy = f"0{rty}"
            elif rty == "()":
                dummy = "()"
            elif parse_vec_type(rty) is not None:
                dummy = "Vec.new()"
            else:
                raise Problem(f"unsupported Option::{meth} on type {rty}")
            return f"(match {recv} {{ .Some(_v) => _v, .None => {{ assert(false); {dummy} }}, }})"
        if meth == "or" and len(args) == 1:
            o = _lower_expr(args[0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => .Some(_v), .None => {o}, }}")
        if meth == "or_else" and len(args) == 1 and args[0].get("kind") == "closure":
            o = _lower_closure_inline(args[0], [], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => .Some(_v), .None => {o}, }}")
        if meth == "ok_or" and len(args) == 1:
            e = _lower_expr(args[0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => .Ok(_v), .None => .Err({e}), }}")
        if meth == "ok_or_else" and len(args) == 1 and args[0].get("kind") == "closure":
            e = _lower_closure_inline(args[0], [], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => .Ok(_v), .None => .Err({e}), }}")
        if meth == "map" and len(args) == 1 and args[0].get("kind") == "closure":
            body = _lower_closure_inline(args[0], ["_v"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => .Some({body}), .None => .None, }}")
        if meth == "and_then" and len(args) == 1 and args[0].get("kind") == "closure":
            body = _lower_closure_inline(args[0], ["_v"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => {body}, .None => .None, }}")
        if meth == "filter" and len(args) == 1 and args[0].get("kind") == "closure":
            pred = _lower_closure_inline(args[0], ["_v"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return _typed_match(f"match {recv} {{ .Some(_v) => if {pred} {{ .Some(_v) }} else {{ .None }}, .None => .None, }}")
        return None

    # Result<T, E>
    if meth == "is_ok" and not args:
        return f"(match {recv} {{ .Ok(_) => true, .Err(_) => false, }})"
    if meth == "is_err" and not args:
        return f"(match {recv} {{ .Ok(_) => false, .Err(_) => true, }})"
    if meth == "ok" and not args:
        return _typed_match(f"match {recv} {{ .Ok(_v) => .Some(_v), .Err(_) => .None, }}")
    if meth == "err" and not args:
        return _typed_match(f"match {recv} {{ .Ok(_) => .None, .Err(_e) => .Some(_e), }}")
    if meth == "unwrap_or" and len(args) == 1:
        d = _lower_expr(args[0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"(match {recv} {{ .Ok(_v) => _v, .Err(_) => {d}, }})"
    if meth == "unwrap_or_else" and len(args) == 1 and args[0].get("kind") == "closure":
        d = _lower_closure_inline(args[0], ["_e"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"(match {recv} {{ .Ok(_v) => _v, .Err(_e) => {d}, }})"
    if meth == "map" and len(args) == 1 and args[0].get("kind") == "closure":
        body = _lower_closure_inline(args[0], ["_v"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return _typed_match(f"match {recv} {{ .Ok(_v) => .Ok({body}), .Err(_e) => .Err(_e), }}")
    if meth == "map_err" and len(args) == 1 and args[0].get("kind") == "closure":
        body = _lower_closure_inline(args[0], ["_e"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return _typed_match(f"match {recv} {{ .Ok(_v) => .Ok(_v), .Err(_e) => .Err({body}), }}")
    if meth == "and_then" and len(args) == 1 and args[0].get("kind") == "closure":
        body = _lower_closure_inline(args[0], ["_v"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return _typed_match(f"match {recv} {{ .Ok(_v) => {body}, .Err(_e) => .Err(_e), }}")
    return None


def _try_lower_iter_pipeline(
    node: dict[str, Any],
    known_types: set[str],
    known_enums: dict[str, dict[str, Any]],
    fn_map: dict[str, str],
    allow_enums: bool,
    type_params: set[str],
    moved_fn_params: dict[str, list[bool]] | None,
) -> str | None:
    term_meth = node.get("method", "")
    term_args = node.get("args", [])
    if term_meth not in ("any", "all", "find", "count", "sum", "fold", "collect"):
        return None
    if term_meth in ("any", "all", "find"):
        if len(term_args) != 1 or term_args[0].get("kind") != "closure":
            return None
    elif term_meth in ("count", "sum", "collect"):
        if term_args:
            return None
    elif term_meth == "fold":
        if len(term_args) != 2 or term_args[1].get("kind") != "closure":
            return None

    stages: list[tuple[str, dict[str, Any] | None]] = []
    cur = node.get("recv")
    while isinstance(cur, dict) and cur.get("kind") == "method_call":
        m = cur.get("method", "")
        a = cur.get("args", [])
        if m in ("map", "filter"):
            if len(a) != 1 or a[0].get("kind") != "closure":
                return None
            stages.append((m, a[0]))
            cur = cur.get("recv")
        elif m in ("cloned", "copied") and not a:
            cur = cur.get("recv")
        elif m in ("iter", "into_iter") and not a:
            cur = cur.get("recv")
            break
        elif m == "chars" and not a:
            break
        else:
            return None
    stages.reverse()

    if not isinstance(cur, dict):
        return None

    is_range = cur.get("kind") == "struct_lit" and cur.get("path", "").endswith("::Range")
    is_chars = False
    if (
        isinstance(cur, dict)
        and cur.get("kind") == "method_call"
        and cur.get("method") == "chars"
        and not cur.get("args")
        and cur.get("recv", {}).get("ty", "") in ("str", "String", "std::string::String", "alloc::string::String", "&str")
    ):
        is_chars = True
    cur_ty = cur.get("ty", "")
    is_seq = is_chars or parse_vec_type(cur_ty) is not None or parse_slice_type(cur_ty) is not None or _is_fixed_array(cur_ty) is not None
    if not (is_range or is_seq):
        return None

    # Build loop body for element `_cur_el`
    step_lines = ["let _cur_el = _src_el"]
    for sm, sclos in stages:
        assert sclos is not None
        if sm == "map":
            mapped = _lower_closure_inline(sclos, ["_cur_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            step_lines.append(f"let _cur_el = {mapped}")
        elif sm == "filter":
            pred = _lower_closure_inline(sclos, ["_cur_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            step_lines.append(f"if !({pred}) {{ continue }}")

    res_ty = _check_ty(node["ty"], known_types, type_params=type_params)
    if term_meth == "any":
        init_line = "let _res = false"
        pred = _lower_closure_inline(term_args[0], ["_cur_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        step_lines.append(f"if {pred} {{\n    _res = true\n    break\n}}")
        ret_line = "_res"
    elif term_meth == "all":
        init_line = "let _res = true"
        pred = _lower_closure_inline(term_args[0], ["_cur_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        step_lines.append(f"if !({pred}) {{\n    _res = false\n    break\n}}")
        ret_line = "_res"
    elif term_meth == "find":
        init_line = f"let _res: {res_ty} = .None"
        pred = _lower_closure_inline(term_args[0], ["_cur_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        step_lines.append(f"if {pred} {{\n    _res = .Some(_cur_el)\n    break\n}}")
        ret_line = "_res"
    elif term_meth == "count":
        init_line = "let _res = 0u64"
        step_lines.append("_res = _res + 1u64")
        ret_line = "_res"
    elif term_meth == "sum":
        zero_lit = f"0{res_ty}" if res_ty in _INT_TYPES else "0"
        init_line = f"let _res: {res_ty} = {zero_lit}"
        step_lines.append("_res = _res + _cur_el")
        ret_line = "_res"
    elif term_meth == "fold":
        init_s = _lower_expr(term_args[0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        init_line = f"let _res: {res_ty} = {init_s}"
        folded = _lower_closure_inline(term_args[1], ["_res", "_cur_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        step_lines.append(f"_res = {folded}")
        ret_line = "_res"
    else:  # collect -> Vec or String
        vec_in = parse_vec_type(node["ty"])
        if vec_in is None:
            if res_ty == "str":
                init_line = 'let _res: str = ""'
                step_lines.append("_tf_push_char(mut _res, _cur_el)")
                ret_line = "_res"
            else:
                return None
        else:
            elem_blood = _check_ty(vec_in, known_types, type_params=type_params)
            init_line = f"let _res = Vec.new<{elem_blood}>()"
            step_lines.append("_res.push(_cur_el)")
            ret_line = "_res"

    body_block = "\n        ".join(step_lines)
    if is_range:
        fmap = {f["name"]: f["expr"] for f in cur.get("fields", [])}
        if "start" not in fmap or "end" not in fmap:
            return None
        start_s = _lower_expr(fmap["start"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        end_s = _lower_expr(fmap["end"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return (
            "{\n"
            f"    {init_line}\n"
            f"    for _src_el in {start_s}..{end_s} {{\n"
            f"        {body_block}\n"
            "    }\n"
            f"    {ret_line}\n"
            "}"
        )

    src_s = (
        f"_str_chars({_lower_expr(cur['recv'], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)})"
        if is_chars
        else _lower_expr(cur, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
    )
    return (
        "{\n"
        f"    {init_line}\n"
        f"    let _col = {src_s}\n"
        "    let _len = _col.len()\n"
        "    let _idx = 0u64\n"
        "    while _idx < _len {\n"
        "        let _src_el = _col[_idx]\n"
        "        _idx = _idx + 1u64\n"
        f"        {body_block}\n"
        "    }\n"
        f"    {ret_line}\n"
        "}"
    )


def _default_value_expr(
    ty: str,
    known_types: set[str],
    struct_defs: dict[str, dict[str, Any]],
    type_params: frozenset[str] | set[str],
    depth: int = 0,
) -> str:
    if depth > 4:
        raise Problem(f"unsupported Default::default() for nested type {ty}")
    if ty in _INT_TYPES or ty in ("usize", "isize"):
        bty = "u64" if ty == "usize" else ("i64" if ty == "isize" else ty)
        return f"0{bty}"
    if ty == "f64":
        return "0.0f64"
    if ty == "bool":
        return "false"
    if ty in ("str", "String", "std::string::String", "alloc::string::String"):
        return '""'
    if parse_option_type(ty) is not None:
        return ".None"
    if parse_vec_type(ty) is not None:
        return "Vec.new()"
    if parse_map_type(ty) is not None:
        return "Map.new()"
    if parse_set_type(ty) is not None:
        return "Set.new()"
    fa = _is_fixed_array(ty)
    if fa is not None:
        elem_ty, n = fa
        if n <= 256:
            d = _default_value_expr(elem_ty, known_types, struct_defs, type_params, depth + 1)
            return "[" + ", ".join([d] * n) + "]"
    tup = parse_tuple_type(ty)
    if tup is not None:
        ds = [_default_value_expr(et, known_types, struct_defs, type_params, depth + 1) for et in tup]
        return f"({ds[0]},)" if len(ds) == 1 else f"({', '.join(ds)})"
    short = ty.split("::")[-1] if "::" in ty else ty
    if short in struct_defs and short in known_types:
        custom_defaults = getattr(_THREAD_CTX, "custom_default_types", frozenset())
        if short in custom_defaults:
            fn_map_ctx = getattr(_THREAD_CTX, "fn_map", {})
            if f"{short}.default" in fn_map_ctx:
                return f"{fn_map_ctx[f'{short}.default']}()"
            raise Problem(f"unsupported custom impl Default for {short}")
        st = struct_defs[short]
        fs = ", ".join(
            f"{f['name']}: {_default_value_expr(f['ty'], known_types, struct_defs, type_params, depth + 1)}"
            for f in st.get("fields", [])
        )
        return f"{short} {{ {fs} }}"
    raise Problem(f"unsupported Default::default() for {ty}")


_STR_LIKE_TYPES = ("str", "String", "std::string::String", "alloc::string::String", "&str")
_PARSE_INT_ERR_TYPES = ("std::num::ParseIntError", "core::num::ParseIntError", "ParseIntError")
_PARSE_INT_BOUNDS: dict[str, tuple[bool, int, int, str]] = {
    # blood_ty: (signed, max_pos, max_neg, min_lit)
    "i8": (True, 127, 128, "(-128i8)"),
    "i16": (True, 32767, 32768, "(-32768i16)"),
    "i32": (True, 2147483647, 2147483648, "(-2147483648i32)"),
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


from .rust_ir_shared import (
    clone_if_borrowed_view as _clone_if_borrowed_view,
    is_non_copy_borrowed_view as _is_non_copy_borrowed_view,
)


def _lower_expr(
    node: dict[str, Any],
    known_types: set[str],
    known_enums: dict[str, dict[str, Any]],
    fn_map: dict[str, str],
    allow_enums: bool,
    type_params: frozenset[str] | set[str] = frozenset(),
    moved_fn_params: dict[str, list[bool]] | None = None,
    struct_defs: dict[str, dict[str, Any]] | None = None,
    mut_fn_params: dict[str, list[bool]] | None = None,
) -> str:
    kind = node["kind"]
    if kind == "unsupported":
        raise Problem(node.get("reason", "unsupported Rust expression"))
    if kind == "lit":
        ty = _check_ty(node["ty"], known_types, type_params=type_params)
        val = node["value"]
        if ty == "&[u8]" and isinstance(val, list):
            return "[" + ", ".join(f"{int(b)}u8" for b in val) + "]"
        if ty in _INT_TYPES:
            return f"{val}{ty}"
        if ty == "f64":
            fv = float(val)
            if math.isnan(fv):
                return "(0.0f64 / 0.0f64)"
            if math.isinf(fv):
                return "(1.0f64 / 0.0f64)" if fv > 0 else "(-1.0f64 / 0.0f64)"
            if fv == 0.0 and math.copysign(1.0, fv) < 0:
                return "(-0.0f64)"
            return f"{fv}f64"
        if ty == "bool":
            return val
        if ty == "str":
            return json.dumps(val, ensure_ascii=False)
        raise Problem(f"unsupported literal type {ty}")
    if kind == "unit":
        return "()"
    if kind == "local":
        return "me" if node["name"] == "self" else node["name"]
    if kind == "const_ref":
        _check_ty(node["ty"], known_types, type_params=type_params)
        return _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
    if kind == "ctor":
        builtin = _builtin_opt_res_ctor(node["path"])
        if builtin is not None:
            return builtin
        if not allow_enums:
            raise Problem("unsupported Rust enum constructor")
        p = node["path"].replace("::", ".")
        parts = p.split(".")
        if len(parts) >= 2 and parts[-2] in known_enums:
            return f"{parts[-2]}.{parts[-1]}"
        return p
    if kind == "path":
        builtin = _builtin_opt_res_ctor(node["path"])
        if builtin is not None:
            return builtin
        p = node["path"].replace("::", ".")
        if p in fn_map:
            return fn_map[p]
        parts = p.split(".")
        if len(parts) >= 2:
            short = f"{parts[-2]}.{parts[-1]}"
            if short in fn_map:
                return fn_map[short]
        if allow_enums and "." in p and parts[-2] in known_enums:
            return f"{parts[-2]}.{parts[-1]}"
        if node["path"] in ("core::char::MAX", "std::char::MAX", "char::MAX"):
            return "1114111u32"
        raise Problem(f"unsupported path {node['path']}")
    if kind == "unary":
        op = node["op"]
        if op == "*":
            return _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if op not in ("-", "!"):
            raise Problem(f"unsupported unary op {op}")
        inner = _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if op == "!" and node.get("ty") in _INT_TYPES:
            return f"(~{inner})"
        return f"({op}{inner})"
    if kind == "bin":
        op = node["op"]
        if op not in _BIN_OPS:
            raise Problem(f"unsupported binary op {op}")
        left = _lower_expr(node["left"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        right = _lower_expr(node["right"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if op in ("<<", ">>") and node["ty"] in _INT_TYPES:
            lty = "u64" if node["ty"] == "usize" else ("i64" if node["ty"] == "isize" else node["ty"])
            raw_rty = node["right"].get("ty", lty)
            rty = "u64" if raw_rty == "usize" else ("i64" if raw_rty == "isize" else raw_rty)
            if rty != lty and rty in _INT_TYPES:
                bits = int(lty[1:])
                rnode = node["right"]
                if rnode.get("kind") == "lit" and not isinstance(rnode.get("value"), bool):
                    try:
                        k = int(rnode["value"])
                        if 0 <= k < bits:
                            return f"({left} {op} {k}{lty})"
                    except (TypeError, ValueError):
                        pass
                cond = f"_sh < 0{rty} || _sh >= {bits}{rty}" if rty.startswith("i") else f"_sh >= {bits}{rty}"
                return (
                    "{\n"
                    f"    let _lhs = {left}\n"
                    f"    let _sh = {right}\n"
                    f"    if {cond} {{ _lhs {op} {bits}{lty} }} else {{ _lhs {op} (_sh).to_{lty}() }}\n"
                    "}"
                )
            if rty != lty:
                right = f"({right}).to_{lty}()"
        return f"({left} {op} {right})"
    if kind == "if":
        cond = _lower_expr(node["cond"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        then_s = _lower_expr(node["then"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if node["else"] is None:
            return f"if {cond} {{ {then_s} }}"
        else_s = _lower_expr(node["else"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"if {cond} {{ {then_s} }} else {{ {else_s} }}"
    if kind == "if_let":
        pat_s = _lower_pat(node["pat"], known_enums)
        expr_s = _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        then_s = _lower_expr(node["then"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        else_s = (
            "()" if node["else"] is None
            else _lower_expr(node["else"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        )
        return f"match {expr_s} {{\n    {pat_s} => {then_s},\n    _ => {else_s},\n}}"
    if kind == "for_loop":
        pat = node["pat"]
        pkind = pat.get("kind")
        is_enum_tuple = False
        idx_var = "_"
        if pkind in ("bind", "binding"):
            var_name = pat["name"]
        elif pkind == "wild":
            var_name = "_"
        elif pkind == "tuple" and len(pat.get("pats", [])) == 2:
            p0, p1 = pat["pats"]
            idx_var = p0["name"] if p0.get("kind") in ("bind", "binding") else "_"
            var_name = p1["name"] if p1.get("kind") in ("bind", "binding") else "_"
            is_enum_tuple = True
        else:
            raise Problem(f"unsupported for-loop pattern {pkind}")
        it = node["iter"]
        if (
            is_enum_tuple
            and it.get("kind") == "method_call"
            and it.get("method") == "zip"
            and len(it.get("args") or []) == 1
        ):
            left_it = it["recv"]
            right_it = it["args"][0]
            if left_it.get("kind") == "method_call" and left_it.get("method") == "iter" and not left_it.get("args"):
                left_it = left_it["recv"]
            if right_it.get("kind") == "method_call" and right_it.get("method") == "iter" and not right_it.get("args"):
                right_it = right_it["recv"]
            left_s = _lower_expr(left_it, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            right_s = _lower_expr(right_it, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            body_s = _lower_expr(node["body"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            b0 = f"let {idx_var} = _zleft[_zidx]\n        " if idx_var != "_" else ""
            b1 = f"let {var_name} = _zright[_zidx]\n        " if var_name != "_" else ""
            return (
                "{\n"
                f"    let _zleft = {left_s}\n"
                f"    let _zright = {right_s}\n"
                "    let _zlen = if _zleft.len() < _zright.len() { _zleft.len() } else { _zright.len() }\n"
                "    let _zidx = 0u64\n"
                "    while _zidx < _zlen {\n"
                f"        {b0}{b1}_zidx = _zidx + 1u64\n"
                f"        {body_s}\n"
                "    }\n"
                "}"
            )
        is_vec_pair_tuple = False
        if it.get("kind") == "method_call" and it.get("method") == "enumerate" and not it.get("args"):
            it = it["recv"]
        elif is_enum_tuple:
            it_ty_chk = str(it.get("ty", ""))
            if parse_vec_type(it_ty_chk) is not None or parse_slice_type(it_ty_chk) is not None or _is_fixed_array(it_ty_chk) is not None:
                is_vec_pair_tuple = True
            else:
                raise Problem("tuple pattern in for-loop requires .enumerate()")
        is_chars_it = (
            it.get("kind") == "method_call"
            and it.get("method") == "chars"
            and not it.get("args")
            and it.get("recv", {}).get("ty", "") in ("str", "String", "std::string::String", "alloc::string::String", "&str")
        )
        is_lines_it = (
            it.get("kind") == "method_call"
            and it.get("method") == "lines"
            and not it.get("args")
            and it.get("recv", {}).get("ty", "") in ("str", "String", "std::string::String", "alloc::string::String", "&str")
        )
        is_chunks_it = (
            it.get("kind") == "method_call"
            and it.get("method") == "chunks"
            and len(it.get("args") or []) == 1
        )
        is_chunks_mut_it = (
            it.get("kind") == "method_call"
            and it.get("method") == "chunks_mut"
            and len(it.get("args") or []) == 1
        )
        is_iter_mut = (
            it.get("kind") == "method_call"
            and it.get("method") == "iter_mut"
            and not it.get("args")
        )
        if it.get("kind") == "method_call" and it.get("method") == "iter" and not it.get("args"):
            it = it["recv"]
        body_s = _lower_expr(node["body"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        bind_idx = f"let {idx_var} = _idx\n        " if is_enum_tuple and not is_vec_pair_tuple and idx_var != "_" else ""
        if is_iter_mut:
            recv_s = _lower_expr(it["recv"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            def _subst_mut_elem(n: Any) -> Any:
                if isinstance(n, list):
                    return [_subst_mut_elem(x) for x in n]
                if not isinstance(n, dict):
                    return n
                if n.get("kind") == "local" and n.get("name") == var_name:
                    return {"kind": "index", "base": copy.deepcopy(it["recv"]), "idx": {"kind": "local", "name": "_idx", "ty": "u64"}, "ty": n.get("ty", "u8")}
                return {k: _subst_mut_elem(v) for k, v in n.items()}
            mut_body = _lower_expr(_subst_mut_elem(node["body"]), known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return (
                "{\n"
                f"    let _len = {recv_s}.len()\n"
                "    let _idx = 0u64\n"
                "    while _idx < _len {\n"
                f"        {mut_body}\n"
                "        _idx = _idx + 1u64\n"
                "    }\n"
                "}"
            )
        if is_chunks_mut_it:
            recv_s = _lower_expr(it["recv"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            sz_s = _lower_expr(it["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            # Lower `chunk.copy_from_slice(src)` directly into indexed writes on `_src`.
            inner_b = _unwrap_plain_block(node["body"])
            if (
                inner_b.get("kind") == "block"
                and not inner_b.get("tail")
                and len(inner_b.get("stmts") or []) == 1
                and inner_b["stmts"][0].get("kind") == "expr_stmt"
            ):
                inner_b = inner_b["stmts"][0]["expr"]
            if (
                inner_b.get("kind") == "call"
                and (inner_b.get("callee") or {}).get("path", "").startswith("_tf_copy_from_slice_")
                and len(inner_b.get("args") or []) == 2
                and inner_b["args"][0].get("kind") == "local"
                and inner_b["args"][0].get("name") == var_name
            ):
                rhs_s = _lower_expr(inner_b["args"][1], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                return (
                    "{\n"
                    f"    let _csz = {sz_s}\n"
                    "    assert(_csz > 0u64)\n"
                    f"    let _slen = {recv_s}.len()\n"
                    "    let _off = 0u64\n"
                    "    let _idx = 0u64\n"
                    "    while _off < _slen {\n"
                    "        let _end = _off + _csz\n"
                    "        if _end > _slen { _end = _slen }\n"
                    f"        {bind_idx}let _rhs = {rhs_s}\n"
                    "        assert(_rhs.len() == (_end - _off))\n"
                    "        let _k = 0u64\n"
                    "        while _k < _rhs.len() {\n"
                    f"            {recv_s}[_off + _k] = _rhs[_k]\n"
                    "            _k = _k + 1u64\n"
                    "        }\n"
                    "        _off = _end\n"
                    "        _idx = _idx + 1u64\n"
                    "    }\n"
                    "}"
                )
        if is_chunks_it:
            recv_s = _lower_expr(it["recv"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            sz_s = _lower_expr(it["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return (
                "{\n"
                f"    let _src = {recv_s}\n"
                f"    let _csz = {sz_s}\n"
                "    assert(_csz > 0u64)\n"
                "    let _slen = _src.len()\n"
                "    let _off = 0u64\n"
                "    let _idx = 0u64\n"
                "    while _off < _slen {\n"
                "        let _end = _off + _csz\n"
                "        if _end > _slen { _end = _slen }\n"
                f"        {bind_idx}let {var_name} = _src[_off.._end]\n"
                "        _off = _end\n"
                "        _idx = _idx + 1u64\n"
                f"        {body_s}\n"
                "    }\n"
                "}"
            )
        if is_chars_it or is_lines_it:
            helper_fn = "_str_chars" if is_chars_it else "_str_lines"
            recv_s = _lower_expr(it["recv"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return (
                "{\n"
                f"    let _col = {helper_fn}({recv_s})\n"
                "    let _len = _col.len()\n"
                "    let _idx = 0u64\n"
                "    while _idx < _len {\n"
                f"        {bind_idx}let {var_name} = _col[_idx]\n"
                "        _idx = _idx + 1u64\n"
                f"        {body_s}\n"
                "    }\n"
                "}"
            )
        if it.get("kind") == "struct_lit" and it.get("path", "").endswith("::Range"):
            fmap = {f["name"]: f["expr"] for f in it.get("fields", [])}
            if "start" in fmap and "end" in fmap:
                start_s = _lower_expr(fmap["start"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                end_s = _lower_expr(fmap["end"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                if is_enum_tuple:
                    return (
                        "{\n"
                        f"    let _cur = {start_s}\n"
                        f"    let _end = {end_s}\n"
                        "    let _idx = 0u64\n"
                        "    while _cur < _end {\n"
                        f"        {bind_idx}let {var_name} = _cur\n"
                        "        _cur = _cur + 1u64\n"
                        "        _idx = _idx + 1u64\n"
                        f"        {body_s}\n"
                        "    }\n"
                        "}"
                    )
                return f"for {var_name} in {start_s}..{end_s} {{\n    {body_s}\n}}"
        if it.get("kind") == "call" and "RangeInclusive" in it.get("callee", {}).get("path", "") and len(it.get("args", [])) == 2:
            a0, a1 = it["args"]
            start_s = _lower_expr(a0, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            end_s = _lower_expr(a1, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            ety = _check_ty(a0.get("ty", "u64"), known_types, type_params=type_params)
            one_lit = f"1{ety}" if ety in _INT_TYPES else "1"
            return (
                "{\n"
                f"    let _cur = {start_s}\n"
                f"    let _end = {end_s}\n"
                "    let _idx = 0u64\n"
                "    let _active = _cur <= _end\n"
                "    while _active {\n"
                f"        {bind_idx}let {var_name} = _cur\n"
                "        _idx = _idx + 1u64\n"
                f"        if _cur == _end {{ _active = false }} else {{ _cur = _cur + {one_lit} }}\n"
                f"        {body_s}\n"
                "    }\n"
                "}"
            )
        it_ty = it.get("ty", "")
        if parse_vec_type(it_ty) is not None or parse_slice_type(it_ty) is not None or _is_fixed_array(it_ty) is not None:
            it_s = _lower_expr(it, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            if is_vec_pair_tuple:
                b0 = f"let {idx_var} = _pair.0\n        " if idx_var != "_" else ""
                b1 = f"let {var_name} = _pair.1\n        " if var_name != "_" else ""
                return (
                    "{\n"
                    f"    let _col = {it_s}\n"
                    "    let _len = _col.len()\n"
                    "    let _idx = 0u64\n"
                    "    while _idx < _len {\n"
                    "        let _pair = _col[_idx]\n"
                    f"        {b0}{b1}_idx = _idx + 1u64\n"
                    f"        {body_s}\n"
                    "    }\n"
                    "}"
                )
            return (
                "{\n"
                f"    let _col = {it_s}\n"
                "    let _len = _col.len()\n"
                "    let _idx = 0u64\n"
                "    while _idx < _len {\n"
                f"        {bind_idx}let {var_name} = _col[_idx]\n"
                "        _idx = _idx + 1u64\n"
                f"        {body_s}\n"
                "    }\n"
                "}"
            )
        raise Problem(f"unsupported for-loop iterator {it_ty or it.get('kind')}")
    if kind == "block":
        lines = []
        for st in node["stmts"]:
            if st["kind"] == "let":
                lty = _check_ty(st["ty"], known_types, type_params=type_params)
                if lty == "&[u8]":
                    lty = "[u8]"
                init_node = st["init"]
                if lty == "str" and isinstance(init_node, dict) and init_node.get("kind") == "if":
                    def _clone_str_branch(br: Any) -> Any:
                        if not isinstance(br, dict):
                            return br
                        if br.get("kind") == "block" and isinstance(br.get("tail"), dict):
                            return {**br, "tail": _clone_str_branch(br["tail"])}
                        inner = br["expr"] if br.get("kind") == "addr_of" and not br.get("mut") and isinstance(br.get("expr"), dict) else br
                        if inner.get("kind") in ("local", "index", "slice", "range_index", "field"):
                            return {"kind": "method_call", "method": "clone", "recv": inner, "args": [], "ty": "str"}
                        return br
                    init_node = {
                        **init_node,
                        "then": _clone_str_branch(init_node.get("then")),
                        "else": _clone_str_branch(init_node.get("else")),
                    }
                init = _lower_expr(init_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                lines.append(f"let {st['name']}: {lty} = {init}")
            elif st["kind"] == "let_else":
                pat_s = _lower_pat(st["pat"], known_enums)
                init = _lower_expr(st["init"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                else_s = _lower_expr(st["else"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                bindings = _extract_pat_bindings(st["pat"])
                if not bindings:
                    lines.append(f"match {init} {{\n    {pat_s} => (),\n    _ => {else_s},\n}}")
                elif len(bindings) == 1:
                    b = bindings[0]
                    lines.append(f"let {b} = match {init} {{\n    {pat_s} => {b},\n    _ => {else_s},\n}}")
                else:
                    tup = f"({', '.join(bindings)})"
                    lines.append(f"let {tup} = match {init} {{\n    {pat_s} => {tup},\n    _ => {else_s},\n}}")
            elif st["kind"] == "let_pat":
                pat_s = _lower_pat(st["pat"], known_enums, known_types)
                init = _lower_expr(st["init"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                lines.append(f"let {pat_s} = {init}")
            elif st["kind"] == "expr_stmt":
                lines.append(_lower_expr(st["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params))
            else:
                raise Problem("unsupported statement")
        if node["tail"] is not None:
            lines.append(_lower_expr(node["tail"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params))
        if not lines:
            return "()"
        return "{\n    " + "\n    ".join(lines) + "\n}"
    if kind == "struct_lit" and node["path"].endswith("RangeTo"):
        end = _lower_expr(node["fields"][0]["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"0u64..{end}"
    if kind == "struct_lit":
        _check_ty(node["ty"], known_types, type_params=type_params)
        raw_path = node["path"].replace("::", ".")
        parts = raw_path.split(".")
        if len(parts) >= 2 and parts[-2] in known_enums:
            path = f"{parts[-2]}.{parts[-1]}"
        elif parts[-1] in known_types:
            path = parts[-1]
        else:
            path = raw_path
        fs = ", ".join(
            f"{_blood_ident(f['name'])}: {_clone_if_borrowed_view(f['expr'], _lower_expr(f['expr'], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params))}"
            for f in node["fields"]
        )
        return f"{path} {{ {fs} }}"
    if kind == "tuple":
        elems = [
            _clone_if_borrowed_view(e, _lower_expr(e, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params))
            for e in node.get("elems", [])
        ]
        if not elems:
            return "()"
        return f"({elems[0]},)" if len(elems) == 1 else f"({', '.join(elems)})"
    if kind == "array":
        _check_ty(node["ty"], known_types, type_params=type_params)
        elems = [
            _clone_if_borrowed_view(e, _lower_expr(e, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params))
            for e in node.get("elems", [])
        ]
        return "[" + ", ".join(elems) + "]"
    if kind == "repeat":
        _check_ty(node["ty"], known_types, type_params=type_params)
        fa = _is_fixed_array(node["ty"])
        if fa is None or fa[1] > 256:
            raise Problem(f"unsupported repeat array {node['ty']}")
        elem_s = _lower_expr(node["elem"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
        return "[" + ", ".join([elem_s] * fa[1]) + "]"
    if kind == "field":
        base = _lower_expr(node["base"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        raw_field = str(node["field"])
        base_tup = parse_tuple_type(node["base"].get("ty", ""))
        if base_tup is not None and raw_field.isdigit():
            idx = int(raw_field)
            vars_ = [f"_tf{i}" if i == idx else "_" for i in range(len(base_tup))]
            pat = f"({vars_[0]},)" if len(vars_) == 1 else f"({', '.join(vars_)})"
            return f"{{\n    let {pat} = {base}\n    _tf{idx}\n}}"
        fname = f"f{raw_field}" if raw_field.isdigit() else _blood_ident(raw_field)
        return f"{base}.{fname}"
    if kind == "call":
        callee_node = node["callee"]
        if callee_node.get("kind") == "path" and len(node["args"]) == 2:
            cp_norm2 = callee_node.get("path", "").replace("::<T>", "")
            if cp_norm2 in ("std::cmp::min", "core::cmp::min"):
                a0_s = _lower_expr(node["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                a1_s = _lower_expr(node["args"][1], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                return f"std.num.min({a0_s}, {a1_s})"
            if cp_norm2 in ("std::cmp::max", "core::cmp::max"):
                a0_s = _lower_expr(node["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                a1_s = _lower_expr(node["args"][1], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                return f"std.num.max({a0_s}, {a1_s})"
            if cp_norm2 in ("std::vec::from_elem", "alloc::vec::from_elem", "std::vec::from_elem_global", "alloc::vec::from_elem_global"):
                elem_s = _lower_expr(node["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                cnt_s = _lower_expr(node["args"][1], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                res_ty = _check_ty(node["ty"], known_types, type_params=type_params)
                inner_ty = parse_vec_type(res_ty) or "u64"
                return (
                    "{\n"
                    f"    let _v = Vec.new<{inner_ty}>()\n"
                    f"    let _n = {cnt_s}\n"
                    "    let _i = 0u64\n"
                    "    while _i < _n {\n"
                    f"        _v.push({elem_s})\n"
                    "        _i = _i + 1u64\n"
                    "    }\n"
                    "    _v\n"
                    "}"
                )
            if cp_norm2 in ("std::mem::swap", "core::mem::swap"):
                a0 = node["args"][0]
                a1 = node["args"][1]
                lhs_s = _lower_expr(a0["expr"] if a0.get("kind") == "addr_of" else a0, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                rhs_s = _lower_expr(a1["expr"] if a1.get("kind") == "addr_of" else a1, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                return f"{{\n    let _tmp = {lhs_s}\n    {lhs_s} = {rhs_s}\n    {rhs_s} = _tmp\n}}"
        if callee_node.get("kind") == "path" and len(node["args"]) == 1:
            cp = callee_node.get("path", "")
            cp_norm = cp.replace("::<T>", "").replace("::<K, V>", "")
            if cp_norm == "std::hint::must_use":
                return _lower_expr(node["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            if cp_norm in ("std::mem::take", "core::mem::take"):
                a0 = node["args"][0]
                target = a0["expr"] if a0.get("kind") == "addr_of" else a0
                tgt_s = _lower_expr(target, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                tty = _check_ty(target.get("ty", ""), known_types, type_params=type_params)
                if tty == "str":
                    return f'{{\n    let _taken = {tgt_s}.clone()\n    {tgt_s} = ""\n    _taken\n}}'
                if tty in _INT_TYPES:
                    return f"{{\n    let _taken = {tgt_s}\n    {tgt_s} = 0{tty}\n    _taken\n}}"
                if tty == "bool":
                    return f"{{\n    let _taken = {tgt_s}\n    {tgt_s} = false\n    _taken\n}}"
                if parse_vec_type(tty) is not None:
                    return f"{{\n    let _taken = {tgt_s}.clone()\n    {tgt_s} = Vec.new()\n    _taken\n}}"
                raise Problem(f"unsupported mem::take on type {tty}")
            if cp_norm in ("std::fmt::format", "core::fmt::format", "alloc::fmt::format"):
                return _lower_fmt_format(node["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            if cp_norm in ("std::str::FromStr::from_str", "core::str::FromStr::from_str"):
                pt = _parse_int_target(node.get("ty", ""))
                if pt is not None:
                    a0 = node["args"][0]
                    if a0.get("ty", "") in _STR_LIKE_TYPES:
                        a0_s = _lower_expr(a0, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                        return f"_parse_{pt}({a0_s})"
            if cp_norm in ("std::char::methods::<impl char>::is_whitespace", "core::char::methods::<impl char>::is_whitespace"):
                a0_s = _lower_expr(node["args"][0], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                return f"_char_is_whitespace({a0_s})"
            if cp_norm in ("std::string::String::from", "alloc::string::String::from", "String::from", "std::convert::From::from", "core::convert::From::from"):
                a0 = node["args"][0]
                a0_ty = a0.get("ty", "")
                res_ty = node.get("ty", "")
                a0_s = _lower_expr(a0, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                if res_ty in ("str", "String", "std::string::String", "alloc::string::String") and a0_ty in ("str", "String", "std::string::String", "alloc::string::String", "&str"):
                    return a0_s
                if res_ty in _INT_TYPES and a0_ty == "bool":
                    return f"(if {a0_s} {{ 1{res_ty} }} else {{ 0{res_ty} }})"
                if res_ty in _INT_TYPES and a0_ty in _INT_TYPES:
                    return a0_s if res_ty == a0_ty else f"({a0_s}).to_{res_ty}()"
            if cp_norm in ("std::vec::Vec::with_capacity", "alloc::vec::Vec::with_capacity", "Vec::with_capacity"):
                return "Vec.new()"
            if cp_norm in ("std::string::String::with_capacity", "alloc::string::String::with_capacity", "String::with_capacity"):
                return '""'
            if cp_norm in ("std::collections::HashMap::with_capacity", "std::collections::hash_map::HashMap::with_capacity", "HashMap::with_capacity"):
                return "Map.new()"
            if cp_norm in ("std::collections::HashSet::with_capacity", "std::collections::hash_set::HashSet::with_capacity", "HashSet::with_capacity"):
                return "Set.new()"
        if callee_node.get("kind") == "path" and not node["args"]:
            cp = callee_node.get("path", "").replace("::<T>", "").replace("::<K, V>", "")
            if cp in ("std::string::String::new", "alloc::string::String::new", "String::new"):
                return '""'
            if cp in ("std::vec::Vec::new", "alloc::vec::Vec::new", "Vec::new"):
                return "Vec.new()"
            if cp in ("std::collections::HashMap::new", "std::collections::hash_map::HashMap::new", "HashMap::new"):
                return "Map.new()"
            if cp in ("std::collections::HashSet::new", "std::collections::hash_set::HashSet::new", "HashSet::new"):
                return "Set.new()"
            if cp in ("std::default::Default::default", "core::default::Default::default", "Default::default"):
                sdefs = struct_defs if struct_defs is not None else getattr(_THREAD_CTX, "struct_defs", {})
                return _default_value_expr(node["ty"], known_types, sdefs, type_params)
        if callee_node.get("kind") == "ctor":
            cpath = node["callee"]["path"].replace("::", ".")
            cname = cpath.split(".")[-1]
            if cname in known_types and cname not in known_enums:
                args = [_lower_expr(a, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params) for a in node["args"]]
                fs = ", ".join(f"f{i}: {a}" for i, a in enumerate(args))
                return f"{cname} {{ {fs} }}"
        callee = _lower_expr(node["callee"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
        flags = (moved_fn_params or {}).get(callee) or []
        m_map = mut_fn_params if mut_fn_params is not None else getattr(_THREAD_CTX, "mut_fn_params", {})
        mflags = m_map.get(callee) or []
        rendered_args = []
        for i, a in enumerate(node["args"]):
            if i < len(mflags) and mflags[i] and a.get("kind") == "addr_of" and a.get("mut"):
                inner_s = _lower_expr(a["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
                rendered_args.append(f"mut {inner_s}")
                continue
            arg_s = _lower_expr(a, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
            if i < len(flags) and flags[i]:
                arg_s = f"move {arg_s}"
            elif i < len(mflags) and mflags[i]:
                arg_s = f"mut {arg_s}"
            rendered_args.append(arg_s)
        return f"{callee}({', '.join(rendered_args)})"
    if kind == "match":
        if not allow_enums:
            raise Problem("unsupported Rust match")
        scrut = _lower_expr(node["scrut"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        arms = []

        def _has_bind(p: dict[str, Any]) -> bool:
            if p.get("kind") == "bind":
                return True
            for sp in p.get("pats", []):
                if _has_bind(sp):
                    return True
            for sf in p.get("fields", []):
                if _has_bind(sf.get("pat", {})):
                    return True
            return False

        for arm in node["arms"]:
            if arm["body"] is None:
                raise Problem("unsupported match guard")
            body = _lower_expr(arm["body"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            raw_pat = arm["pat"]
            guard_node = arm.get("guard")
            guard_s = (
                f" if {_lower_expr(guard_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)}"
                if guard_node is not None else ""
            )
            if raw_pat.get("kind") == "range":
                conds = []
                lo = raw_pat.get("lo")
                hi = raw_pat.get("hi")
                if lo is not None:
                    lty = _check_ty(lo["ty"], known_types, type_params=type_params)
                    conds.append(f"_rg >= {lo['value']}{lty}")
                if hi is not None:
                    hty = _check_ty(hi["ty"], known_types, type_params=type_params)
                    op_hi = "<=" if raw_pat.get("inclusive") else "<"
                    conds.append(f"_rg {op_hi} {hi['value']}{hty}")
                if guard_node is not None:
                    g_expr = _lower_expr(guard_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                    conds.append(f"({g_expr})")
                cond_full = " && ".join(conds) if conds else "true"
                arms.append(f"        _rg if {cond_full} => {body},")
            elif raw_pat.get("kind") == "or":
                if _has_bind(raw_pat):
                    raise Problem("unsupported or-pattern with bindings")
                for sub_pat in raw_pat.get("pats", []):
                    if sub_pat.get("kind") == "range":
                        conds = []
                        lo = sub_pat.get("lo")
                        hi = sub_pat.get("hi")
                        if lo is not None:
                            lty = _check_ty(lo["ty"], known_types, type_params=type_params)
                            conds.append(f"_rg >= {lo['value']}{lty}")
                        if hi is not None:
                            hty = _check_ty(hi["ty"], known_types, type_params=type_params)
                            op_hi = "<=" if sub_pat.get("inclusive") else "<"
                            conds.append(f"_rg {op_hi} {hi['value']}{hty}")
                        if guard_node is not None:
                            g_expr = _lower_expr(guard_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
                            conds.append(f"({g_expr})")
                        arms.append(f"        _rg if {' && '.join(conds) if conds else 'true'} => {body},")
                    else:
                        pat = _lower_pat(sub_pat, known_enums, known_types)
                        arms.append(f"        {pat}{guard_s} => {body},")
            else:
                pat = _lower_pat(raw_pat, known_enums, known_types)
                arms.append(f"        {pat}{guard_s} => {body},")
        return "match " + scrut + " {\n" + "\n".join(arms) + "\n    }"
    if kind == "loop":
        body = _lower_expr(node["body"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if not body.startswith("{"):
            body = "{ " + body + " }"
        return f"while true {body}"
    if kind == "break":
        if node.get("label"):
            raise Problem(f"unsupported labeled break '{node['label']}'")
        return "break"
    if kind == "continue":
        if node.get("label"):
            raise Problem(f"unsupported labeled continue '{node['label']}'")
        return "continue"
    if kind == "return":
        if node["expr"] is None:
            return "return"
        return "return " + _clone_if_borrowed_view(node["expr"], _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params))
    if kind == "assign":
        lhs = _lower_expr(node["lhs"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        rhs = _lower_expr(node["rhs"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"{lhs} = {rhs}"
    if kind == "cast":
        tgt = _check_ty(node["ty"], known_types, type_params=type_params)
        src_ty = node["expr"].get("ty", "")
        if tgt == "f64" and src_ty in _INT_TYPES:
            inner = _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return f"({inner}).to_f64()"
        if tgt not in _INT_TYPES:
            raise Problem(f"unsupported cast target {tgt}")
        inner = _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        src_norm = "u64" if src_ty == "usize" else ("i64" if src_ty == "isize" else src_ty)
        tgt_norm = "u64" if tgt == "usize" else ("i64" if tgt == "isize" else tgt)
        if src_norm in _INT_TYPES and src_norm == tgt_norm:
            return inner
        return f"({inner}).to_{tgt_norm}()"
    if kind == "addr_of":
        if node.get("mut"):
            raise Problem("unsupported &mut borrow expression")
        return _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
    if kind == "index":
        base = _lower_expr(node["base"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        idx_node = node["idx"]
        if idx_node["kind"] == "struct_lit" and idx_node["path"].endswith("RangeTo"):
            end = _lower_expr(idx_node["fields"][0]["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return f"{base}[0u64..{end}]"
        if idx_node["kind"] == "struct_lit" and idx_node["path"].endswith("Range"):
            fields = {f["name"]: f["expr"] for f in idx_node.get("fields", [])}
            start = _lower_expr(fields["start"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            end = _lower_expr(fields["end"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return f"{base}[{start}..{end}]"
        if idx_node["kind"] == "struct_lit" and idx_node["path"].endswith("RangeFrom"):
            fields = {f["name"]: f["expr"] for f in idx_node.get("fields", [])}
            start = _lower_expr(fields["start"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return f"{base}[{start}..({base}).len()]"
        idx = _lower_expr(idx_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"{base}[{idx}]"
    if kind == "try_op":
        inner = node["expr"]
        inner_ty = inner.get("ty", "")
        inner_s = _lower_expr(inner, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if parse_option_type(inner_ty) is not None:
            return f"(match {inner_s} {{ .Some(_v) => _v, .None => return .None, }})"
        if parse_result_type(inner_ty) is not None:
            return f"(match {inner_s} {{ .Ok(_v) => _v, .Err(_e) => return .Err(_e), }})"
        raise Problem(f"unsupported ? operator on type {inner_ty}")
    if kind == "closure":
        params = ", ".join(node.get("params", []))
        body_s = _lower_expr(node["body"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        return f"{{ {params} => {body_s} }}"
    if kind == "method_call":
        iter_res = _try_lower_iter_pipeline(node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if iter_res is not None:
            return iter_res
        opt_res = _try_lower_opt_res_combinator(node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if opt_res is not None:
            return opt_res
        meth = node["method"]
        recv_node = node["recv"]
        if recv_node.get("kind") == "addr_of" and recv_node.get("mut"):
            recv = _lower_expr(recv_node["expr"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
        else:
            recv = _lower_expr(recv_node, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
        recv_ty = recv_node.get("ty", "")
        if recv_ty.startswith("&mut "):
            recv_ty = recv_ty[5:]
        is_str = recv_ty in ("str", "String", "std::string::String", "alloc::string::String", "&str")
        is_vec = parse_vec_type(recv_ty) is not None
        is_slice = parse_slice_type(recv_ty) is not None
        is_map = parse_map_type(recv_ty) is not None
        is_set = parse_set_type(recv_ty) is not None
        args = [_lower_expr(a, known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params) for a in node["args"]]
        if meth == "count" and not args and recv_node.get("kind") == "method_call" and recv_node.get("method") == "chars" and not recv_node.get("args"):
            inner_s = _lower_expr(recv_node["recv"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params, struct_defs, mut_fn_params)
            return f"_str_chars({inner_s}).len()"
        if meth == "split_at" and len(args) == 1 and (is_slice or is_vec or recv_ty in ("&[u8]", "[u8]")):
            return (
                "{\n"
                f"    let _sp = {recv}\n"
                f"    let _mid = {args[0]}\n"
                "    (_sp[0u64.._mid], _sp[_mid.._sp.len()])\n"
                "}"
            )
        if meth == "len" and not args:
            return f"{recv}.len()"
        if meth == "is_empty" and not args and (is_str or recv_ty in ("&[u8]", "[u8]") or is_vec or is_slice or is_map or is_set):
            return f"({recv}.len() == 0u64)"
        if is_str:
            arg0_ty = node["args"][0].get("ty", "") if node["args"] else ""
            arg0_is_str = arg0_ty in ("str", "String", "std::string::String", "alloc::string::String", "&str")
            raw0 = node["args"][0] if node["args"] else None
            pat0_s: str | None = None
            if raw0 is not None:
                if arg0_is_str:
                    pat0_s = args[0]
                elif raw0.get("ty") == "char" and raw0.get("kind") == "lit":
                    ch = chr(int(raw0["value"]))
                    pat0_s = (
                        f'"\\u{{{ord(ch):04x}}}"'
                        if ord(ch) < 0x20 and ch not in ("\n", "\r", "\t")
                        else json.dumps(ch, ensure_ascii=False)
                    )
            if meth in ("starts_with", "ends_with", "contains") and len(args) == 1 and pat0_s is not None:
                return f"{recv}.{meth}({pat0_s})"
            if meth == "strip_prefix" and len(args) == 1 and pat0_s is not None:
                return (
                    "{\n"
                    f"    let _s = {recv}\n"
                    f"    let _p = {pat0_s}\n"
                    "    let _r: Option<str> = if _s.starts_with(_p) { .Some(_s[_p.len().._s.len()].clone()) } else { .None }\n"
                    "    _r\n"
                    "}"
                )
            if meth == "strip_suffix" and len(args) == 1 and pat0_s is not None:
                return (
                    "{\n"
                    f"    let _s = {recv}\n"
                    f"    let _p = {pat0_s}\n"
                    "    let _r: Option<str> = if _s.ends_with(_p) { .Some(_s[0u64..(_s.len() - _p.len())].clone()) } else { .None }\n"
                    "    _r\n"
                    "}"
                )
            if meth == "trim" and not args:
                return f"_str_trim({recv})"
            if meth == "trim_ascii" and not args:
                return f"{recv}.trim().clone()"
            if meth in ("as_str", "to_string") and not args:
                return recv
            if meth == "to_owned" and not args:
                return f"{recv}.clone()"
            if meth == "push_str" and len(args) == 1 and arg0_is_str:
                return f"{recv}.push({args[0]})"
            if meth == "clear" and not args:
                return f'{recv} = ""'
            if meth == "as_bytes" and not args:
                return f"std.bytes.of_str({recv}).view_of()"
            if meth == "is_ascii" and not args:
                return f"_str_is_ascii({recv})"
            if meth == "eq_ignore_ascii_case" and len(args) == 1 and arg0_is_str:
                return f"_str_eq_ignore_ascii_case({recv}, {args[0]})"
            if meth == "lines" and not args:
                return f"_str_lines({recv})"
            if meth == "parse" and not args:
                pt = _parse_int_target(node.get("ty", ""))
                if pt is not None:
                    return f"_parse_{pt}({recv})"
            if meth == "find" and len(args) == 1 and pat0_s is not None:
                return f"_str_find({recv}, {pat0_s})"
            if meth in ("replace", "trim_end_matches", "trim_start_matches"):
                raw0 = node["args"][0] if node["args"] else None
                pat_s: str | None = None
                if raw0 is not None:
                    if arg0_is_str:
                        pat_s = args[0]
                    elif raw0.get("ty") == "char" and raw0.get("kind") == "lit":
                        ch = chr(int(raw0["value"]))
                        pat_s = (
                            f'"\\u{{{ord(ch):04x}}}"'
                            if ord(ch) < 0x20 and ch not in ("\n", "\r", "\t")
                            else json.dumps(ch, ensure_ascii=False)
                        )
                if pat_s is not None:
                    if meth == "replace" and len(args) == 2:
                        arg1_ty = node["args"][1].get("ty", "")
                        if arg1_ty in ("str", "String", "std::string::String", "alloc::string::String", "&str"):
                            return f"_str_replace({recv}, {pat_s}, {args[1]})"
                    elif meth == "trim_end_matches" and len(args) == 1:
                        return f"_str_trim_end_matches({recv}, {pat_s})"
                    elif meth == "trim_start_matches" and len(args) == 1:
                        return f"_str_trim_start_matches({recv}, {pat_s})"
        if recv_ty == "char" and not args:
            if meth == "is_whitespace":
                return f"_char_is_whitespace({recv})"
            if meth == "is_control":
                return f"(({recv} <= 31u32) || ({recv} >= 127u32 && {recv} <= 159u32))"
            if meth == "is_ascii":
                return f"({recv} <= 127u32)"
            if meth == "is_ascii_digit":
                return f"({recv} >= 48u32 && {recv} <= 57u32)"
            if meth == "is_ascii_alphabetic":
                return f"(({recv} >= 65u32 && {recv} <= 90u32) || ({recv} >= 97u32 && {recv} <= 122u32))"
            if meth == "is_ascii_alphanumeric":
                return f"(({recv} >= 48u32 && {recv} <= 57u32) || ({recv} >= 65u32 && {recv} <= 90u32) || ({recv} >= 97u32 && {recv} <= 122u32))"
            if meth == "is_ascii_whitespace":
                return f"({recv} == 32u32 || {recv} == 9u32 || {recv} == 10u32 || {recv} == 12u32 || {recv} == 13u32)"
        if meth == "to_string" and not args and (recv_ty in _INT_TYPES or recv_ty == "bool"):
            return f"std.text.show({recv})"
        if meth == "contains_key" and len(args) == 1 and is_map:
            return f"{recv}.contains({args[0]})"
        if meth == "get" and len(args) == 1 and is_map:
            return f"{recv}.lookup({args[0]})"
        if meth == "insert" and len(args) == 2 and is_map:
            return f"{recv}.replace(move {args[0]}, move {args[1]})"
        if meth == "remove" and len(args) == 1 and (is_map or is_set):
            return f"{recv}.remove({args[0]})"
        if meth == "insert" and len(args) == 1 and is_set:
            return f"{recv}.insert(move {args[0]})"
        if meth == "contains" and len(args) == 1 and (is_vec or is_set):
            return f"{recv}.contains({args[0]})"
        if meth == "clear" and not args and (is_vec or is_map or is_set):
            return f"{recv}.clear()"
        if meth == "first" and not args and (is_vec or is_slice):
            if is_vec:
                return f"{recv}.get_cloned(0u64)"
            return f"_slice_first({recv})"
        if meth == "last" and not args and (is_vec or is_slice):
            res_ty = _check_ty(node["ty"], known_types, type_params=type_params)
            if is_vec:
                return (
                    "{\n"
                    f"    let _v = {recv}\n"
                    f"    let _r: {res_ty} = if _v.len() == 0u64 {{ .None }} else {{ _v.get_cloned(_v.len() - 1u64) }}\n"
                    "    _r\n"
                    "}"
                )
            return (
                "{\n"
                f"    let _s = {recv}\n"
                f"    let _r: {res_ty} = if _s.len() == 0u64 {{ .None }} else {{ .Some(_s[_s.len() - 1u64]) }}\n"
                "    _r\n"
                "}"
            )
        if meth == "pop" and not args and is_vec:
            res_ty = _check_ty(node["ty"], known_types, type_params=type_params)
            return (
                "{\n"
                f"    let _r: {res_ty} = try {{ .Some({recv}.pop()?) }} catch {{ std.NotFound {{ .. }} => .None }}\n"
                "    _r\n"
                "}"
            )
        if meth == "extend_from_slice" and len(args) == 1 and is_vec:
            return (
                "{\n"
                f"    let _s = {args[0]}\n"
                "    let _i = 0u64\n"
                "    let _n = _s.len()\n"
                "    while _i < _n {\n"
                f"        {recv}.push(_s[_i])\n"
                "        _i = _i + 1u64\n"
                "    }\n"
                "}"
            )
        if meth == "starts_with" and len(args) == 1 and (is_vec or is_slice):
            arg0_ty = node["args"][0].get("ty", "") if node["args"] else ""
            if is_slice and parse_slice_type(arg0_ty) is not None:
                return (
                    "{\n"
                    f"    let _a = {recv}\n"
                    f"    let _b = {args[0]}\n"
                    "    let _n = _b.len()\n"
                    "    if _n > _a.len() { false } else { _a[0u64.._n] == _b }\n"
                    "}"
                )
            return (
                "{\n"
                f"    let _a = {recv}\n"
                f"    let _b = {args[0]}\n"
                "    let _n = _b.len()\n"
                "    if _n > _a.len() {\n"
                "        false\n"
                "    } else {\n"
                "        let _ok = true\n"
                "        let _i = 0u64\n"
                "        while _i < _n {\n"
                "            if _a[_i] != _b[_i] { _ok = false; break }\n"
                "            _i = _i + 1u64\n"
                "        }\n"
                "        _ok\n"
                "    }\n"
                "}"
            )
        if meth == "ends_with" and len(args) == 1 and (is_vec or is_slice):
            arg0_ty = node["args"][0].get("ty", "") if node["args"] else ""
            if is_slice and parse_slice_type(arg0_ty) is not None:
                return (
                    "{\n"
                    f"    let _a = {recv}\n"
                    f"    let _b = {args[0]}\n"
                    "    let _n = _b.len()\n"
                    "    let _an = _a.len()\n"
                    "    if _n > _an { false } else { _a[(_an - _n).._an] == _b }\n"
                    "}"
                )
            return (
                "{\n"
                f"    let _a = {recv}\n"
                f"    let _b = {args[0]}\n"
                "    let _n = _b.len()\n"
                "    if _n > _a.len() {\n"
                "        false\n"
                "    } else {\n"
                "        let _off = _a.len() - _n\n"
                "        let _ok = true\n"
                "        let _i = 0u64\n"
                "        while _i < _n {\n"
                "            if _a[_off + _i] != _b[_i] { _ok = false; break }\n"
                "            _i = _i + 1u64\n"
                "        }\n"
                "        _ok\n"
                "    }\n"
                "}"
            )
        if meth == "as_ref" and not args and recv_ty in type_params:
            return recv
        if meth in ("to_le_bytes", "to_be_bytes") and not args and recv_ty in ("u16", "u32", "u64", "i16", "i32", "i64"):
            bits = int(recv_ty[1:])
            nbytes = bits // 8
            ut = f"u{bits}"
            val_expr = f"({recv}).to_{ut}()" if recv_ty.startswith("i") else recv
            shifts = [8 * i for i in range(nbytes)] if meth == "to_le_bytes" else [8 * (nbytes - 1 - i) for i in range(nbytes)]
            parts = [
                (f"(({val_expr} >> {sh}{ut}) & 255{ut}).to_u8()" if sh > 0 else f"({val_expr} & 255{ut}).to_u8()")
                for sh in shifts
            ]
            return "[" + ", ".join(parts) + "]"
        if meth in ("to_le", "from_le") and not args and recv_ty in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize", "usize"):
            return recv
        if meth in ("to_be", "from_be", "swap_bytes") and not args and recv_ty in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize", "usize"):
            if recv_ty in ("i8", "u8"):
                return recv
            return f"({recv}).swap_bytes()"
        if meth in ("rotate_left", "rotate_right") and len(args) == 1 and recv_ty in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize", "usize"):
            recv_norm = "u64" if recv_ty == "usize" else ("i64" if recv_ty == "isize" else recv_ty)
            arg0_raw = node["args"][0].get("ty", "u32")
            arg0_norm = "u64" if arg0_raw == "usize" else ("i64" if arg0_raw == "isize" else arg0_raw)
            sh_expr = args[0] if arg0_norm == recv_norm else f"({args[0]}).to_{recv_norm}()"
            return f"({recv}).{meth}({sh_expr})"
        if meth == "into" and not args:
            res_ty = node.get("ty", "")
            if res_ty in ("str", "String", "std::string::String", "alloc::string::String") and (
                recv_ty in ("str", "String", "std::string::String", "alloc::string::String", "&str") or recv_ty in type_params
            ):
                return f"{recv}.clone()"
            if res_ty in _INT_TYPES and recv_ty in _INT_TYPES:
                return recv if res_ty == recv_ty else f"({recv}).to_{res_ty}()"
        if meth == "clone" and not args and (is_vec or is_str):
            return f"{recv}.clone()"
        if meth == "get" and len(args) == 1 and (is_vec or is_slice):
            if is_vec:
                return f"{recv}.get_cloned({args[0]})"
            return f"_slice_get({recv}, {args[0]})"
        if meth == "push" and len(args) == 1 and is_vec:
            return f"{recv}.push(move {args[0]})"
        if meth == "as_slice" and not args and is_vec:
            return recv
        if meth in ("copied", "cloned") and not args and parse_option_type(recv_ty) is not None:
            return recv
        if meth == "min" and len(args) == 1:
            return f"std.num.min({recv}, {args[0]})"
        if meth == "max" and len(args) == 1:
            return f"std.num.max({recv}, {args[0]})"
        if meth == "saturating_sub" and len(args) == 1 and node["ty"] in ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "isize", "usize"):
            nty = "u64" if node["ty"] == "usize" else ("i64" if node["ty"] == "isize" else node["ty"])
            return f"_sat_sub_{nty}({recv}, {args[0]})"
        if meth == "extend" and len(args) == 1 and is_vec:
            arg0_ty = node["args"][0].get("ty", "")
            if parse_vec_type(arg0_ty) is not None or parse_slice_type(arg0_ty) is not None:
                return (
                    "{\n"
                    f"    let _src = {args[0]}\n"
                    "    let _en = _src.len()\n"
                    "    let _ei = 0u64\n"
                    "    while _ei < _en {\n"
                    f"        {recv}.push(move _src[_ei].clone())\n"
                    "        _ei = _ei + 1u64\n"
                    "    }\n"
                    "}"
                )
        if meth == "retain" and len(node["args"]) == 1 and is_vec and node["args"][0].get("kind") == "closure":
            vec_inner = parse_vec_type(recv_ty) or ""
            vec_bty = "str" if vec_inner in ("str", "String", "std::string::String", "alloc::string::String") else vec_inner
            pred_s = _lower_closure_inline(node["args"][0], ["_ret_el"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
            return (
                "{\n"
                f"    let _keep = Vec.new<{vec_bty}>()\n"
                f"    let _rn = {recv}.len()\n"
                "    let _ri = 0u64\n"
                "    while _ri < _rn {\n"
                f"        let _ret_el = {recv}[_ri].clone()\n"
                f"        if {pred_s} {{ _keep.push(move _ret_el) }}\n"
                "        _ri = _ri + 1u64\n"
                "    }\n"
                f"    {recv} = _keep\n"
                "}"
            )
        if meth == "contains" and len(args) == 1 and recv_ty in ("&[u8]", "[u8]"):
            return f"_slice_contains_u8({recv}, {args[0]})"
        if meth in ("wrapping_mul", "wrapping_add", "wrapping_sub") and len(args) == 1 and node["ty"] in _INT_TYPES:
            return f"_{meth}_{node['ty']}({recv}, {args[0]})"
        recv_base = recv_ty.split("<", 1)[0]
        if f"{recv_base}.{meth}" in fn_map:
            mfn = fn_map[f"{recv_base}.{meth}"]
            flags = (moved_fn_params or {}).get(mfn) or []
            m_map = mut_fn_params if mut_fn_params is not None else getattr(_THREAD_CTX, "mut_fn_params", {})
            mflags = m_map.get(mfn) or []
            raw_all = [recv, *args]
            all_args = ", ".join(
                (f"move {a}" if i < len(flags) and flags[i] else (f"mut {a}" if i > 0 and i < len(mflags) and mflags[i] else a))
                for i, a in enumerate(raw_all)
            )
            return f"{mfn}({all_args})"
        raise Problem(f"unsupported method call {meth}")
    if kind == "assign_op":
        op = node["op"].removesuffix("=")
        if op not in _BIN_OPS:
            raise Problem(f"unsupported assign op {node['op']}")
        lhs = _lower_expr(node["lhs"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        rhs = _lower_expr(node["rhs"], known_types, known_enums, fn_map, allow_enums, type_params, moved_fn_params)
        if op in ("<<", ">>"):
            raw_lty = node["lhs"].get("ty", "")
            raw_rty = node["rhs"].get("ty", raw_lty)
            lty = "u64" if raw_lty == "usize" else ("i64" if raw_lty == "isize" else raw_lty)
            rty = "u64" if raw_rty == "usize" else ("i64" if raw_rty == "isize" else raw_rty)
            if lty in _INT_TYPES and rty in _INT_TYPES and rty != lty:
                bits = int(lty[1:])
                rnode = node["rhs"]
                if rnode.get("kind") == "lit" and not isinstance(rnode.get("value"), bool):
                    try:
                        k = int(rnode["value"])
                        if 0 <= k < bits:
                            return f"{lhs} = ({lhs} {op} {k}{lty})"
                    except (TypeError, ValueError):
                        pass
                cond = f"_sh < 0{rty} || _sh >= {bits}{rty}" if rty.startswith("i") else f"_sh >= {bits}{rty}"
                return (
                    "{\n"
                    f"    let _sh = {rhs}\n"
                    f"    if {cond} {{ {lhs} = ({lhs} {op} {bits}{lty}) }} else {{ {lhs} = ({lhs} {op} (_sh).to_{lty}()) }}\n"
                    "}"
                )
        return f"{lhs} = ({lhs} {op} {rhs})"
    raise Problem(f"unsupported expression kind {kind}")


def lower_rust_ir_to_blood(ir: dict[str, Any], *, allow_enums: bool = True) -> dict[str, Any]:
    """Lower compiler-extracted Rust IR to Blood source code + per-item status."""
    known_structs: set[str] = set()
    known_enums: dict[str, dict[str, Any]] = {}
    blocked_items: list[dict[str, str]] = []
    decls: list[str] = []

    non_copy_structs: set[str] = set()
    non_copy_enums: set[str] = set()
    pending_types: list[tuple[str, dict[str, Any]]] = []
    for st in ir.get("structs", []):
        if st.get("blocked_reason"):
            blocked_items.append({"kind": "struct", "name": st["name"], "reason": st["blocked_reason"]})
        else:
            pending_types.append(("struct", st))
    if allow_enums:
        for en in ir.get("enums", []):
            if en.get("blocked_reason"):
                blocked_items.append({"kind": "enum", "name": en["name"], "reason": en["blocked_reason"]})
            else:
                pending_types.append(("enum", en))
    else:
        for en in ir.get("enums", []):
            blocked_items.append({"kind": "enum", "name": en["name"], "reason": "enums not enabled in this pass"})

    def _is_non_copy_field(fty: str) -> bool:
        return (
            fty == "str"
            or fty in non_copy_structs
            or fty in non_copy_enums
            or parse_vec_type(fty) is not None
            or parse_slice_type(fty) is not None
            or parse_map_type(fty) is not None
            or parse_set_type(fty) is not None
            or parse_box_type(fty) is not None
        )

    def _try_lower_type_item(kind: str, item: dict[str, Any], known_so_far: set[str]) -> str | None:
        if kind == "struct":
            st_tps = item.get("type_params") or []
            st_tp_names = frozenset(tp["name"] for tp in st_tps)
            fields_src = []
            is_copy = not st_tps
            has_collection = False
            for f in item["fields"]:
                fty = _check_ty(f["ty"], known_so_far, type_params=st_tp_names)
                is_col = (
                    parse_vec_type(fty) is not None
                    or parse_slice_type(fty) is not None
                    or parse_map_type(fty) is not None
                    or parse_set_type(fty) is not None
                )
                if _is_non_copy_field(fty):
                    is_copy = False
                if is_col:
                    has_collection = True
                vis = "pub " if f.get("public") else ""
                fields_src.append(f"    {vis}{_blood_ident(f['name'])}: {fty}")
            known_structs.add(item["name"])
            if not is_copy:
                non_copy_structs.add(item["name"])
            vis = "pub " if item.get("public") else ""
            derive = "@derive(Copy, std.Eq, std.Show)" if is_copy else ("@derive(std.Eq)" if (st_tps or has_collection) else "@derive(std.Eq, std.Show)")
            tp_str = _format_type_params(st_tps)
            return f"{derive}\n{vis}struct {item['name']}{tp_str} {{\n" + "\n".join(fields_src) + "\n}"
        else:
            en_tps = item.get("type_params") or []
            en_tp_names = frozenset(tp["name"] for tp in en_tps)
            vars_src = []
            is_copy = not en_tps
            for v in item["variants"]:
                if v["kind"] == "unit":
                    vars_src.append(f"    {v['name']}")
                elif v["kind"] == "tuple":
                    ftys_list = []
                    for f in v["fields"]:
                        fty = _check_ty(f["ty"], known_so_far, type_params=en_tp_names)
                        if _is_non_copy_field(fty):
                            is_copy = False
                        ftys_list.append(fty)
                    vars_src.append(f"    {v['name']}({', '.join(ftys_list)})")
                else:
                    fs_list = []
                    for f in v["fields"]:
                        fty = _check_ty(f["ty"], known_so_far, type_params=en_tp_names)
                        if _is_non_copy_field(fty):
                            is_copy = False
                        fs_list.append(f"{f['name']}: {fty}")
                    vars_src.append(f"    {v['name']} {{ {', '.join(fs_list)} }}")
            known_enums[item["name"]] = item
            if not is_copy:
                non_copy_enums.add(item["name"])
            vis = "pub " if item.get("public") else ""
            derive = "@derive(Copy, std.Eq)" if is_copy else "@derive(std.Eq)"
            tp_str = _format_type_params(en_tps)
            return f"{derive}\n{vis}enum {item['name']}{tp_str} {{\n" + "\n".join(vars_src) + "\n}"

    while pending_types:
        next_pending: list[tuple[str, dict[str, Any]]] = []
        progressed = False
        # Allow self-references through Box<T> by including pending names on recursive pass.
        known_so_far = known_structs | set(known_enums.keys())
        for kind, item in pending_types:
            try:
                decl = _try_lower_type_item(kind, item, known_so_far)
                if decl:
                    decls.append(decl)
                progressed = True
            except Problem:
                next_pending.append((kind, item))
            except Exception as exc:
                blocked_items.append({"kind": kind, "name": item.get("name", "<unknown>"), "reason": f"internal converter error ({type(exc).__name__}): {exc}"})
                progressed = True
        if not progressed:
            # Second chance: allow Box<Self> / mutually recursive types that reference pending names.
            pending_names = {it["name"] for _, it in next_pending if it.get("name")}
            speculative_known = known_so_far | pending_names
            # Verify every non-Box reference is actually valid before accepting recursive types.
            for kind, item in next_pending:
                tps = item.get("type_params") or []
                tp_names = frozenset(tp["name"] for tp in tps)
                all_ftys = (
                    [f["ty"] for f in item.get("fields", [])]
                    if kind == "struct"
                    else [f["ty"] for v in item.get("variants", []) for f in v.get("fields", [])]
                )
                has_boxed_rec = any(parse_box_type(ft) is not None for ft in all_ftys)
                if has_boxed_rec:
                    try:
                        decl = _try_lower_type_item(kind, item, speculative_known)
                        if decl:
                            decls.append(decl)
                        progressed = True
                        continue
                    except Problem:
                        pass
                try:
                    for ft in all_ftys:
                        _check_ty(ft, known_so_far, type_params=tp_names)
                except Problem as exc:
                    reason = str(exc)
                    rec_dep = ""
                    if reason.startswith("unsupported Rust type "):
                        dep = reason[len("unsupported Rust type "):].strip()
                        if dep in pending_names:
                            rec_dep = dep
                    entry: dict[str, Any] = {"kind": kind, "name": item["name"], "reason": reason}
                    if rec_dep:
                        entry["blocked_by"] = rec_dep
                    blocked_items.append(entry)
                except Exception as exc:
                    blocked_items.append({"kind": kind, "name": item.get("name", "<unknown>"), "reason": f"internal converter error ({type(exc).__name__}): {exc}"})
            if not progressed:
                break
            pending_types = [
                (k, it) for k, it in next_pending
                if it["name"] not in known_structs and it["name"] not in known_enums
            ]
            # Avoid looping infinitely if remaining items are still blocked.
            if len(pending_types) == len(next_pending):
                break
            continue
        pending_types = next_pending

    known_types = known_structs | set(known_enums.keys())
    struct_defs = {st["name"]: st for st in ir.get("structs", []) if st["name"] in known_structs}
    fn_map: dict[str, str] = {}
    moved_fn_params: dict[str, list[bool]] = {}
    mut_fn_params: dict[str, list[bool]] = {}
    _THREAD_CTX.struct_defs = struct_defs
    _THREAD_CTX.mut_fn_params = mut_fn_params
    _THREAD_CTX.fn_map = fn_map
    _THREAD_CTX.custom_default_types = frozenset(
        {m["type"] for m in ir.get("methods", []) if m.get("name") == "default"}
        | set(ir.get("custom_default_types") or [])
    )
    for fn in ir.get("functions", []):
        if not fn.get("blocked_reason"):
            fpath = fn.get("path") or fn["name"]
            sym = f"port_{fpath.replace('::', '__')}"
            fn_map[fpath.replace("::", ".")] = sym
            fn_map.setdefault(fn["name"], sym)
    for m in ir.get("methods", []):
        if not m.get("blocked_reason"):
            mfull = f"{m['type']}.{m['name']}"
            fn_map.setdefault(mfull, mfull)
            if m.get("path"):
                fn_map.setdefault(m["path"].replace("::", "."), mfull)
    for m in ir.get("methods", []):
        if not m.get("blocked_reason"):
            fn_map[f"{m['type']}.{m['name']}"] = f"{m['type']}.{m['name']}"
    emitted_fns: dict[str, dict[str, Any]] = {}
    fn_decls: list[str] = []

    for fn in ir.get("functions", []):
        name = fn["name"]
        fpath = fn.get("path") or name
        if fn.get("blocked_reason"):
            blocked_items.append({"kind": "fn", "name": fpath, "reason": fn["blocked_reason"]})
            continue
        mono_tps, tps = _extract_monomorph_params(fn.get("type_params"))
        tp_names = frozenset(tp["name"] for tp in tps)
        lower_tp_names = tp_names | set(mono_tps.keys())
        non_copy_tps = {tp["name"] for tp in tps if "Copy" not in (tp.get("bounds") or [])}
        try:
            if tps and fn.get("result_is_ref"):
                raise Problem("generic reference return unsupported")
            params = []
            orig_params = []
            mut_ref_flags = []
            mut_shadows = []
            for p in fn["params"]:
                raw_pty = mono_tps[p["ty"]][0] if p["ty"] in mono_tps else p["ty"]
                is_mut_ref = raw_pty.startswith("&mut ")
                if is_mut_ref:
                    raw_pty = raw_pty[5:].strip()
                pty = _check_ty(raw_pty, known_types, type_params=tp_names)
                params.append((p["name"], pty, bool(p.get("is_ref"))))
                orig_params.append(mono_tps[p["ty"]][1] if p["ty"] in mono_tps else p.get("orig_ty", p["ty"]))
                mut_ref_flags.append(is_mut_ref)
                if p.get("mut_param"):
                    mut_shadows.append(f"let {p['name']}: {pty} = {p['name']}")
            ret = _check_ty(fn["result"], known_types, type_params=tp_names)
            moved_names = _collect_moved_locals(fn["body"], in_move_pos=True)
            moved_flags = [
                bool(
                    (non_copy_tps and pn in moved_names and _mentions_any_type_param(pt, non_copy_tps))
                    or (not is_ref and not mrf and pn in moved_names and _is_non_copy_blood_ty(pt, non_copy_structs, non_copy_enums))
                )
                for (pn, pt, is_ref), mrf in zip(params, mut_ref_flags)
            ]
            if any(is_ref and mv for (_, _, is_ref), mv in zip(params, moved_flags)):
                raise Problem("generic borrowed parameter cannot be moved in Blood without changing semantics")
            symbol = f"port_{fpath.replace('::', '__')}"
            mut_fn_params[symbol] = mut_ref_flags
            body_src = _lower_expr(fn["body"], known_types, known_enums, fn_map, allow_enums, lower_tp_names, moved_fn_params, struct_defs, mut_fn_params)
            if not body_src.startswith("{"):
                body_src = "{\n    " + body_src + "\n}"
            if mut_shadows:
                body_src = "{\n    " + "\n    ".join(mut_shadows) + "\n    " + body_src[1:].lstrip()
            sig_params = ", ".join(
                f"{'mut ' if mrf else ('move ' if mv else '')}{pn}: {'[u8]' if pt == '&[u8]' else pt}"
                for (pn, pt, _), mv, mrf in zip(params, moved_flags, mut_ref_flags)
            )
            moved_fn_params[symbol] = moved_flags
            tp_str = _format_type_params(tps)
            ret_sig = ret.replace("&[u8]", "[u8]")
            fn_decls.append(f"pub fn {symbol}{tp_str}({sig_params}) -> {ret_sig} {body_src}")
            entry = {
                "name": name,
                "path": fpath,
                "public": bool(fn.get("public", False)),
                "symbol": symbol,
                "params": [pt for _, pt, _ in params],
                "orig_params": orig_params,
                "mut_ref_params": mut_ref_flags,
                "result": ret,
                "type_params": tps,
                "moved_params": moved_flags,
            }
            emitted_fns.setdefault(name, entry)
            emitted_fns[fpath] = entry
        except Problem as exc:
            blocked_items.append({"kind": "fn", "name": fpath, "reason": str(exc)})
        except Exception as exc:
            blocked_items.append({"kind": "fn", "name": fpath, "reason": f"internal converter error ({type(exc).__name__}): {exc}"})

    blood_code = "\n\n".join(decls + fn_decls) + "\n"
    if "_str_chars(" in blood_code:
        helper = (
            "priv fn _str_chars(s: str) -> Vec<u32> {\n"
            "    let b: Vec<u8> = std.bytes.of_str(s)\n"
            "    let out = Vec.new<u32>()\n"
            "    let i: u64 = 0u64\n"
            "    let n: u64 = b.len()\n"
            "    while i < n {\n"
            "        let b0: u32 = b[i].to_u32()\n"
            "        if b0 < 128u32 {\n"
            "            out.push(b0)\n"
            "            i = i + 1u64\n"
            "        } else if b0 < 224u32 && (i + 1u64) < n {\n"
            "            let cp: u32 = ((b0 & 31u32) << 6u32) | (b[i + 1u64].to_u32() & 63u32)\n"
            "            out.push(cp)\n"
            "            i = i + 2u64\n"
            "        } else if b0 < 240u32 && (i + 2u64) < n {\n"
            "            let cp: u32 = ((b0 & 15u32) << 12u32) | ((b[i + 1u64].to_u32() & 63u32) << 6u32) | (b[i + 2u64].to_u32() & 63u32)\n"
            "            out.push(cp)\n"
            "            i = i + 3u64\n"
            "        } else if (i + 3u64) < n {\n"
            "            let cp: u32 = ((b0 & 7u32) << 18u32) | ((b[i + 1u64].to_u32() & 63u32) << 12u32) | ((b[i + 2u64].to_u32() & 63u32) << 6u32) | (b[i + 3u64].to_u32() & 63u32)\n"
            "            out.push(cp)\n"
            "            i = i + 4u64\n"
            "        } else {\n"
            "            i = i + 1u64\n"
            "        }\n"
            "    }\n"
            "    out\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_str_is_ascii(" in blood_code:
        helper = (
            "priv fn _str_is_ascii(s: str) -> bool {\n"
            "    let b: Vec<u8> = std.bytes.of_str(s)\n"
            "    let i: u64 = 0u64\n"
            "    while i < b.len() {\n"
            "        if b[i] >= 128u8 { return false }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    true\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_str_eq_ignore_ascii_case(" in blood_code:
        helper = (
            "priv fn _str_eq_ignore_ascii_case(a: str, b: str) -> bool {\n"
            "    let ba: Vec<u8> = std.bytes.of_str(a)\n"
            "    let bb: Vec<u8> = std.bytes.of_str(b)\n"
            "    if ba.len() != bb.len() { return false }\n"
            "    let i: u64 = 0u64\n"
            "    while i < ba.len() {\n"
            "        let ca: u8 = if ba[i] >= 65u8 && ba[i] <= 90u8 { ba[i] + 32u8 } else { ba[i] }\n"
            "        let cb: u8 = if bb[i] >= 65u8 && bb[i] <= 90u8 { bb[i] + 32u8 } else { bb[i] }\n"
            "        if ca != cb { return false }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    true\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_slice_contains_u8(" in blood_code:
        helper = (
            "priv fn _slice_contains_u8(s: [u8], target: u8) -> bool {\n"
            "    let i: u64 = 0u64\n"
            "    while i < s.len() {\n"
            "        if s[i] == target { return true }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    false\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    emitted_methods: dict[str, dict[str, Any]] = {}
    for m in ir.get("methods", []):
        mtype = m["type"]
        mname = m["name"]
        full = f"{mtype}.{mname}"
        if m.get("blocked_reason"):
            blocked_items.append({"kind": "method", "name": full, "reason": m["blocked_reason"]})
            continue
        if mtype not in known_types:
            blocked_items.append({"kind": "method", "name": full, "reason": f"receiver type {mtype} is blocked"})
            continue
        mono_tps, tps = _extract_monomorph_params(m.get("type_params"))
        tp_names = frozenset(tp["name"] for tp in tps)
        lower_tp_names = tp_names | set(mono_tps.keys())
        non_copy_tps = {tp["name"] for tp in tps if "Copy" not in (tp.get("bounds") or [])}
        try:
            if tps and m.get("result_is_ref"):
                raise Problem("generic reference return unsupported")
            params = []
            orig_params = []
            mut_ref_flags = []
            mut_shadows = []
            for p in m["params"]:
                raw_pty = mono_tps[p["ty"]][0] if p["ty"] in mono_tps else p["ty"]
                is_mut_ref = raw_pty.startswith("&mut ")
                if is_mut_ref:
                    raw_pty = raw_pty[5:].strip()
                pty = _check_ty(raw_pty, known_types, type_params=tp_names)
                pname = "me" if p["name"] == "self" else p["name"]
                params.append((pname, pty, bool(p.get("is_ref"))))
                orig_params.append(mono_tps[p["ty"]][1] if p["ty"] in mono_tps else p.get("orig_ty", p["ty"]))
                mut_ref_flags.append(is_mut_ref)
                if p.get("mut_param"):
                    mut_shadows.append(f"let {pname}: {pty} = {pname}")
            ret = _check_ty(m["result"], known_types, type_params=tp_names)
            moved_names = _collect_moved_locals(m["body"], in_move_pos=True)
            moved_flags = [
                bool(
                    (non_copy_tps and pn in moved_names and _mentions_any_type_param(pt, non_copy_tps))
                    or (not is_ref and not mrf and pn in moved_names and _is_non_copy_blood_ty(pt, non_copy_structs, non_copy_enums))
                )
                for (pn, pt, is_ref), mrf in zip(params, mut_ref_flags)
            ]
            if any(is_ref and mv for (_, _, is_ref), mv in zip(params, moved_flags)):
                raise Problem("generic borrowed parameter cannot be moved in Blood without changing semantics")
            mut_fn_params[full] = mut_ref_flags
            if ret == "str" and m.get("name") != "_tf_display" and m.get("result") not in ("String", "std::string::String", "alloc::string::String"):
                body_src = _lower_str_return(m["body"], known_types, known_enums, fn_map, allow_enums)
            else:
                body_src = _lower_expr(m["body"], known_types, known_enums, fn_map, allow_enums, lower_tp_names, moved_fn_params, struct_defs, mut_fn_params)
            if not body_src.startswith("{"):
                body_src = "{\n    " + body_src + "\n}"
            if mut_shadows:
                body_src = "{\n    " + "\n    ".join(mut_shadows) + "\n    " + body_src[1:].lstrip()
            sig_params = ", ".join(
                f"{'mut ' if mrf else ('move ' if mv else '')}{pn}: {'[u8]' if pt == '&[u8]' else pt}"
                for (pn, pt, _), mv, mrf in zip(params, moved_flags, mut_ref_flags)
            )
            moved_fn_params[full] = moved_flags
            tp_str = _format_type_params(tps)
            ret_sig = ret.replace("&[u8]", "[u8]")
            fn_decls.append(f"pub fn {full}{tp_str}({sig_params}) -> {ret_sig} {body_src}")
            emitted_methods[full] = {
                "name": full,
                "path": m.get("path", full),
                "public": bool(m.get("public", False)),
                "type": mtype,
                "method": mname,
                "symbol": full,
                "params": [pt for _, pt, _ in params],
                "orig_params": orig_params,
                "mut_ref_params": mut_ref_flags,
                "result": ret,
                "type_params": tps,
                "moved_params": moved_flags,
            }
        except Problem as exc:
            blocked_items.append({"kind": "method", "name": full, "reason": str(exc)})
        except Exception as exc:
            blocked_items.append({"kind": "method", "name": full, "reason": f"internal converter error ({type(exc).__name__}): {exc}"})

    blood_code = "\n\n".join(decls + fn_decls) + "\n"
    if "_str_chars(" in blood_code:
        helper = (
            "priv fn _str_chars(s: str) -> Vec<u32> {\n"
            "    let b: Vec<u8> = std.bytes.of_str(s)\n"
            "    let out = Vec.new<u32>()\n"
            "    let i: u64 = 0u64\n"
            "    let n: u64 = b.len()\n"
            "    while i < n {\n"
            "        let b0: u32 = b[i].to_u32()\n"
            "        if b0 < 128u32 {\n"
            "            out.push(b0)\n"
            "            i = i + 1u64\n"
            "        } else if b0 < 224u32 && (i + 1u64) < n {\n"
            "            let cp: u32 = ((b0 & 31u32) << 6u32) | (b[i + 1u64].to_u32() & 63u32)\n"
            "            out.push(cp)\n"
            "            i = i + 2u64\n"
            "        } else if b0 < 240u32 && (i + 2u64) < n {\n"
            "            let cp: u32 = ((b0 & 15u32) << 12u32) | ((b[i + 1u64].to_u32() & 63u32) << 6u32) | (b[i + 2u64].to_u32() & 63u32)\n"
            "            out.push(cp)\n"
            "            i = i + 3u64\n"
            "        } else if (i + 3u64) < n {\n"
            "            let cp: u32 = ((b0 & 7u32) << 18u32) | ((b[i + 1u64].to_u32() & 63u32) << 12u32) | ((b[i + 2u64].to_u32() & 63u32) << 6u32) | (b[i + 3u64].to_u32() & 63u32)\n"
            "            out.push(cp)\n"
            "            i = i + 4u64\n"
            "        } else {\n"
            "            i = i + 1u64\n"
            "        }\n"
            "    }\n"
            "    out\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_str_is_ascii(" in blood_code:
        helper = (
            "priv fn _str_is_ascii(s: str) -> bool {\n"
            "    let b: Vec<u8> = std.bytes.of_str(s)\n"
            "    let i: u64 = 0u64\n"
            "    while i < b.len() {\n"
            "        if b[i] >= 128u8 { return false }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    true\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_str_eq_ignore_ascii_case(" in blood_code:
        helper = (
            "priv fn _str_eq_ignore_ascii_case(a: str, b: str) -> bool {\n"
            "    let ba: Vec<u8> = std.bytes.of_str(a)\n"
            "    let bb: Vec<u8> = std.bytes.of_str(b)\n"
            "    if ba.len() != bb.len() { return false }\n"
            "    let i: u64 = 0u64\n"
            "    while i < ba.len() {\n"
            "        let ca: u8 = if ba[i] >= 65u8 && ba[i] <= 90u8 { ba[i] + 32u8 } else { ba[i] }\n"
            "        let cb: u8 = if bb[i] >= 65u8 && bb[i] <= 90u8 { bb[i] + 32u8 } else { bb[i] }\n"
            "        if ca != cb { return false }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    true\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_slice_contains_u8(" in blood_code:
        helper = (
            "priv fn _slice_contains_u8(s: [u8], target: u8) -> bool {\n"
            "    let i: u64 = 0u64\n"
            "    while i < s.len() {\n"
            "        if s[i] == target { return true }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    false\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_str_find(" in blood_code:
        blood_code = (
            "priv fn _str_find(s: str, pat: str) -> Option<u64> {\n"
            "    let n = s.len()\n"
            "    let pl = pat.len()\n"
            "    if pl == 0u64 { return .Some(0u64) }\n"
            "    if pl > n { return .None }\n"
            "    let lim = n - pl\n"
            "    let i = 0u64\n"
            "    while i <= lim {\n"
            "        let k = 0u64\n"
            "        let ok = true\n"
            "        while k < pl {\n"
            "            if s.byte(i + k) != pat.byte(k) { ok = false; break }\n"
            "            k = k + 1u64\n"
            "        }\n"
            "        if ok { return .Some(i) }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    .None\n"
            "}\n\n"
        ) + blood_code
    if "_str_lines(" in blood_code:
        blood_code = (
            "priv fn _str_lines(s: str) -> Vec<str> {\n"
            "    let out = Vec.new<str>()\n"
            "    let n = s.len()\n"
            "    let i = 0u64\n"
            "    let start = 0u64\n"
            "    while i < n {\n"
            "        if s.byte(i) == 10u8 {\n"
            "            let end = if i > start && s.byte(i - 1u64) == 13u8 { i - 1u64 } else { i }\n"
            "            out.push(move s[start..end].clone())\n"
            "            start = i + 1u64\n"
            "        }\n"
            "        i = i + 1u64\n"
            "    }\n"
            "    if start < n {\n"
            "        out.push(move s[start..n].clone())\n"
            "    }\n"
            "    out\n"
            "}\n\n"
        ) + blood_code
    if "_str_replace(" in blood_code:
        blood_code = (
            "priv fn _str_replace(s: str, a: str, b: str) -> str {\n"
            '    if a == "" {\n'
            '        let out = ""\n'
            "        out.push(b)\n"
            "        let i = 0u64\n"
            "        let n = s.len()\n"
            "        while i < n {\n"
            "            let c = s.byte(i)\n"
            "            let step = if c < 128u8 { 1u64 } else if c < 224u8 { 2u64 } else if c < 240u8 { 3u64 } else { 4u64 }\n"
            "            out.push(s[i..(i + step)])\n"
            "            out.push(b)\n"
            "            i = i + step\n"
            "        }\n"
            "        out\n"
            "    } else {\n"
            "        s.replace(a, b)\n"
            "    }\n"
            "}\n\n"
        ) + blood_code
    if "_str_trim_end_matches(" in blood_code:
        blood_code = (
            "priv fn _str_trim_end_matches(s: str, pat: str) -> str {\n"
            "    let end = s.len()\n"
            "    let pl = pat.len()\n"
            "    if pl == 0u64 { return s.clone() }\n"
            "    while end >= pl {\n"
            "        let k = 0u64\n"
            "        let ok = true\n"
            "        while k < pl {\n"
            "            if s.byte(end - pl + k) != pat.byte(k) { ok = false; break }\n"
            "            k = k + 1u64\n"
            "        }\n"
            "        if ok { end = end - pl } else { break }\n"
            "    }\n"
            "    s[0u64..end].clone()\n"
            "}\n\n"
        ) + blood_code
    if "_str_trim_start_matches(" in blood_code:
        blood_code = (
            "priv fn _str_trim_start_matches(s: str, pat: str) -> str {\n"
            "    let start = 0u64\n"
            "    let n = s.len()\n"
            "    let pl = pat.len()\n"
            "    if pl == 0u64 { return s.clone() }\n"
            "    while start + pl <= n {\n"
            "        let k = 0u64\n"
            "        let ok = true\n"
            "        while k < pl {\n"
            "            if s.byte(start + k) != pat.byte(k) { ok = false; break }\n"
            "            k = k + 1u64\n"
            "        }\n"
            "        if ok { start = start + pl } else { break }\n"
            "    }\n"
            "    s[start..n].clone()\n"
            "}\n\n"
        ) + blood_code
    if "_str_trim(" in blood_code:
        helper = (
            "priv fn _str_trim(s: str) -> str {\n"
            "    let b: Vec<u8> = std.bytes.of_str(s)\n"
            "    let n: u64 = b.len()\n"
            "    let start: u64 = 0u64\n"
            "    let end: u64 = n\n"
            "    while start < end {\n"
            "        let b0: u32 = b[start].to_u32()\n"
            "        let step: u64 = 1u64\n"
            "        let cp: u32 = b0\n"
            "        if b0 < 128u32 {\n"
            "            step = 1u64\n"
            "            cp = b0\n"
            "        } else if b0 < 224u32 && (start + 1u64) < end {\n"
            "            step = 2u64\n"
            "            cp = ((b0 & 31u32) << 6u32) | (b[start + 1u64].to_u32() & 63u32)\n"
            "        } else if b0 < 240u32 && (start + 2u64) < end {\n"
            "            step = 3u64\n"
            "            cp = ((b0 & 15u32) << 12u32) | ((b[start + 1u64].to_u32() & 63u32) << 6u32) | (b[start + 2u64].to_u32() & 63u32)\n"
            "        } else if (start + 3u64) < end {\n"
            "            step = 4u64\n"
            "            cp = ((b0 & 7u32) << 18u32) | ((b[start + 1u64].to_u32() & 63u32) << 12u32) | ((b[start + 2u64].to_u32() & 63u32) << 6u32) | (b[start + 3u64].to_u32() & 63u32)\n"
            "        }\n"
            "        if _char_is_whitespace(cp) { start = start + step } else { break }\n"
            "    }\n"
            "    while end > start {\n"
            "        let p: u64 = end - 1u64\n"
            "        while p > start && (b[p] & 192u8) == 128u8 {\n"
            "            p = p - 1u64\n"
            "        }\n"
            "        let b0: u32 = b[p].to_u32()\n"
            "        let cp: u32 = b0\n"
            "        if b0 < 128u32 {\n"
            "            cp = b0\n"
            "        } else if b0 < 224u32 && (p + 1u64) < end {\n"
            "            cp = ((b0 & 31u32) << 6u32) | (b[p + 1u64].to_u32() & 63u32)\n"
            "        } else if b0 < 240u32 && (p + 2u64) < end {\n"
            "            cp = ((b0 & 15u32) << 12u32) | ((b[p + 1u64].to_u32() & 63u32) << 6u32) | (b[p + 2u64].to_u32() & 63u32)\n"
            "        } else if (p + 3u64) < end {\n"
            "            cp = ((b0 & 7u32) << 18u32) | ((b[p + 1u64].to_u32() & 63u32) << 12u32) | ((b[p + 2u64].to_u32() & 63u32) << 6u32) | (b[p + 3u64].to_u32() & 63u32)\n"
            "        }\n"
            "        if _char_is_whitespace(cp) { end = p } else { break }\n"
            "    }\n"
            "    s[start..end].clone()\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_char_is_whitespace(" in blood_code:
        # Exact 25 Unicode White_Space code points dumped from rustc char::is_whitespace.
        helper = (
            "priv fn _char_is_whitespace(c: u32) -> bool {\n"
            "    (c >= 9u32 && c <= 13u32) || c == 32u32 || c == 133u32 || c == 160u32 "
            "|| c == 5760u32 || (c >= 8192u32 && c <= 8202u32) || c == 8232u32 "
            "|| c == 8233u32 || c == 8239u32 || c == 8287u32 || c == 12288u32\n"
            "}\n\n"
        )
        blood_code = helper + blood_code
    if "_slice_first(" in blood_code:
        blood_code = (
            "priv fn _slice_first<T: std.Clone>(s: [T]) -> Option<T> {\n"
            "    if s.len() == 0u64 { .None } else { .Some(s[0u64].clone()) }\n"
            "}\n\n"
        ) + blood_code
    if "_slice_get(" in blood_code:
        blood_code = (
            "priv fn _slice_get<T: std.Clone>(s: [T], i: u64) -> Option<T> {\n"
            "    if i < s.len() { .Some(s[i].clone()) } else { .None }\n"
            "}\n\n"
        ) + blood_code
    for pt in sorted(_PARSE_INT_BOUNDS):
        if f"_parse_{pt}(" in blood_code:
            blood_code = _blood_parse_int_helper(pt) + blood_code
    for wop, sym in (("wrapping_mul", "*"), ("wrapping_add", "+"), ("wrapping_sub", "-")):
        for wty in sorted(_INT_TYPES):
            if f"_{wop}_{wty}(" in blood_code:
                blood_code = f"@overflow(wrap)\npriv fn _{wop}_{wty}(a: {wty}, b: {wty}) -> {wty} {{ a {sym} b }}\n\n" + blood_code
    for uty in ("u8", "u16", "u32", "u64"):
        if f"_sat_sub_{uty}(" in blood_code:
            blood_code = f"priv fn _sat_sub_{uty}(a: {uty}, b: {uty}) -> {uty} {{ if a > b {{ a - b }} else {{ 0{uty} }} }}\n\n" + blood_code
    for sty, lo_lit, hi_lit in (
        ("i8", "(-128i8)", "127i8"),
        ("i16", "(-32768i16)", "32767i16"),
        ("i32", "(-2147483648i32)", "2147483647i32"),
        ("i64", "(-9223372036854775807i64 - 1i64)", "9223372036854775807i64"),
    ):
        if f"_sat_sub_{sty}(" in blood_code:
            blood_code = (
                f"priv fn _sat_sub_{sty}(a: {sty}, b: {sty}) -> {sty} {{\n"
                f"    if b > 0{sty} && a < ({lo_lit} + b) {{ {lo_lit} }}\n"
                f"    else if b < 0{sty} && a > ({hi_lit} + b) {{ {hi_lit} }}\n"
                "    else { a - b }\n"
                "}\n\n"
            ) + blood_code
    return {
        "blood_code": blood_code,
        "structs": sorted(known_structs),
        "enums": sorted(known_enums.keys()),
        "functions": emitted_fns,
        "methods": emitted_methods,
        "blocked": blocked_items,
    }
