"""Compiler-backed Rust IR extraction (rustc_driver) and Blood lowering."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .core import Problem, require

DEFAULT_SANDBOX_IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or "tf-sandbox:latest"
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
    m = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64); (\d+)\]", ty)
    if m:
        return m.group(1), int(m.group(2))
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
    if ty in ("&str", "String", "std::string::String", "alloc::string::String"):
        return "str"
    if ty == "usize":
        return "u64"
    if ty == "isize":
        return "i64"
    return ty


def _check_ty(ty: str, known_types: set[str], *, allow_string: bool = True) -> str:
    if ty in ("String", "std::string::String", "alloc::string::String") and allow_string:
        return "str"
    if ty in _SCALARS or ty in known_types or ty == "()" or _is_fixed_array(ty) is not None:
        return ty
    opt_inner = parse_option_type(ty)
    if opt_inner is not None:
        inner_checked = _check_ty(_normalize_inner_ty(opt_inner), known_types, allow_string=allow_string)
        return f"Option<{inner_checked}>"
    res_pair = parse_result_type(ty)
    if res_pair is not None:
        ok_ty, err_ty = res_pair
        ok_checked = _check_ty(_normalize_inner_ty(ok_ty), known_types, allow_string=allow_string)
        err_checked = _check_ty(_normalize_inner_ty(err_ty), known_types, allow_string=allow_string)
        return f"Result<{ok_checked}, {err_checked}>"
    raise Problem(f"unsupported Rust type {ty}")


def _lower_pat(pat: dict[str, Any], known_enums: dict[str, dict[str, Any]]) -> str:
    kind = pat["kind"]
    if kind == "bind":
        return pat["name"]
    if kind == "wild":
        return "_"
    if kind == "lit":
        ty = pat["ty"]
        val = pat["value"]
        if ty in _INT_TYPES:
            return f"{val}{ty}"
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
        # Path is like `Shape::Circle` -> `Shape.Circle`, or `Option::Some` -> `.Some`
        raw_p = pat["path"]
        builtin = _builtin_opt_res_ctor(raw_p)
        if builtin is not None:
            inner = ", ".join(_lower_pat(p, known_enums) for p in pat["pats"])
            return f"{builtin}({inner})"
        path = raw_p.replace("::", ".")
        enum_name = path.split(".")[0]
        if enum_name not in known_enums:
            raise Problem(f"unsupported pattern enum {enum_name}")
        inner = ", ".join(_lower_pat(p, known_enums) for p in pat["pats"])
        return f"{path}({inner})"
    if kind == "struct":
        path = pat["path"].replace("::", ".")
        enum_name = path.split(".")[0]
        if enum_name not in known_enums:
            raise Problem(f"unsupported pattern struct/enum {enum_name}")
        fs = ", ".join(f"{f['name']}: {_lower_pat(f['pat'], known_enums)}" for f in pat["fields"])
        return f"{path} {{ {fs} }}"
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


def _lower_expr(
    node: dict[str, Any],
    known_types: set[str],
    known_enums: dict[str, dict[str, Any]],
    fn_map: dict[str, str],
    allow_enums: bool,
) -> str:
    kind = node["kind"]
    if kind == "unsupported":
        raise Problem(node.get("reason", "unsupported Rust expression"))
    if kind == "lit":
        ty = _check_ty(node["ty"], known_types)
        val = node["value"]
        if ty in _INT_TYPES:
            return f"{val}{ty}"
        if ty == "f64":
            return f"{float(val)}f64"
        if ty == "bool":
            return val
        if ty == "str":
            return json.dumps(val, ensure_ascii=False)
        raise Problem(f"unsupported literal type {ty}")
    if kind == "unit":
        return "()"
    if kind == "local":
        return "me" if node["name"] == "self" else node["name"]
    if kind == "ctor":
        builtin = _builtin_opt_res_ctor(node["path"])
        if builtin is not None:
            return builtin
        if not allow_enums:
            raise Problem("unsupported Rust enum constructor")
        return node["path"].replace("::", ".")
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
        raise Problem(f"unsupported path {node['path']}")
    if kind == "unary":
        op = node["op"]
        if op not in ("-", "!"):
            raise Problem(f"unsupported unary op {op}")
        inner = _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums)
        return f"({op}{inner})"
    if kind == "bin":
        op = node["op"]
        if op not in _BIN_OPS:
            raise Problem(f"unsupported binary op {op}")
        left = _lower_expr(node["left"], known_types, known_enums, fn_map, allow_enums)
        right = _lower_expr(node["right"], known_types, known_enums, fn_map, allow_enums)
        if op in ("<<", ">>") and node["ty"] in _INT_TYPES and node["right"].get("ty") != node["ty"]:
            right = f"({right}).to_{node['ty']}()"
        return f"({left} {op} {right})"
    if kind == "if":
        cond = _lower_expr(node["cond"], known_types, known_enums, fn_map, allow_enums)
        then_s = _lower_expr(node["then"], known_types, known_enums, fn_map, allow_enums)
        if node["else"] is None:
            return f"if {cond} {{ {then_s} }}"
        else_s = _lower_expr(node["else"], known_types, known_enums, fn_map, allow_enums)
        return f"if {cond} {{ {then_s} }} else {{ {else_s} }}"
    if kind == "block":
        lines = []
        for st in node["stmts"]:
            if st["kind"] == "let":
                _check_ty(st["ty"], known_types)
                init = _lower_expr(st["init"], known_types, known_enums, fn_map, allow_enums)
                lines.append(f"let {st['name']}: {st['ty']} = {init}")
            elif st["kind"] == "expr_stmt":
                lines.append(_lower_expr(st["expr"], known_types, known_enums, fn_map, allow_enums))
            else:
                raise Problem("unsupported statement")
        if node["tail"] is not None:
            lines.append(_lower_expr(node["tail"], known_types, known_enums, fn_map, allow_enums))
        if not lines:
            return "()"
        return "{\n    " + "\n    ".join(lines) + "\n}"
    if kind == "struct_lit" and node["path"].endswith("RangeTo"):
        end = _lower_expr(node["fields"][0]["expr"], known_types, known_enums, fn_map, allow_enums)
        return f"0u64..{end}"
    if kind == "struct_lit":
        _check_ty(node["ty"], known_types)
        raw_path = node["path"].replace("::", ".")
        short_name = raw_path.split(".")[-1]
        path = short_name if short_name in known_types else raw_path
        fs = ", ".join(
            f"{f['name']}: {_lower_expr(f['expr'], known_types, known_enums, fn_map, allow_enums)}"
            for f in node["fields"]
        )
        return f"{path} {{ {fs} }}"
    if kind == "field":
        base = _lower_expr(node["base"], known_types, known_enums, fn_map, allow_enums)
        fname = f"f{node['field']}" if node["field"].isdigit() else node["field"]
        return f"{base}.{fname}"
    if kind == "call":
        if node["callee"].get("kind") == "ctor":
            cpath = node["callee"]["path"].replace("::", ".")
            cname = cpath.split(".")[-1]
            if cname in known_types and cname not in known_enums:
                args = [_lower_expr(a, known_types, known_enums, fn_map, allow_enums) for a in node["args"]]
                fs = ", ".join(f"f{i}: {a}" for i, a in enumerate(args))
                return f"{cname} {{ {fs} }}"
        callee = _lower_expr(node["callee"], known_types, known_enums, fn_map, allow_enums)
        args = ", ".join(
            _lower_expr(a, known_types, known_enums, fn_map, allow_enums)
            for a in node["args"]
        )
        return f"{callee}({args})"
    if kind == "match":
        if not allow_enums:
            raise Problem("unsupported Rust match")
        scrut = _lower_expr(node["scrut"], known_types, known_enums, fn_map, allow_enums)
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
            body = _lower_expr(arm["body"], known_types, known_enums, fn_map, allow_enums)
            raw_pat = arm["pat"]
            if raw_pat.get("kind") == "or":
                if _has_bind(raw_pat):
                    raise Problem("unsupported or-pattern with bindings")
                for sub_pat in raw_pat.get("pats", []):
                    pat = _lower_pat(sub_pat, known_enums)
                    arms.append(f"        {pat} => {body},")
            else:
                pat = _lower_pat(raw_pat, known_enums)
                arms.append(f"        {pat} => {body},")
        return "match " + scrut + " {\n" + "\n".join(arms) + "\n    }"
    if kind == "loop":
        body = _lower_expr(node["body"], known_types, known_enums, fn_map, allow_enums)
        if not body.startswith("{"):
            body = "{ " + body + " }"
        return f"while true {body}"
    if kind == "break":
        return "break"
    if kind == "continue":
        return "continue"
    if kind == "return":
        if node["expr"] is None:
            return "return"
        return "return " + _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums)
    if kind == "assign":
        lhs = _lower_expr(node["lhs"], known_types, known_enums, fn_map, allow_enums)
        rhs = _lower_expr(node["rhs"], known_types, known_enums, fn_map, allow_enums)
        return f"{lhs} = {rhs}"
    if kind == "cast":
        tgt = _check_ty(node["ty"], known_types)
        if tgt not in _INT_TYPES:
            raise Problem(f"unsupported cast target {tgt}")
        inner = _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums)
        return f"({inner}).to_{tgt}()"
    if kind == "addr_of":
        if node.get("mut"):
            raise Problem("unsupported &mut borrow expression")
        return _lower_expr(node["expr"], known_types, known_enums, fn_map, allow_enums)
    if kind == "index":
        base = _lower_expr(node["base"], known_types, known_enums, fn_map, allow_enums)
        idx_node = node["idx"]
        if idx_node["kind"] == "struct_lit" and idx_node["path"].endswith("RangeTo"):
            end = _lower_expr(idx_node["fields"][0]["expr"], known_types, known_enums, fn_map, allow_enums)
            return f"{base}[0u64..{end}]"
        idx = _lower_expr(idx_node, known_types, known_enums, fn_map, allow_enums)
        return f"{base}[{idx}]"
    if kind == "method_call":
        meth = node["method"]
        recv = _lower_expr(node["recv"], known_types, known_enums, fn_map, allow_enums)
        args = [_lower_expr(a, known_types, known_enums, fn_map, allow_enums) for a in node["args"]]
        if meth == "len" and not args:
            return f"{recv}.len()"
        if meth == "is_empty" and not args and node["recv"].get("ty") in ("str", "String", "&[u8]", "[u8]"):
            return f"({recv}.len() == 0u64)"
        if meth == "min" and len(args) == 1:
            return f"std.num.min({recv}, {args[0]})"
        if meth == "max" and len(args) == 1:
            return f"std.num.max({recv}, {args[0]})"
        if meth == "saturating_sub" and len(args) == 1 and node["ty"] in ("u8", "u16", "u32", "u64"):
            return f"_sat_sub_{node['ty']}({recv}, {args[0]})"
        if meth == "contains" and len(args) == 1 and node["recv"].get("ty") in ("&[u8]", "[u8]"):
            return f"_slice_contains_u8({recv}, {args[0]})"
        if meth in ("wrapping_mul", "wrapping_add", "wrapping_sub") and len(args) == 1 and node["ty"] == "u64":
            return f"_{meth}_u64({recv}, {args[0]})"
        if f"{node['recv'].get('ty')}.{meth}" in fn_map:
            mfn = fn_map[f"{node['recv'].get('ty')}.{meth}"]
            all_args = ", ".join([recv, *args])
            return f"{mfn}({all_args})"
        raise Problem(f"unsupported method call {meth}")
    if kind == "assign_op":
        op = node["op"].removesuffix("=")
        if op not in _BIN_OPS:
            raise Problem(f"unsupported assign op {node['op']}")
        lhs = _lower_expr(node["lhs"], known_types, known_enums, fn_map, allow_enums)
        rhs = _lower_expr(node["rhs"], known_types, known_enums, fn_map, allow_enums)
        return f"{lhs} = ({lhs} {op} {rhs})"
    raise Problem(f"unsupported expression kind {kind}")


def lower_rust_ir_to_blood(ir: dict[str, Any], *, allow_enums: bool = True) -> dict[str, Any]:
    """Lower compiler-extracted Rust IR to Blood source code + per-item status."""
    known_structs: set[str] = set()
    known_enums: dict[str, dict[str, Any]] = {}
    blocked_items: list[dict[str, str]] = []
    decls: list[str] = []

    non_copy_structs: set[str] = set()
    pending_structs = []
    for st in ir.get("structs", []):
        if st.get("blocked_reason"):
            blocked_items.append({"kind": "struct", "name": st["name"], "reason": st["blocked_reason"]})
        else:
            pending_structs.append(st)

    while pending_structs:
        next_pending = []
        progressed = False
        for st in pending_structs:
            try:
                fields_src = []
                is_copy = True
                for f in st["fields"]:
                    fty = _check_ty(f["ty"], known_structs)
                    if fty == "str" or fty in non_copy_structs:
                        is_copy = False
                    vis = "pub " if f.get("public") else ""
                    fields_src.append(f"    {vis}{f['name']}: {fty}")
                known_structs.add(st["name"])
                if not is_copy:
                    non_copy_structs.add(st["name"])
                vis = "pub " if st.get("public") else ""
                derive = "@derive(Copy, std.Eq, std.Show)" if is_copy else "@derive(std.Eq, std.Show)"
                decls.append(f"{derive}\n{vis}struct {st['name']} {{\n" + "\n".join(fields_src) + "\n}")
                progressed = True
            except Problem:
                next_pending.append(st)
        if not progressed:
            for st in next_pending:
                try:
                    for f in st["fields"]:
                        _check_ty(f["ty"], known_structs)
                except Problem as exc:
                    blocked_items.append({"kind": "struct", "name": st["name"], "reason": str(exc)})
            break
        pending_structs = next_pending

    if allow_enums:
        non_copy_enums: set[str] = set()
        for en in ir.get("enums", []):
            if en.get("blocked_reason"):
                blocked_items.append({"kind": "enum", "name": en["name"], "reason": en["blocked_reason"]})
                continue
            try:
                vars_src = []
                is_copy = True
                for v in en["variants"]:
                    if v["kind"] == "unit":
                        vars_src.append(f"    {v['name']}")
                    elif v["kind"] == "tuple":
                        ftys_list = []
                        for f in v["fields"]:
                            fty = _check_ty(f["ty"], known_structs)
                            if fty == "str" or fty in non_copy_structs or fty in non_copy_enums:
                                is_copy = False
                            ftys_list.append(fty)
                        vars_src.append(f"    {v['name']}({', '.join(ftys_list)})")
                    else:
                        fs_list = []
                        for f in v["fields"]:
                            fty = _check_ty(f["ty"], known_structs)
                            if fty == "str" or fty in non_copy_structs or fty in non_copy_enums:
                                is_copy = False
                            fs_list.append(f"{f['name']}: {fty}")
                        vars_src.append(f"    {v['name']} {{ {', '.join(fs_list)} }}")
                known_enums[en["name"]] = en
                if not is_copy:
                    non_copy_enums.add(en["name"])
                vis = "pub " if en.get("public") else ""
                derive = "@derive(Copy, std.Eq)" if is_copy else "@derive(std.Eq)"
                decls.append(f"{derive}\n{vis}enum {en['name']} {{\n" + "\n".join(vars_src) + "\n}")
            except Problem as exc:
                blocked_items.append({"kind": "enum", "name": en["name"], "reason": str(exc)})
    else:
        for en in ir.get("enums", []):
            blocked_items.append({"kind": "enum", "name": en["name"], "reason": "enums not enabled in this pass"})

    known_types = known_structs | set(known_enums.keys())
    fn_map: dict[str, str] = {}
    for fn in ir.get("functions", []):
        if not fn.get("blocked_reason"):
            fpath = fn.get("path") or fn["name"]
            sym = f"port_{fpath.replace('::', '__')}"
            fn_map[fpath.replace("::", ".")] = sym
            fn_map.setdefault(fn["name"], sym)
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
        try:
            params = []
            mut_shadows = []
            for p in fn["params"]:
                pty = _check_ty(p["ty"], known_types)
                params.append((p["name"], pty))
                if p.get("mut_param"):
                    mut_shadows.append(f"let {p['name']}: {pty} = {p['name']}")
            ret = _check_ty(fn["result"], known_types)
            body_src = _lower_expr(fn["body"], known_types, known_enums, fn_map, allow_enums)
            if not body_src.startswith("{"):
                body_src = "{\n    " + body_src + "\n}"
            if mut_shadows:
                body_src = "{\n    " + "\n    ".join(mut_shadows) + "\n    " + body_src[1:].lstrip()
            sig_params = ", ".join(f"{pn}: {'[u8]' if pt == '&[u8]' else pt}" for pn, pt in params)
            symbol = f"port_{fpath.replace('::', '__')}"
            fn_decls.append(f"pub fn {symbol}({sig_params}) -> {ret} {body_src}")
            entry = {
                "name": name,
                "path": fpath,
                "public": bool(fn.get("public", False)),
                "symbol": symbol,
                "params": [pt for _, pt in params],
                "orig_params": [p.get("orig_ty", p["ty"]) for p in fn["params"]],
                "result": ret,
            }
            emitted_fns.setdefault(name, entry)
            emitted_fns[fpath] = entry
        except Problem as exc:
            blocked_items.append({"kind": "fn", "name": fpath, "reason": str(exc)})

    blood_code = "\n\n".join(decls + fn_decls) + "\n"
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
        try:
            params = []
            mut_shadows = []
            for p in m["params"]:
                pty = _check_ty(p["ty"], known_types)
                pname = "me" if p["name"] == "self" else p["name"]
                params.append((pname, pty))
                if p.get("mut_param"):
                    mut_shadows.append(f"let {pname}: {pty} = {pname}")
            ret = _check_ty(m["result"], known_types)
            if ret == "str":
                body_src = _lower_str_return(m["body"], known_types, known_enums, fn_map, allow_enums)
            else:
                body_src = _lower_expr(m["body"], known_types, known_enums, fn_map, allow_enums)
            if not body_src.startswith("{"):
                body_src = "{\n    " + body_src + "\n}"
            sig_params = ", ".join(f"{pn}: {'[u8]' if pt == '&[u8]' else pt}" for pn, pt in params)
            fn_decls.append(f"pub fn {full}({sig_params}) -> {ret} {body_src}")
            emitted_methods[full] = {
                "name": full,
                "path": m.get("path", full),
                "public": bool(m.get("public", False)),
                "type": mtype,
                "method": mname,
                "symbol": full,
                "params": [pt for _, pt in params],
                "orig_params": [p.get("orig_ty", p["ty"]) for p in m["params"]],
                "result": ret,
            }
        except Problem as exc:
            blocked_items.append({"kind": "method", "name": full, "reason": str(exc)})

    blood_code = "\n\n".join(decls + fn_decls) + "\n"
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
    for wop, sym in (("wrapping_mul", "*"), ("wrapping_add", "+"), ("wrapping_sub", "-")):
        if f"_{wop}_u64(" in blood_code:
            blood_code = f"@overflow(wrap)\npriv fn _{wop}_u64(a: u64, b: u64) -> u64 {{ a {sym} b }}\n\n" + blood_code
    for uty in ("u8", "u16", "u32", "u64"):
        if f"_sat_sub_{uty}(" in blood_code:
            blood_code = f"priv fn _sat_sub_{uty}(a: {uty}, b: {uty}) -> {uty} {{ if a > b {{ a - b }} else {{ 0{uty} }} }}\n\n" + blood_code
    return {
        "blood_code": blood_code,
        "structs": sorted(known_structs),
        "enums": sorted(known_enums.keys()),
        "functions": emitted_fns,
        "methods": emitted_methods,
        "blocked": blocked_items,
    }
