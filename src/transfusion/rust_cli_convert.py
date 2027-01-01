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
from .rust_cli_check import check_cli_crate_scope
from .rust_cli_helpers import CLI_IO_HELPERS, STD_VALUE_HELPERS
from .rust_ir import (
    DEFAULT_SANDBOX_IMAGE,
    RUSTC_IR_RS,
    _blood_ident,
    _check_ty,
    _lower_expr,
    _THREAD_CTX,
    lower_rust_ir_to_blood,
    parse_result_type,
    parse_vec_type,
)

PINNED_TOOLCHAIN = os.environ.get("TRANSFUSION_RUSTC_TOOLCHAIN") or "nightly-2026-12-20"

_CHECKED_INT_OPS = {
    "checked_add": "_tf_checked_add_i64",
    "checked_sub": "_tf_checked_sub_i64",
    "checked_mul": "_tf_checked_mul_i64",
    "checked_div": "_tf_checked_div_i64",
    "checked_rem": "_tf_checked_rem_i64",
    "checked_neg": "_tf_checked_neg_i64",
}

_EFFECT_MAP: dict[str, set[str]] = {
    "_tf_print": {"std.sys.Stdio"},
    "_tf_eprint": {"std.sys.Stdio"},
    "_tf_stdin_read_to_string": {"std.sys.Stdio"},
    "_tf_fs_read_to_string": {"std.sys.Fs"},
    "_tf_fs_write": {"std.sys.Fs"},
    "std.os.args": {"std.sys.Env"},
}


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
        # Prefer bin target for CLI conversion
        loaded = [json.loads(f.read_text(encoding="utf-8")) for f in ir_files]
        loaded.sort(key=lambda d: (0 if d.get("crate_type") == "bin" else 1, d.get("crate", "")))
        return loaded[0], errors


def _rewrite_fmt_arg_values(node: Any, fn_rename: dict[str, str], used_helpers: set[str], *, is_main: bool) -> Any:
    """Rewrite only user argument expressions inside a std::fmt::Arguments block, preserving its shape for _lower_fmt_format."""
    if not isinstance(node, dict) or node.get("kind") != "block":
        return node
    stmts = list(node.get("stmts") or [])
    if stmts and stmts[0].get("kind") == "let" and isinstance(stmts[0].get("init"), dict) and stmts[0]["init"].get("kind") == "tuple":
        new_elems = [_rewrite_node(e, fn_rename, used_helpers, is_main=is_main) for e in (stmts[0]["init"].get("elems") or [])]
        stmts[0] = dict(stmts[0], init=dict(stmts[0]["init"], elems=new_elems))
    return dict(node, stmts=stmts)


def _fix_port_prefixes(blood_code: str) -> str:
    """Remove rust_ir's `port_` prefix from our generic `_tf_*` helper and `std.os.args` references."""
    code = re.sub(r"\bport__tf_([a-zA-Z0-9_]+)\b", r"_tf_\1", blood_code)
    code = code.replace("port_std.os.args()", "std.os.args()")
    # Pass `mut` at call sites for generic helpers whose first parameter is `mut`
    for h in ("_tf_stdin_read_to_string", "_tf_push_char", "_tf_vec_remove"):
        code = re.sub(rf"\b{h}\((?!mut\s)", f"{h}(mut ", code)
    return code


def _is_env_args_skip1_collect(node: dict[str, Any]) -> bool:
    """Match std::env::args().skip(1).collect()."""
    if node.get("kind") != "method_call" or node.get("method") != "collect":
        return False
    rec = node.get("recv") or {}
    if rec.get("kind") != "method_call" or rec.get("method") != "skip":
        return False
    skip_args = rec.get("args") or []
    if len(skip_args) != 1:
        return False
    lit = skip_args[0]
    if lit.get("kind") != "lit" or str(lit.get("value")) != "1":
        return False
    inner = rec.get("recv") or {}
    if inner.get("kind") != "call":
        return False
    callee = inner.get("callee") or inner.get("fn") or {}
    return callee.get("kind") == "path" and callee.get("path") == "std::env::args"


def _is_stdin_read_to_string(node: dict[str, Any]) -> bool:
    """Match std::io::stdin().read_to_string(&mut buf)."""
    if node.get("kind") != "method_call" or node.get("method") != "read_to_string":
        return False
    rec = node.get("recv") or {}
    if rec.get("kind") != "call":
        return False
    callee = rec.get("callee") or rec.get("fn") or {}
    return callee.get("kind") == "path" and callee.get("path") == "std::io::stdin"


