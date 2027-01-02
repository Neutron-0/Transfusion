"""Whole-program HIR-to-Blood converter for std-only Rust CLI crates."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .core import atomic, mkdir, require
from .def_id_resolve import build_def_id_tables, merge_crate_irs, resolve_ir_node_by_def_id
from .hir_rewrites import apply_rewrites
from .std_table import STD_TABLE, lookup_std
from .rust_cli_check import check_cli_crate_scope, enrich_blocker
from .rust_cli_effects import (
    EFFECT_MAP as _EFFECT_MAP,
    annotate_mut_call_sites as _annotate_mut_call_sites,
    assemble_blood_program as _assemble_blood_program,
    compute_effects as _compute_effects,
    fix_ownership_patterns as _fix_ownership_patterns,
    fix_port_prefixes as _fix_port_prefixes,
    inject_effects_and_host as _inject_effects_and_host,
    relax_borrowed_str_moves as _relax_borrowed_str_moves,
    strip_stub_defs as _strip_stub_defs,
)
from .rust_ir import (
    DEFAULT_SANDBOX_IMAGE,
    RUSTC_IR_RS,
    lower_rust_ir_to_blood,
)
from .rust_ir_shared import normalize_std_cli_type

PINNED_TOOLCHAIN = os.environ.get("TRANSFUSION_RUSTC_TOOLCHAIN") or "nightly-2026-12-20"

_CHECKED_INT_OPS = {
    "checked_add": "_tf_checked_add_i64",
    "checked_sub": "_tf_checked_sub_i64",
    "checked_mul": "_tf_checked_mul_i64",
    "checked_div": "_tf_checked_div_i64",
    "checked_rem": "_tf_checked_rem_i64",
    "checked_neg": "_tf_checked_neg_i64",
}

_CHECKED_UINT_OPS = {
    "checked_add": "_tf_checked_add_u64",
    "checked_sub": "_tf_checked_sub_u64",
    "checked_mul": "_tf_checked_mul_u64",
    "checked_div": "_tf_checked_div_u64",
    "checked_rem": "_tf_checked_rem_u64",
}

_NORMALIZED_PARAM_TYPES = frozenset({
    "&std::string::String", "std::string::String",
    "Path", "&Path", "PathBuf", "&PathBuf",
    "std::path::Path", "&std::path::Path",
    "std::path::PathBuf", "&std::path::PathBuf",
})


def _mangle_path(path: str) -> str:
    return path.replace("::", "__")


def _extract_crate_hir(crate_dir: Path, *, image: str = DEFAULT_SANDBOX_IMAGE) -> tuple[dict[str, Any], list[str]]:
    """Run rustc_ir via RUSTC_WRAPPER inside --network=none Docker on a disposable copy."""
    errors: list[str] = []
    with TemporaryDirectory(prefix="tf-convert-ir-") as tmp:
        work = Path(tmp)
        crate_copy = work / "crate"
        shutil.copytree(
            crate_dir,
            crate_copy,
            ignore=shutil.ignore_patterns("target", ".git", "__pycache__"),
        )
        ir_out = work / "ir_out"
        ir_out.mkdir()
        tools = work / "tools"
        tools.mkdir()
        shutil.copyfile(RUSTC_IR_RS, tools / "rustc_ir.rs")
        (tools / "rustc_wrapper.sh").write_text(
            "#!/bin/sh\n"
            'RUSTC_BIN="$1"\n'
            "shift\n"
            'if [ "${CARGO_PRIMARY_PACKAGE:-0}" = "1" ]; then\n'
            '  case " $* " in\n'
            '    *" --crate-type proc-macro "*|*" build_script_build "*|*" --print "*) ;;\n'
            "    *)\n"
            "      SYSROOT=$(rustc --print sysroot)\n"
            '      LD_LIBRARY_PATH="$SYSROOT/lib" TRANSFUSION_IR_OUT_DIR=/ir_out /tmp/rustc_ir "$@" >/dev/null 2>/ir_out/err_$$.log || true\n'
            "      ;;\n"
            "  esac\n"
            "fi\n"
            'exec "$RUSTC_BIN" "$@"\n',
            encoding="utf-8",
            newline="\n",
        )
        cmd = (
            "cp /tools/rustc_wrapper.sh /tmp/rustc_wrapper.sh && "
            "chmod +x /tmp/rustc_wrapper.sh && "
            "rustc /tools/rustc_ir.rs -o /tmp/rustc_ir && "
            "CARGO_TARGET_DIR=/tmp/ir_target RUSTC_WRAPPER=/tmp/rustc_wrapper.sh "
            "cargo check --offline --workspace --bins"
        )
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                "-v", f"{crate_copy.resolve()}:/crate",
                "-v", f"{ir_out.resolve()}:/ir_out",
                "-v", f"{tools.resolve()}:/tools",
                "-w", "/crate",
                image, "sh", "-c", cmd,
            ],
            capture_output=True, text=True, timeout=240,
        )
        if proc.returncode != 0:
            errors.append(f"cargo check failed: {(proc.stderr or proc.stdout).strip()[-600:]}")
            return {}, errors
        ir_files = sorted(ir_out.glob("*.json"))
        if not ir_files:
            errors.append("rustc_ir produced no HIR JSON output")
            return {}, errors
        loaded = [json.loads(f.read_text(encoding="utf-8")) for f in ir_files]
        merged = merge_crate_irs(loaded)
        return merged, errors


def _rewrite_fmt_write_calls(node: Any) -> Any:
    """Inside `impl fmt::Display::fmt`, rewrite `f.write_fmt(args)` -> `std::fmt::format(args)`."""
    if isinstance(node, list):
        return [_rewrite_fmt_write_calls(x) for x in node]
    if not isinstance(node, dict):
        return node
    k = node.get("kind")
    if k == "method_call" and node.get("method") == "write_fmt" and len(node.get("args") or []) == 1:
        fmt_arg = node["args"][0]
        return {
            "kind": "call",
            "callee": {"kind": "path", "path": "std::fmt::format"},
            "args": [fmt_arg],
            "ty": "str",
        }
    return {kk: _rewrite_fmt_write_calls(vv) for kk, vv in node.items()}


def _rewrite_fmt_arg_values(
    node: Any,
    fn_rename: dict[str, str],
    used_helpers: set[str],
    *,
    is_main: bool,
    display_types: set[str] | None = None,
) -> Any:
    """Rewrite only user argument expressions inside a std::fmt::Arguments block."""
    if not isinstance(node, dict) or node.get("kind") != "block":
        return node
    stmts = list(node.get("stmts") or [])
    if stmts and stmts[0].get("kind") == "let" and isinstance(stmts[0].get("init"), dict) and stmts[0]["init"].get("kind") == "tuple":
        new_elems = []
        for e in (stmts[0]["init"].get("elems") or []):
            rew = _rewrite_node(e, fn_rename, used_helpers, is_main=is_main, display_types=display_types)
            inner = rew.get("expr") if isinstance(rew, dict) and rew.get("kind") == "addr_of" and not rew.get("mut") else rew
            ity = str((inner or {}).get("ty") or "").lstrip("&").strip() if isinstance(inner, dict) else ""
            if display_types and ity in display_types:
                rew = {"kind": "call", "callee": {"kind": "path", "path": f"{ity}._tf_display"}, "args": [inner], "ty": "str"}
            elif display_types and "::" in ity and ity.split("::")[-1] in display_types:
                short_ity = ity.split("::")[-1]
                rew = {"kind": "call", "callee": {"kind": "path", "path": f"{short_ity}._tf_display"}, "args": [inner], "ty": "str"}
            new_elems.append(rew)
        stmts[0] = dict(stmts[0], init=dict(stmts[0]["init"], elems=new_elems))
    return dict(node, stmts=stmts)


def _is_env_args_skip1(node: dict[str, Any]) -> bool:
    """Match std::env::args().skip(1)."""
    if node.get("kind") != "method_call" or node.get("method") != "skip":
        return False
    skip_args = node.get("args") or []
    if len(skip_args) != 1 or skip_args[0].get("kind") != "lit" or str(skip_args[0].get("value")) != "1":
        return False
    inner = node.get("recv") or {}
    if inner.get("kind") != "call":
        return False
    callee = inner.get("callee") or inner.get("fn") or {}
    return callee.get("kind") == "path" and callee.get("path") == "std::env::args"


def _is_env_args_skip1_collect(node: dict[str, Any]) -> bool:
    """Match std::env::args().skip(1).collect()."""
    return (
        node.get("kind") == "method_call"
        and node.get("method") == "collect"
        and _is_env_args_skip1(node.get("recv") or {})
    )


def _is_stdin_read_to_string(node: dict[str, Any]) -> bool:
    """Match std::io::stdin().read_to_string(&mut buf)."""
    if node.get("kind") != "method_call" or node.get("method") != "read_to_string":
        return False
    rec = node.get("recv") or {}
    if rec.get("kind") != "call":
        return False
    callee = rec.get("callee") or rec.get("fn") or {}
    return callee.get("kind") == "path" and callee.get("path") == "std::io::stdin"


def _contains_tf_exit(node: Any) -> bool:
    if isinstance(node, list):
        return any(_contains_tf_exit(x) for x in node)
    if not isinstance(node, dict):
        return False
    callee = node.get("callee") or {}
    if node.get("kind") == "call" and callee.get("kind") == "path" and callee.get("path") == "_tf_exit_u8":
        return True
    return any(_contains_tf_exit(v) for v in node.values())


def _rewrite_exit_calls(node: Any, exit_fns: set[str]) -> Any:
    if isinstance(node, list):
        return [_rewrite_exit_calls(x, exit_fns) for x in node]
    if not isinstance(node, dict):
        return node
    k = node.get("kind")
    if k == "call":
        callee = node.get("callee") or {}
        if callee.get("kind") == "path" and callee.get("path") in exit_fns:
            rew = {kk: _rewrite_exit_calls(vv, exit_fns) for kk, vv in node.items()}
            rew["ty"] = "u8"
            return {"kind": "return", "expr": rew, "ty": "!"}
    return {kk: _rewrite_exit_calls(vv, exit_fns) for kk, vv in node.items()}


def _rewrite_node(
    node: Any,
    fn_rename: dict[str, str],
    used_helpers: set[str],
    *,
    is_main: bool = False,
    display_types: set[str] | None = None,
) -> Any:
    """Recursively rewrite crate-internal module paths and CLI/std calls in HIR JSON."""
    if isinstance(node, list):
        return [_rewrite_node(x, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for x in node]
    if not isinstance(node, dict):
        return node

    k = node.get("kind")

    if _is_env_args_skip1_collect(node) or _is_env_args_skip1(node):
        used_helpers.add("std.os.args")
        return {"kind": "call", "callee": {"kind": "path", "path": "_tf_env_args"}, "args": [], "ty": "std::vec::Vec<std::string::String>"}

    if _is_stdin_read_to_string(node):
        used_helpers.add("_tf_stdin_read_to_string")
        args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in (node.get("args") or [])]
        return {"kind": "call", "callee": {"kind": "path", "path": "_tf_stdin_read_to_string"}, "args": args, "ty": "std::result::Result<usize, std::string::String>"}

    if k == "addr_of" and node.get("mut") and isinstance(node.get("expr"), dict):
        return _rewrite_node(node["expr"], fn_rename, used_helpers, is_main=is_main, display_types=display_types)

    raw_ty = node.get("ty")
    if isinstance(raw_ty, str):
        norm_ty = normalize_std_cli_type(raw_ty)
        if norm_ty != raw_ty:
            node = dict(node, ty=norm_ty)

    if k == "method_call":
        method = node.get("method", "")
        dpath = str(node.get("def_path") or "")
        rec = _rewrite_node(node.get("recv"), fn_rename, used_helpers, is_main=is_main, display_types=display_types)
        args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in (node.get("args") or [])]
        # Dispatch `Display::to_string()` on user types that implement `fmt::Display`.
        if method == "to_string" and len(args) == 0 and display_types and isinstance(rec, dict):
            rty = str(rec.get("ty") or "").lstrip("&").strip()
            short_rty = rty.split("::")[-1] if "::" in rty else rty
            if rty in display_types:
                return {"kind": "call", "callee": {"kind": "path", "path": f"{rty}._tf_display"}, "args": [rec], "ty": "str"}
            if short_rty in display_types:
                return {"kind": "call", "callee": {"kind": "path", "path": f"{short_rty}._tf_display"}, "args": [rec], "ty": "str"}
        # Primary path: DefId / canonical def_path lookup in single STD_TABLE.
        std_m = lookup_std(dpath)
        if std_m is not None:
            if std_m.mode == "identity" and len(args) == 0:
                return rec
            if std_m.mode == "helper":
                helper_name = std_m.helper
                if helper_name == "_tf_copy_from_slice_u8" and isinstance(rec, dict) and "u64" in str(rec.get("ty", "")):
                    helper_name = "_tf_copy_from_slice_u64"
                used_helpers.add(helper_name)
                return {
                    "kind": "call",
                    "callee": {"kind": "path", "path": helper_name},
                    "args": [rec, *args],
                    "ty": std_m.ret_ty if std_m.ret_ty and std_m.ret_ty != "()" else (node.get("ty") or "()"),
                }
        if method == "as_deref" and len(args) == 0:
            return rec
        if method == "map" and len(args) == 1 and isinstance(args[0], dict):
            ap = str(args[0].get("path") or "")
            if args[0].get("kind") == "path" and ap in (
                "String::as_str", "std::string::String::as_str", "core::string::String::as_str", "alloc::string::String::as_str",
            ):
                return rec
        if method == "contains" and len(args) == 1 and isinstance(rec, dict) and "RangeInclusive" in str(rec.get("ty", "")):
            used_helpers.add("_tf_range_inclusive_contains")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_range_inclusive_contains"}, "args": [rec, args[0]], "ty": "bool"}
        if method == "copy_from_slice" and len(args) == 1:
            if isinstance(rec, dict) and "u64" in str(rec.get("ty", "")):
                used_helpers.add("_tf_copy_from_slice_u64")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_copy_from_slice_u64"}, "args": [rec, args[0]], "ty": "()"}
            used_helpers.add("_tf_copy_from_slice_u8")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_copy_from_slice_u8"}, "args": [rec, args[0]], "ty": "()"}
        if method == "split_once" and len(args) == 1:
            used_helpers.add("_tf_str_split_once")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_str_split_once"}, "args": [rec, args[0]], "ty": "std::option::Option<(&str, &str)>"}
        if method == "join" and len(args) == 1:
            used_helpers.add("_tf_vec_str_join")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_vec_str_join"}, "args": [rec, args[0]], "ty": "str"}
        if method == "to_ascii_lowercase" and len(args) == 0:
            rty = str(rec.get("ty", "")) if isinstance(rec, dict) else ""
            if rty == "char" or rty == "u32":
                used_helpers.add("_tf_char_to_ascii_lowercase")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_char_to_ascii_lowercase"}, "args": [rec], "ty": "char"}
            if rty == "u8":
                used_helpers.add("_tf_u8_to_ascii_lowercase")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_u8_to_ascii_lowercase"}, "args": [rec], "ty": "u8"}
            used_helpers.add("_tf_str_to_ascii_lowercase")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_str_to_ascii_lowercase"}, "args": [rec], "ty": "str"}
        if method == "to_ascii_uppercase" and len(args) == 0:
            rty = str(rec.get("ty", "")) if isinstance(rec, dict) else ""
            if rty == "char" or rty == "u32":
                used_helpers.add("_tf_char_to_ascii_uppercase")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_char_to_ascii_uppercase"}, "args": [rec], "ty": "char"}
            if rty == "u8":
                used_helpers.add("_tf_u8_to_ascii_uppercase")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_u8_to_ascii_uppercase"}, "args": [rec], "ty": "u8"}
            used_helpers.add("_tf_str_to_ascii_uppercase")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_str_to_ascii_uppercase"}, "args": [rec], "ty": "str"}
        if method == "is_ascii_hexdigit" and len(args) == 0:
            used_helpers.add("_tf_is_ascii_hexdigit")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_is_ascii_hexdigit"}, "args": [rec], "ty": "bool"}
        if method == "chars" and len(args) == 0:
            used_helpers.add("_tf_str_chars")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_str_chars"}, "args": [rec], "ty": "std::vec::Vec<char>"}
        if method == "exists" and len(args) == 0:
            used_helpers.add("_tf_path_exists")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_path_exists"}, "args": [rec], "ty": "bool"}
        if method == "extension" and len(args) == 0:
            used_helpers.add("_tf_path_extension")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_path_extension"}, "args": [rec], "ty": "std::option::Option<str>"}
        if method == "bytes" and len(args) == 0 and isinstance(rec, dict) and ("str" in str(rec.get("ty", "")) or "String" in str(rec.get("ty", ""))):
            used_helpers.add("_tf_str_bytes")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_str_bytes"}, "args": [rec], "ty": "std::vec::Vec<u8>"}
        if method in _CHECKED_INT_OPS and len(args) in (0, 1):
            rty = str(rec.get("ty", "")).lstrip("&").strip() if isinstance(rec, dict) else ""
            if rty in ("u64", "usize") and method in _CHECKED_UINT_OPS:
                helper = _CHECKED_UINT_OPS[method]
                used_helpers.add(helper)
                return {"kind": "call", "callee": {"kind": "path", "path": helper}, "args": [rec, *args], "ty": node.get("ty", "std::option::Option<u64>")}
            helper = _CHECKED_INT_OPS[method]
            used_helpers.add(helper)
            return {"kind": "call", "callee": {"kind": "path", "path": helper}, "args": [rec, *args], "ty": node.get("ty", "std::option::Option<i64>")}
        if method == "cmp" and len(args) == 1 and isinstance(rec, dict):
            rty = str(rec.get("ty", "")).lstrip("&").strip()
            if rty in ("str", "String", "std::string::String", "alloc::string::String"):
                used_helpers.add("_tf_cmp_str")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_cmp_str"}, "args": [rec, args[0]], "ty": "Ordering"}
            if rty in ("u8", "u16", "u32", "u64", "usize"):
                used_helpers.add("_tf_cmp_u64")
                a0 = rec if rty in ("u64", "usize") else {"kind": "cast", "expr": rec, "ty": "u64"}
                a1 = args[0] if rty in ("u64", "usize") else {"kind": "cast", "expr": args[0], "ty": "u64"}
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_cmp_u64"}, "args": [a0, a1], "ty": "Ordering"}
            if rty in ("i8", "i16", "i32", "i64", "isize"):
                used_helpers.add("_tf_cmp_i64")
                a0 = rec if rty in ("i64", "isize") else {"kind": "cast", "expr": rec, "ty": "i64"}
                a1 = args[0] if rty in ("i64", "isize") else {"kind": "cast", "expr": args[0], "ty": "i64"}
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_cmp_i64"}, "args": [a0, a1], "ty": "Ordering"}
        if method == "push" and len(args) == 1 and isinstance(rec, dict) and ("String" in str(rec.get("ty", "")) or "str" in str(rec.get("ty", ""))):
            if str(args[0].get("ty", "")) == "char":
                used_helpers.add("_tf_push_char")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_push_char"}, "args": [rec, args[0]], "ty": "()"}
        if method == "split" and len(args) == 1 and str(args[0].get("ty", "")) == "char":
            used_helpers.add("_tf_split_char")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_split_char"}, "args": [rec, args[0]], "ty": "std::vec::Vec<&str>"}
        if method == "next" and len(args) == 0 and isinstance(rec, dict) and "Vec<" in str(rec.get("ty", "")):
            used_helpers.add("_tf_vec_remove")
            used_helpers.add("_tf_vec_pop_front")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_vec_pop_front"}, "args": [rec], "ty": node.get("ty", "std::option::Option<std::string::String>")}
        if method == "remove" and len(args) == 1 and isinstance(rec, dict) and "Vec<" in str(rec.get("ty", "")):
            used_helpers.add("_tf_vec_remove")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_vec_remove"}, "args": [rec, args[0]], "ty": node.get("ty", "()")}
        out = dict(node)
        out["recv"] = rec
        out["args"] = args
        return out

    if k == "call":
        callee = node.get("callee") or node.get("fn") or {}
        if callee.get("kind") == "path":
            p = callee.get("path", "")
            cdpath = str(callee.get("def_path") or p)
            raw_args = node.get("args") or []
            std_c = lookup_std(cdpath)
            if std_c is not None:
                if std_c.mode == "identity" and len(raw_args) == 1:
                    return _rewrite_node(raw_args[0], fn_rename, used_helpers, is_main=is_main, display_types=display_types)
                if std_c.mode == "return_call":
                    used_helpers.add(std_c.helper)
                    args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                    return {"kind": "return", "expr": {"kind": "call", "callee": {"kind": "path", "path": std_c.helper}, "args": args, "ty": std_c.ret_ty}, "ty": "!"}
                if std_c.mode == "helper" and std_c.helper != "_tf_env_args":
                    used_helpers.add(std_c.helper)
                    args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                    return {"kind": "call", "callee": {"kind": "path", "path": std_c.helper}, "args": args, "ty": node.get("ty") or std_c.ret_ty}
            if p == "std::fmt::format" and raw_args:
                fmt_inner = _rewrite_fmt_arg_values(raw_args[0], fn_rename, used_helpers, is_main=is_main, display_types=display_types)
                return dict(node, args=[fmt_inner])
            if p in ("std::io::_print", "std::io::_eprint"):
                helper = "_tf_print" if p.endswith("_print") else "_tf_eprint"
                used_helpers.add(helper)
                fmt_arg = raw_args[0] if raw_args else {}
                fmt_inner = _rewrite_fmt_arg_values(fmt_arg, fn_rename, used_helpers, is_main=is_main, display_types=display_types)
                fmt_call = {"kind": "call", "callee": {"kind": "path", "path": "std::fmt::format"}, "args": [fmt_inner], "ty": "str"}
                return {"kind": "call", "callee": {"kind": "path", "path": helper}, "args": [fmt_call], "ty": "()"}
            if p == "std::fs::read_to_string":
                used_helpers.add("_tf_fs_read_to_string")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_fs_read_to_string"}, "args": args, "ty": "std::result::Result<std::string::String, std::string::String>"}
            if p == "std::fs::write":
                used_helpers.add("_tf_fs_write")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_fs_write"}, "args": args, "ty": "std::result::Result<(), std::string::String>"}
            if p == "std::process::exit":
                used_helpers.add("_tf_exit_u8")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                return {"kind": "return", "expr": {"kind": "call", "callee": {"kind": "path", "path": "_tf_exit_u8"}, "args": args, "ty": "u8"}, "ty": "!"}
            if p in ("std::process::ExitCode::from", "ExitCode::from", "std::path::PathBuf::from", "PathBuf::from", "std::path::Path::new", "Path::new") and len(raw_args) == 1:
                return _rewrite_node(raw_args[0], fn_rename, used_helpers, is_main=is_main, display_types=display_types)
            if p == "std::env::args" and len(raw_args) == 0:
                used_helpers.add("std.os.args")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_env_args"}, "args": [], "ty": "std::vec::Vec<std::string::String>"}
            if p in ("core::num::<impl u64>::from_le_bytes", "std::num::<impl u64>::from_le_bytes", "u64::from_le_bytes") and len(raw_args) == 1:
                used_helpers.add("_tf_u64_from_le_bytes")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_u64_from_le_bytes"}, "args": args, "ty": "u64"}
            resolved_p = fn_rename.get(p)
            if not resolved_p:
                matches = [m for k_orig, m in fn_rename.items() if k_orig.endswith(f"::{p}")]
                if len(matches) == 1:
                    resolved_p = matches[0]
            if resolved_p:
                out = dict(node)
                key = "callee" if "callee" in node else "fn"
                out[key] = dict(callee, path=resolved_p)
                out["args"] = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for a in raw_args]
                return out

    if k == "path":
        p = node.get("path", "")
        pdpath = str(node.get("def_path") or p)
        std_p = lookup_std(pdpath)
        if std_p is not None and std_p.mode == "const":
            return {"kind": "lit", "ty": std_p.const_ty, "value": std_p.const_val}
        if p in ("std::process::ExitCode::SUCCESS", "ExitCode::SUCCESS"):
            return {"kind": "lit", "ty": "u8", "value": "0"}
        if p in ("std::process::ExitCode::FAILURE", "ExitCode::FAILURE"):
            return {"kind": "lit", "ty": "u8", "value": "1"}
        if p in fn_rename:
            return dict(node, path=fn_rename[p])
        return dict(node)

    if k == "for_loop":
        it = node.get("iter") or {}
        if it.get("kind") == "method_call" and it.get("method") == "split" and len(it.get("args") or []) == 1:
            sep = it["args"][0]
            if str(sep.get("ty", "")) == "char":
                used_helpers.add("_tf_split_char")
                rec = _rewrite_node(it.get("recv"), fn_rename, used_helpers, is_main=is_main, display_types=display_types)
                sep_n = _rewrite_node(sep, fn_rename, used_helpers, is_main=is_main, display_types=display_types)
                body = _rewrite_node(node.get("body"), fn_rename, used_helpers, is_main=is_main, display_types=display_types)
                return dict(node, iter={"kind": "call", "callee": {"kind": "path", "path": "_tf_split_char"}, "args": [rec, sep_n], "ty": "std::vec::Vec<&str>"}, body=body)

    return {key: _rewrite_node(val, fn_rename, used_helpers, is_main=is_main, display_types=display_types) for key, val in node.items()}


def _build_synthetic_ir(raw_ir: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str], set[str]]:
    """Transform whole-crate HIR into a single flat IR with DefId-unique names and std helpers."""
    ir = copy.deepcopy(raw_ir)
    fn_rename: dict[str, str] = {}
    used_helpers: set[str] = set()

    # Step 1: resolve every local item by compiler DefId (handles modules, re-exports, aliases, lib+bin, dupes).
    did_to_name, const_defs = build_def_id_tables(ir)
    for fn in ir.get("functions", []):
        fdid = str(fn.get("def_id") or "")
        orig_name = fn.get("path") or fn.get("name") or ""
        if fdid and fdid in did_to_name:
            mangled = did_to_name[fdid]
            if orig_name:
                fn_rename[orig_name] = mangled
            fn["name"] = mangled
            fn["path"] = mangled
        elif "::" in orig_name:
            mangled = _mangle_path(orig_name)
            fn_rename[orig_name] = mangled
            fn["name"] = mangled
            fn["path"] = mangled

    for st in ir.get("structs", []):
        for f in st.get("fields") or []:
            if isinstance(f.get("ty"), str):
                f["ty"] = normalize_std_cli_type(f["ty"])
            if isinstance(f.get("orig_ty"), str):
                f["orig_ty"] = normalize_std_cli_type(f["orig_ty"])
    for en in ir.get("enums", []):
        for v in en.get("variants") or []:
            for f in v.get("fields") or []:
                if isinstance(f.get("ty"), str):
                    f["ty"] = normalize_std_cli_type(f["ty"])
                if isinstance(f.get("orig_ty"), str):
                    f["orig_ty"] = normalize_std_cli_type(f["orig_ty"])

    # Step 3b: lower `impl fmt::Display` methods into `fn T._tf_display(me: T) -> str`.
    display_types: set[str] = set()
    new_methods: list[dict[str, Any]] = []
    for m in ir.get("methods", []):
        trait = str(m.get("trait") or "")
        if trait in ("core::fmt::Display", "std::fmt::Display") and m.get("name") == "fmt":
            mtype = str(m.get("type") or "")
            if mtype:
                display_types.add(mtype)
                mc = copy.deepcopy(m)
                mc["name"] = "_tf_display"
                mc["path"] = f"{mtype}::_tf_display"
                mc["params"] = (mc.get("params") or [])[:1]
                mc["result"] = "str"
                mc["result_is_ref"] = False
                mc["body"] = _rewrite_fmt_write_calls(mc.get("body"))
                new_methods.append(mc)
                continue
        new_methods.append(m)
    ir["methods"] = new_methods

    for m in ir.get("methods", []):
        m_body = resolve_ir_node_by_def_id(m.get("body"), did_to_name, const_defs)
        m["body"] = _rewrite_node(m_body, fn_rename, used_helpers, is_main=False, display_types=display_types)
        for p in m.get("params") or []:
            if isinstance(p.get("ty"), str):
                p["ty"] = normalize_std_cli_type(p["ty"])

    for fn in ir.get("functions", []):
        is_main = (fn.get("name") == "main")
        fn_body = resolve_ir_node_by_def_id(fn.get("body"), did_to_name, const_defs)
        fn["body"] = _rewrite_node(fn_body, fn_rename, used_helpers, is_main=is_main, display_types=display_types)
        if isinstance(fn.get("result"), str) and "ExitCode" in fn["result"]:
            fn["result"] = normalize_std_cli_type(fn["result"])
        if isinstance(fn.get("ret"), str) and "ExitCode" in fn["ret"]:
            fn["ret"] = normalize_std_cli_type(fn["ret"])
        for p in fn.get("params") or []:
            pty = p.get("ty")
            if isinstance(pty, str) and (pty in _NORMALIZED_PARAM_TYPES or "ExitCode" in pty):
                p["ty"] = normalize_std_cli_type(pty)

    helper_stubs = [
        {"name": "_tf_env_args", "params": [], "ret": "std::vec::Vec<std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_print", "params": [{"name": "s", "ty": "&str"}], "ret": "()", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_eprint", "params": [{"name": "s", "ty": "&str"}], "ret": "()", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_stdin_read_to_string", "params": [{"name": "buf", "ty": "&mut std::string::String"}], "ret": "std::result::Result<usize, std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_fs_read_to_string", "params": [{"name": "path", "ty": "&str"}], "ret": "std::result::Result<std::string::String, std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_fs_write", "params": [{"name": "path", "ty": "&str"}, {"name": "content", "ty": "&str"}], "ret": "std::result::Result<(), std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_exit_u8", "params": [{"name": "code", "ty": "i32"}], "ret": "u8", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_push_char", "params": [{"name": "s", "ty": "&mut std::string::String"}, {"name": "ch", "ty": "char"}], "ret": "()", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_split_char", "params": [{"name": "s", "ty": "&str"}, {"name": "sep", "ty": "char"}], "ret": "std::vec::Vec<&str>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_vec_remove", "params": [{"name": "v", "ty": "&mut std::vec::Vec<T>"}, {"name": "idx", "ty": "usize"}], "ret": "T", "type_params": [{"name": "T", "bounds": []}], "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_vec_pop_front", "params": [{"name": "v", "ty": "&mut std::vec::Vec<T>"}], "ret": "std::option::Option<T>", "type_params": [{"name": "T", "bounds": []}], "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_add_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_sub_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_mul_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_div_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_rem_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_neg_i64", "params": [{"name": "a", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_add_u64", "params": [{"name": "a", "ty": "u64"}, {"name": "b", "ty": "u64"}], "ret": "std::option::Option<u64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_sub_u64", "params": [{"name": "a", "ty": "u64"}, {"name": "b", "ty": "u64"}], "ret": "std::option::Option<u64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_mul_u64", "params": [{"name": "a", "ty": "u64"}, {"name": "b", "ty": "u64"}], "ret": "std::option::Option<u64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_div_u64", "params": [{"name": "a", "ty": "u64"}, {"name": "b", "ty": "u64"}], "ret": "std::option::Option<u64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_rem_u64", "params": [{"name": "a", "ty": "u64"}, {"name": "b", "ty": "u64"}], "ret": "std::option::Option<u64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_copy_from_slice_u8", "params": [{"name": "dst", "ty": "&mut std::vec::Vec<u8>"}, {"name": "src", "ty": "std::vec::Vec<u8>"}], "ret": "()", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_copy_from_slice_u64", "params": [{"name": "dst", "ty": "&mut std::vec::Vec<u64>"}, {"name": "src", "ty": "std::vec::Vec<u64>"}], "ret": "()", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_split_once", "params": [{"name": "s", "ty": "&str"}, {"name": "pat", "ty": "&str"}], "ret": "std::option::Option<(&str, &str)>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_vec_str_join", "params": [{"name": "parts", "ty": "std::vec::Vec<std::string::String>"}, {"name": "sep", "ty": "&str"}], "ret": "std::string::String", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_to_ascii_lowercase", "params": [{"name": "s", "ty": "&str"}], "ret": "std::string::String", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_is_ascii_hexdigit", "params": [{"name": "ch", "ty": "char"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_chars", "params": [{"name": "s", "ty": "&str"}], "ret": "std::vec::Vec<char>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_path_exists", "params": [{"name": "path", "ty": "&str"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_path_extension", "params": [{"name": "path", "ty": "&str"}], "ret": "std::option::Option<std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_u64_from_le_bytes", "params": [{"name": "b", "ty": "std::vec::Vec<u8>"}], "ret": "u64", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_bytes", "params": [{"name": "s", "ty": "&str"}], "ret": "std::vec::Vec<u8>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_path_is_file", "params": [{"name": "path", "ty": "&str"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_path_join", "params": [{"name": "base", "ty": "&str"}, {"name": "child", "ty": "&str"}], "ret": "std::string::String", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_is_ascii_alphabetic", "params": [{"name": "ch", "ty": "char"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_is_ascii_alphabetic_u8", "params": [{"name": "b", "ty": "u8"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_is_ascii_hexdigit_u8", "params": [{"name": "b", "ty": "u8"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_u8_to_ascii_lowercase", "params": [{"name": "b", "ty": "u8"}], "ret": "u8", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_u8_to_ascii_uppercase", "params": [{"name": "b", "ty": "u8"}], "ret": "u8", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_to_ascii_uppercase", "params": [{"name": "s", "ty": "&str"}], "ret": "std::string::String", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_strip_prefix", "params": [{"name": "s", "ty": "&str"}, {"name": "prefix", "ty": "&str"}], "ret": "std::option::Option<std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_str_strip_suffix", "params": [{"name": "s", "ty": "&str"}, {"name": "suffix", "ty": "&str"}], "ret": "std::option::Option<std::string::String>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_range_inclusive_new", "params": [{"name": "start", "ty": "u64"}, {"name": "end", "ty": "u64"}], "ret": "std::ops::RangeInclusive<u64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_range_inclusive_contains", "params": [{"name": "r", "ty": "std::ops::RangeInclusive<u64>"}, {"name": "v", "ty": "u64"}], "ret": "bool", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_char_to_ascii_lowercase", "params": [{"name": "ch", "ty": "char"}], "ret": "char", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_char_to_ascii_uppercase", "params": [{"name": "ch", "ty": "char"}], "ret": "char", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_cmp_str", "params": [{"name": "a", "ty": "&str"}, {"name": "b", "ty": "&str"}], "ret": "Ordering", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_cmp_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "Ordering", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_cmp_u64", "params": [{"name": "a", "ty": "u64"}, {"name": "b", "ty": "u64"}], "ret": "Ordering", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
    ]

    exit_fns: set[str] = set()
    for fn in ir.get("functions", []):
        if fn.get("name") != "main" and fn.get("result") == "!" and _contains_tf_exit(fn.get("body")):
            fn["result"] = "u8"
            fn["ret"] = "u8"
            exit_fns.add(fn["name"])
    if exit_fns:
        used_helpers.add("_tf_exit_u8")
        for fn in ir.get("functions", []):
            if fn.get("name") == "main":
                fn["body"] = _rewrite_exit_calls(fn.get("body"), exit_fns)

    for fn in ir.get("functions", []):
        if fn.get("name") == "main" and "_tf_exit_u8" in used_helpers:
            fn["result"] = "u8"
            fn["ret"] = "u8"
            body = fn.get("body")
            if isinstance(body, dict) and body.get("kind") == "block":
                tail = body.get("tail")
                stmts = list(body.get("stmts") or [])
                if tail is not None:
                    stmts.append({"kind": "expr_stmt", "expr": tail})
                fn["body"] = {
                    "kind": "block",
                    "ty": "u8",
                    "stmts": stmts,
                    "tail": {"kind": "lit", "ty": "u8", "value": "0"},
                }

    ir["functions"] = list(ir.get("functions", [])) + helper_stubs
    return ir, fn_rename, used_helpers


def convert_cli_crate(
    crate_path: Path,
    out_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> dict[str, Any]:
    """Convert a supported std-only Rust CLI crate into a runnable all-Blood project."""
    crate_dir = crate_path.resolve()
    if crate_dir.is_file() and crate_dir.name == "Cargo.toml":
        crate_dir = crate_dir.parent
    require(crate_dir.is_dir(), f"crate directory not found: {crate_dir}")

    scope_blockers = check_cli_crate_scope(crate_dir)
    if scope_blockers:
        return {"status": "blocked", "crate": str(crate_dir), "blockers": scope_blockers}

    raw_ir, ir_errors = _extract_crate_hir(crate_dir, image=image)
    if not raw_ir:
        return {
            "status": "blocked",
            "crate": str(crate_dir),
            "blockers": [
                enrich_blocker(crate_dir, {"file": "src/main.rs", "line": 0, "kind": "ir_extraction", "reason": e})
                for e in ir_errors
            ],
        }

    synth_ir, _fn_rename, used_helpers = _build_synthetic_ir(raw_ir)
    synth_ir = apply_rewrites(synth_ir)
    lowered = lower_rust_ir_to_blood(synth_ir)
    blocked_items = [b for b in (lowered.get("blocked") or []) if not str(b.get("name", "")).startswith("_tf_")]
    if blocked_items:
        return {
            "status": "blocked",
            "crate": str(crate_dir),
            "blockers": [enrich_blocker(crate_dir, b) for b in blocked_items],
            "fn_count": len(raw_ir.get("functions", [])),
        }

    blood_code_raw = lowered.get("blood_code", "")
    for fmt_h in ("_tf_hex_u8_lower", "_tf_hex_u8_upper", "_tf_debug_str", "_tf_debug_char", "_tf_push_char"):
        if f"{fmt_h}(" in blood_code_raw:
            used_helpers.add(fmt_h)
    blood_src = _assemble_blood_program(blood_code_raw, used_helpers)
    out_dir = out_dir.resolve()
    mkdir(out_dir)
    pkg_name = re.sub(r"[^a-zA-Z0-9_]", "_", crate_dir.name) or "app"
    atomic(out_dir / "package.blood", f'Package {{\n    name: "{pkg_name}"\n    version: "0.1.0"\n}}\n'.encode("utf-8"))
    atomic(out_dir / "main.blood", blood_src.encode("utf-8"))

    build_proc = subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{out_dir}:/pkg",
            "-w", "/pkg",
            image, "sh", "-c", "blood build main -o /tmp/converted_bin 2>&1",
        ],
        capture_output=True, text=True, timeout=180,
    )
    build_ok = build_proc.returncode == 0
    build_log = (build_proc.stdout + build_proc.stderr).strip()

    report: dict[str, Any] = {
        "status": "ok" if build_ok else "build_failed",
        "crate": str(crate_dir),
        "out_dir": str(out_dir),
        "package": pkg_name,
        "functions_total": len(raw_ir.get("functions", [])),
        "helpers_used": sorted(used_helpers),
        "build_ok": build_ok,
    }
    if not build_ok:
        line_m = re.search(r"main\.blood:(\d+)(?::\d+)?", build_log)
        err_line = int(line_m.group(1)) if line_m else 0
        report["blockers"] = [enrich_blocker(crate_dir, {
            "file": "main.blood",
            "line": err_line,
            "kind": "blood_build",
            "reason": build_log[-1500:],
        })]
    atomic(out_dir / "convert_report.json", (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    return report