def _rewrite_node(
    node: Any,
    fn_rename: dict[str, str],
    used_helpers: set[str],
    *,
    is_main: bool = False,
) -> Any:
    """Recursively rewrite crate-internal module paths and CLI/std calls in HIR JSON."""
    if isinstance(node, list):
        return [_rewrite_node(x, fn_rename, used_helpers, is_main=is_main) for x in node]
    if not isinstance(node, dict):
        return node

    k = node.get("kind")

    # std::env::args().skip(1).collect() -> __tf_args__()
    if _is_env_args_skip1_collect(node):
        used_helpers.add("std.os.args")
        return {"kind": "call", "callee": {"kind": "path", "path": "_tf_env_args"}, "args": [], "ty": "std::vec::Vec<std::string::String>"}

    # std::io::stdin().read_to_string(&mut buf) -> _tf_stdin_read_to_string(buf)
    if _is_stdin_read_to_string(node):
        used_helpers.add("_tf_stdin_read_to_string")
        args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main) for a in (node.get("args") or [])]
        return {"kind": "call", "callee": {"kind": "path", "path": "_tf_stdin_read_to_string"}, "args": args, "ty": "std::result::Result<usize, std::string::String>"}

    # Unwrap &mut local borrows passed to helper/crate calls (Blood `mut` params borrow directly)
    if k == "addr_of" and node.get("mut") and isinstance(node.get("expr"), dict):
        return _rewrite_node(node["expr"], fn_rename, used_helpers, is_main=is_main)

    # Normalize std::string::String and std::io::Error inside compound/tuple types (e.g. format! args)
    raw_ty = node.get("ty")
    if isinstance(raw_ty, str) and ("std::string::String" in raw_ty or "std::io::Error" in raw_ty or raw_ty in ("Error", "&Error")):
        norm_ty = (
            raw_ty
            .replace("&&std::string::String", "str")
            .replace("&std::string::String", "str")
            .replace("std::string::String", "str")
            .replace("&&std::io::Error", "str")
            .replace("&std::io::Error", "str")
            .replace("std::io::Error", "str")
        )
        if norm_ty in ("Error", "&Error"):
            norm_ty = "str"
        node = dict(node, ty=norm_ty)

    # Check method calls we lower to generic helpers
    if k == "method_call":
        method = node.get("method", "")
        rec = _rewrite_node(node.get("recv"), fn_rename, used_helpers, is_main=is_main)
        args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main) for a in (node.get("args") or [])]
        if method in _CHECKED_INT_OPS and len(args) in (0, 1):
            helper = _CHECKED_INT_OPS[method]
            used_helpers.add(helper)
            return {"kind": "call", "callee": {"kind": "path", "path": helper}, "args": [rec, *args], "ty": node.get("ty", "std::option::Option<i64>")}
        if method == "push" and len(args) == 1 and isinstance(rec, dict) and ("String" in str(rec.get("ty", "")) or rec.get("ty") == "str"):
            if str(args[0].get("ty", "")) == "char":
                used_helpers.add("_tf_push_char")
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_push_char"}, "args": [rec, args[0]], "ty": "()"}
        if method == "split" and len(args) == 1 and str(args[0].get("ty", "")) == "char":
            used_helpers.add("_tf_split_char")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_split_char"}, "args": [rec, args[0]], "ty": "std::vec::Vec<&str>"}
        if method == "remove" and len(args) == 1 and isinstance(rec, dict) and "Vec<" in str(rec.get("ty", "")):
            used_helpers.add("_tf_vec_remove")
            return {"kind": "call", "callee": {"kind": "path", "path": "_tf_vec_remove"}, "args": [rec, args[0]], "ty": node.get("ty", "()")}
        out = dict(node)
        out["recv"] = rec
        out["args"] = args
        return out

    # Also fix any format! calls in _rewrite_node: rewrite user args inside std::fmt::format blocks
    if k == "call":
        callee = node.get("callee") or node.get("fn") or {}
        if callee.get("kind") == "path":
            p = callee.get("path", "")
            raw_args = node.get("args") or []
            if p == "std::fmt::format" and raw_args:
                fmt_inner = _rewrite_fmt_arg_values(raw_args[0], fn_rename, used_helpers, is_main=is_main)
                return dict(node, args=[fmt_inner])
            if p in ("std::io::_print", "std::io::_eprint"):
                helper = "_tf_print" if p.endswith("_print") else "_tf_eprint"
                used_helpers.add(helper)
                fmt_arg = raw_args[0] if raw_args else {}
                fmt_inner = _rewrite_fmt_arg_values(fmt_arg, fn_rename, used_helpers, is_main=is_main)
                fmt_call = {"kind": "call", "callee": {"kind": "path", "path": "std::fmt::format"}, "args": [fmt_inner], "ty": "str"}
                return {"kind": "call", "callee": {"kind": "path", "path": helper}, "args": [fmt_call], "ty": "()"}
            if p == "std::fs::read_to_string":
                used_helpers.add("_tf_fs_read_to_string")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main) for a in raw_args]
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_fs_read_to_string"}, "args": args, "ty": "std::result::Result<std::string::String, std::string::String>"}
            if p == "std::fs::write":
                used_helpers.add("_tf_fs_write")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main) for a in raw_args]
                return {"kind": "call", "callee": {"kind": "path", "path": "_tf_fs_write"}, "args": args, "ty": "std::result::Result<(), std::string::String>"}
            if p == "std::process::exit":
                used_helpers.add("_tf_exit_u8")
                args = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main) for a in raw_args]
                return {"kind": "return", "expr": {"kind": "call", "callee": {"kind": "path", "path": "_tf_exit_u8"}, "args": args, "ty": "u8"}, "ty": "!"}
            if p in fn_rename:
                out = dict(node)
                key = "callee" if "callee" in node else "fn"
                out[key] = dict(callee, path=fn_rename[p])
                out["args"] = [_rewrite_node(a, fn_rename, used_helpers, is_main=is_main) for a in raw_args]
                return out

    # Rewrite path references to renamed crate functions
    if k == "path":
        p = node.get("path", "")
        if p in fn_rename:
            return dict(node, path=fn_rename[p])
        return dict(node)

    # Rewrite for-loop over str::split(char)
    if k == "for_loop":
        it = node.get("iter") or {}
        if it.get("kind") == "method_call" and it.get("method") == "split" and len(it.get("args") or []) == 1:
            sep = it["args"][0]
            if str(sep.get("ty", "")) == "char":
                used_helpers.add("_tf_split_char")
                rec = _rewrite_node(it.get("recv"), fn_rename, used_helpers, is_main=is_main)
                sep_n = _rewrite_node(sep, fn_rename, used_helpers, is_main=is_main)
                body = _rewrite_node(node.get("body"), fn_rename, used_helpers, is_main=is_main)
                return dict(node, iter={"kind": "call", "callee": {"kind": "path", "path": "_tf_split_char"}, "args": [rec, sep_n], "ty": "std::vec::Vec<&str>"}, body=body)

    return {key: _rewrite_node(val, fn_rename, used_helpers, is_main=is_main) for key, val in node.items()}


def _build_synthetic_ir(raw_ir: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str], set[str]]:
    """Transform whole-crate HIR into a single flat IR with generic mangled module names and CLI helpers."""
    ir = copy.deepcopy(raw_ir)
    fn_rename: dict[str, str] = {}
    used_helpers: set[str] = set()

    for fn in ir.get("functions", []):
        orig_name = fn.get("path") or fn.get("name") or ""
        if "::" in orig_name:
            mangled = _mangle_path(orig_name)
            fn_rename[orig_name] = mangled
            fn["name"] = mangled
            fn["path"] = mangled

    # Rewrite all function bodies
    for fn in ir.get("functions", []):
        is_main = (fn.get("name") == "main")
        fn["body"] = _rewrite_node(fn.get("body"), fn_rename, used_helpers, is_main=is_main)
        for p in fn.get("params") or []:
            if isinstance(p.get("ty"), str) and p["ty"] in ("&std::string::String", "std::string::String"):
                p["ty"] = "str"

    # Declare stub signatures for our generic helpers so rust_ir.lower_rust_ir_to_blood accepts calls to them!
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
        {"name": "_tf_checked_add_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_sub_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_mul_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_div_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_rem_i64", "params": [{"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
        {"name": "_tf_checked_neg_i64", "params": [{"name": "a", "ty": "i64"}], "ret": "std::option::Option<i64>", "body": {"kind": "unit", "ty": "()"}, "is_stub": True},
    ]

    # Mark main return type as u8 if it exits via _tf_exit_u8
    for fn in ir.get("functions", []):
        if fn.get("name") == "main" and "_tf_exit_u8" in used_helpers:
            fn["ret"] = "u8"

    # Keep only structs/enums/fns plus our stub signatures for lowering
    ir["functions"] = list(ir.get("functions", [])) + helper_stubs
    return ir, fn_rename, used_helpers


def _strip_stub_defs(blood_code: str) -> str:
    """Remove generated empty stub bodies for _tf_* helpers before appending real implementations."""
    lines = blood_code.splitlines()
    out: list[str] = []
    skip = False
    depth = 0
    for line in lines:
        if not skip and re.match(r"^(?:pub\s+)?fn\s+(?:port_)?_tf_[a-zA-Z0-9_]+\s*[<(]", line):
            skip = True
            depth = line.count("{") - line.count("}")
            if depth <= 0 and "{" in line:
                skip = False
            continue
        if skip:
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                skip = False
            continue
        out.append(line)
    return "\n".join(out)


def _compute_effects(blood_code: str) -> dict[str, set[str]]:
    """Compute transitive Blood effect sets for every function in generated code."""
    fn_bodies: dict[str, str] = {}
    lines = blood_code.splitlines()
    cur_name: str | None = None
    cur_lines: list[str] = []
    depth = 0
    for line in lines:
        if cur_name is None:
            m = re.match(r"^(?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[<(]", line)
            if m:
                cur_name = m.group(1)
                cur_lines = [line]
                depth = line.count("{") - line.count("}")
                if depth <= 0 and "{" in line:
                    fn_bodies[cur_name] = "\n".join(cur_lines)
                    cur_name = None
        else:
            cur_lines.append(line)
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                fn_bodies[cur_name] = "\n".join(cur_lines)
                cur_name = None

    effects: dict[str, set[str]] = {n: set() for n in fn_bodies}
    for name, body in fn_bodies.items():
        for callee, effs in _EFFECT_MAP.items():
            if callee in body:
                effects[name].update(effs)

    # Fixed-point propagation
    changed = True
    while changed:
        changed = False
        for name, body in fn_bodies.items():
            for other, o_effs in effects.items():
                if other != name and o_effs and re.search(rf"\b{re.escape(other)}\s*\(", body):
                    before = len(effects[name])
                    effects[name].update(o_effs)
                    if len(effects[name]) > before:
                        changed = True
    return effects


def _inject_effects_and_host(blood_code: str, effects: dict[str, set[str]]) -> str:
    """Annotate functions with `needs { ... }` and wrap main() body in `provide { std.sys.Host }`."""
    out_lines: list[str] = []
    in_main = False
    main_depth = 0
    main_opened = False
    for line in blood_code.splitlines():
        m = re.match(r"^((?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[<(].*?)(\s*\{)\s*$", line)
        if m and not in_main:
            head, name, brace = m.group(1), m.group(2), m.group(3)
            effs = sorted(effects.get(name) or set())
            if name in ("main", "port_main"):
                in_main = True
                main_depth = 1
                main_opened = True
                # main provides std.sys.Host rather than leaking needs
                out_lines.append("pub fn main() -> u8 {")
                out_lines.append("    provide { std.sys.Host } {")
                continue
            if effs and "needs {" not in head:
                line = f"{head} needs {{ {', '.join(effs)} }}{brace}"
        if in_main and main_opened:
            main_depth += line.count("{") - line.count("}")
            if main_depth <= 0:
                out_lines.append("    }")
                out_lines.append("}")
                in_main = False
                main_opened = False
                continue
            out_lines.append("    " + line)
            continue
        out_lines.append(line)
    return "\n".join(out_lines)


def _annotate_mut_call_sites(blood_code: str) -> str:
    """Generically insert `mut ` at call sites for any function parameter declared `mut`."""
    mut_params: dict[str, set[int]] = {}
    for m in re.finditer(r"(?m)^(?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)", blood_code):
        fname, params_str = m.group(1), m.group(2)
        if not params_str.strip():
            continue
        idxs: set[int] = set()
        depth = 0
        parts: list[str] = []
        cur: list[str] = []
        for ch in params_str:
            if ch in "<([":
                depth += 1
            elif ch in ">)]":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        if cur:
            parts.append("".join(cur).strip())
        for i, p in enumerate(parts):
            if p.startswith("mut "):
                idxs.add(i)
        if idxs:
            mut_params[fname] = idxs

    if not mut_params:
        return blood_code

    def _split_call_args(s: str) -> list[str]:
        parts: list[str] = []
        cur: list[str] = []
        depth = 0
        in_str = False
        esc = False
        for ch in s:
            if in_str:
                cur.append(ch)
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
                cur.append(ch)
            elif ch in "([{<":
                depth += 1
                cur.append(ch)
            elif ch in ")]}>":
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                parts.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        if cur:
            parts.append("".join(cur))
        return parts

    out_lines: list[str] = []
    for line in blood_code.splitlines():
        if re.match(r"^(?:pub\s+)?fn\s+", line):
            out_lines.append(line)
            continue
        for fname, idxs in mut_params.items():
            pos = 0
            while True:
                m = re.search(rf"\b{re.escape(fname)}\(", line[pos:])
                if not m:
                    break
                start = pos + m.end()
                depth = 1
                i = start
                while i < len(line) and depth > 0:
                    if line[i] == "(":
                        depth += 1
                    elif line[i] == ")":
                        depth -= 1
                    i += 1
                if depth != 0:
                    break
                arg_str = line[start:i - 1]
                args = _split_call_args(arg_str)
                changed = False
                for idx in idxs:
                    if idx < len(args):
                        stripped = args[idx].lstrip()
                        if stripped and not stripped.startswith("mut ") and not stripped.startswith("move "):
                            lead = args[idx][:len(args[idx]) - len(stripped)]
                            args[idx] = f"{lead}mut {stripped}"
                            changed = True
                if changed:
                    new_args = ",".join(args)
                    line = line[:start] + new_args + line[i - 1:]
                    pos = start + len(new_args) + 1
                else:
                    pos = i
        out_lines.append(line)
    return "\n".join(out_lines)


def _relax_borrowed_str_moves(blood_code: str) -> str:
    """For Rust `&str` params lowered as `move p: str`, relax to borrowed `p: str` at signature and call sites."""
    move_str_params: dict[str, set[int]] = {}
    new_lines: list[str] = []
    for line in blood_code.splitlines():
        m = re.match(r"^((?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:<[^>]*>)?\s*\()([^)]*)(\).*)$", line)
        if m:
            prefix, fname, params_str, suffix = m.group(1), m.group(2), m.group(3), m.group(4)
            parts = [p.strip() for p in params_str.split(",")] if params_str.strip() else []
            idxs: set[int] = set()
            for i, p in enumerate(parts):
                if re.match(r"^move\s+[a-zA-Z_][a-zA-Z0-9_]*\s*:\s*str\s*$", p):
                    parts[i] = p[len("move "):]
                    idxs.add(i)
            if idxs:
                move_str_params[fname] = idxs
                line = f"{prefix}{', '.join(parts)}{suffix}"
        new_lines.append(line)

    if not move_str_params:
        return "\n".join(new_lines)

    out_lines: list[str] = []
    for line in new_lines:
        if re.match(r"^(?:pub\s+)?fn\s+", line):
            out_lines.append(line)
            continue
        for fname, idxs in move_str_params.items():
            pos = 0
            while True:
                m = re.search(rf"\b{re.escape(fname)}\(", line[pos:])
                if not m:
                    break
                start = pos + m.end()
                depth = 1
                i = start
                while i < len(line) and depth > 0:
                    if line[i] == "(":
                        depth += 1
                    elif line[i] == ")":
                        depth -= 1
                    i += 1
                if depth != 0:
                    break
                arg_str = line[start:i - 1]
                # Simple top-level comma split
                args: list[str] = []
                cur: list[str] = []
                d = 0
                in_s = False
                esc = False
                for ch in arg_str:
                    if in_s:
                        cur.append(ch)
                        if esc:
                            esc = False
                        elif ch == "\\":
                            esc = True
                        elif ch == '"':
                            in_s = False
                    elif ch == '"':
                        in_s = True
                        cur.append(ch)
                    elif ch in "([{<":
                        d += 1
                        cur.append(ch)
                    elif ch in ")]}>":
                        d -= 1
                        cur.append(ch)
                    elif ch == "," and d == 0:
                        args.append("".join(cur))
                        cur = []
                    else:
                        cur.append(ch)
                if cur:
                    args.append("".join(cur))
                changed = False
                for idx in idxs:
                    if idx < len(args):
                        stripped = args[idx].lstrip()
                        if stripped.startswith("move "):
                            lead = args[idx][:len(args[idx]) - len(stripped)]
                            args[idx] = f"{lead}{stripped[len('move '):]}"
                            changed = True
                if changed:
                    new_args = ",".join(args)
                    line = line[:start] + new_args + line[i - 1:]
                    pos = start + len(new_args) + 1
                else:
                    pos = i
        out_lines.append(line)
    return "\n".join(out_lines)


def _fix_ownership_patterns(blood_code: str) -> str:
    """Fix generic Blood ownership patterns when lowering Rust &str / Vec indexing."""
    lines = blood_code.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*let\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*_col\[_idx\])\s*$", ln)
        if m:
            vname = m.group(2)
            window = "\n".join(lines[i + 1:i + 8])
            if re.search(rf"\.push\(\s*move\s+{re.escape(vname)}\s*\)", window):
                lines[i] = f"{m.group(1)}.clone()"
    blood_code = "\n".join(lines)
    blood_code = re.sub(
        r"(\b[a-zA-Z_][a-zA-Z0-9_]*\s*:\s*[a-zA-Z_][a-zA-Z0-9_]*\[\d+u64\])(?!\.clone\()",
        r"\1.clone()",
        blood_code,
    )
    blood_code = re.sub(
        r"(\.push\(\s*)move\s+([a-zA-Z_][a-zA-Z0-9_]*)(\s*\))",
        r"\1\2.clone()\3",
        blood_code,
    )
    # 4. Indexed assignment `vec[idx] = param` where param is a read borrow: clone it so ownership is clean.
    blood_code = re.sub(
        r"^(\s*[a-zA-Z_][a-zA-Z0-9_]*\[[^\]]+\]\s*=\s*)([a-zA-Z_][a-zA-Z0-9_]*)(\s*)$",
        r"\1\2.clone()\3",
        blood_code,
        flags=re.MULTILINE,
    )
    return blood_code


def _assemble_blood_program(lowered_code: str, used_helpers: set[str]) -> str:
    """Combine lowered user code, needed generic helpers, and Blood Host effect wiring."""
    body = _strip_stub_defs(lowered_code)
    body = body.replace("_tf_env_args()", "std.os.args()")
    body = _fix_port_prefixes(body)
    helper_blocks: list[str] = []
    for name in sorted(used_helpers):
        if name in CLI_IO_HELPERS:
            helper_blocks.append(CLI_IO_HELPERS[name])
        elif name in STD_VALUE_HELPERS:
            helper_blocks.append(STD_VALUE_HELPERS[name])
    combined = "\n\n".join(helper_blocks + [body]).strip() + "\n"
    combined = _relax_borrowed_str_moves(combined)
    combined = _annotate_mut_call_sites(combined)
    combined = _fix_ownership_patterns(combined)
    effects = _compute_effects(combined)
    return _inject_effects_and_host(combined, effects) + "\n"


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

    # Step 1: strict scope check
    scope_blockers = check_cli_crate_scope(crate_dir)
    if scope_blockers:
        return {
            "status": "blocked",
            "crate": str(crate_dir),
            "blockers": scope_blockers,
        }

    # Step 2: extract HIR via rustc_ir in --network=none Docker
    raw_ir, ir_errors = _extract_crate_hir(crate_dir, image=image)
    if not raw_ir:
        return {
            "status": "blocked",
            "crate": str(crate_dir),
            "blockers": [{"file": "src/main.rs", "line": 0, "kind": "ir_extraction", "reason": e} for e in ir_errors],
        }

    # Step 3: rewrite cross-module names and CLI/std calls generically
    synth_ir, fn_rename, used_helpers = _build_synthetic_ir(raw_ir)

    # Step 4: lower to Blood using existing HIR lowering engine
    lowered = lower_rust_ir_to_blood(synth_ir)
    blocked_items = [b for b in (lowered.get("blocked") or []) if not str(b.get("name", "")).startswith("_tf_")]
    if blocked_items:
        return {
            "status": "blocked",
            "crate": str(crate_dir),
            "blockers": blocked_items,
            "fn_count": len(raw_ir.get("functions", [])),
        }

    blood_src = _assemble_blood_program(lowered.get("blood_code", ""), used_helpers)

    # Step 5: write all-Blood project (no Rust, no bridge, no AI)
    out_dir = out_dir.resolve()
    mkdir(out_dir)
    pkg_name = re.sub(r"[^a-zA-Z0-9_]", "_", crate_dir.name) or "app"
    atomic(out_dir / "package.blood", f'Package {{\n    name: "{pkg_name}"\n    version: "0.1.0"\n}}\n'.encode("utf-8"))
    atomic(out_dir / "main.blood", blood_src.encode("utf-8"))

    # Step 6: build in --network=none Docker to confirm it compiles cleanly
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
        report["blockers"] = [{"file": "main.blood", "line": 0, "kind": "blood_build", "reason": build_log[-1500:]}]
    atomic(out_dir / "convert_report.json", (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    return report
