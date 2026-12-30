"""Deterministic Rust-to-Blood single-function port with Rust oracle and --network=none sandbox."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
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
    parse_vec_type,
)
from .translate import translate
from .translate_cases import cases as generate_cases

DEFAULT_SANDBOX_IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or "tf-sandbox:latest"


@dataclass
class PortCase:
    args: list[Any]
    expected: Any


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
    if isinstance(value, dict) and "__struct__" in value:
        fields = ", ".join(f"{k}: {_blood_literal(v, t)}" for k, (v, t) in value["fields"].items())
        return f"{value['__struct__']} {{ {fields} }}"
    if kind == "bool":
        return "true" if value else "false"
    if kind in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64"):
        return f"{int(value)}{kind}"
    if kind == "usize":
        return f"{int(value)}u64"
    if kind == "isize":
        return f"{int(value)}i64"
    if kind == "f64":
        return f"{float(value)}f64"
    if kind in ("str", "String"):
        return json.dumps(str(value), ensure_ascii=False)
    if kind == "&[u8]":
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
    if isinstance(value, dict) and "__struct__" in value:
        fields = ", ".join(f"{k}: {_rust_literal(v, t)}" for k, (v, t) in value["fields"].items())
        return f"{value['__struct__']} {{ {fields} }}"
    if kind == "bool":
        return "true" if value else "false"
    if kind in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize"):
        return f"{int(value)}_{kind}"
    if kind == "f64":
        return f"{float(value)}_f64"
    if kind == "str":
        return json.dumps(str(value), ensure_ascii=False)
    if kind == "String":
        return f"String::from({json.dumps(str(value), ensure_ascii=False)})"
    if kind == "&[u8]":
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
        if param_types and raw_args and isinstance(raw_args[0], dict) and ("__enum__" in raw_args[0] or "__struct__" in raw_args[0]):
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
        if raw_args and isinstance(raw_args[0], dict) and ("__enum__" in raw_args[0] or "__struct__" in raw_args[0]) and not (moved_params and moved_params[0]):
            return f"({args_lits[0]}).{meth}({', '.join(args_lits[1:])})"
        return f"{ty_name}.{meth}({', '.join(args_lits)})"
    return f"{symbol}({', '.join(args_lits)})"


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
    scalar_types = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize", "f64", "bool"}
    if all(t in scalar_types for t in param_types):
        batch, = generate_cases({"fn": {"params": param_types}}, count, seed, low, high)
        return batch["inputs"]

    def _resolve_known(ty: str, table: dict[str, Any]) -> str | None:
        if ty in table:
            return ty
        if "::" in ty and not ty.startswith(("std::", "core::", "alloc::")):
            short = ty.split("::")[-1]
            if short in table:
                return short
        return None

    def _pool(ty: str, depth: int = 0) -> list[Any]:
        if depth > 3:
            raise Problem(f"recursive type depth exceeded for case generation: {ty}")
        if ty == "bool":
            return [False, True]
        if ty in ("u8", "u16", "u32", "u64", "usize"):
            return [0, 1, 2, 7, 100]
        if ty in ("i8", "i16", "i32", "i64", "isize"):
            return [-10, -1, 0, 1, 42]
        if ty == "f64":
            return [-1.5, 0.0, 1.0, 3.25]
        if ty in ("str", "String", "&str", "std::string::String", "alloc::string::String"):
            return ["", "a", "hello", "café", "🦀"]
        if ty == "&[u8]":
            return [[], [0], [65, 65, 65], [65, 66, 67], [65, 0, 67], [255, 0, 128], [1, 2, 3, 4, 5]]
        fm = re.fullmatch(r"\[(i8|u8|i16|u16|i32|u32|i64|u64); (\d+)\]", ty)
        if fm and int(fm.group(2)) <= 64:
            n = int(fm.group(2))
            return [[0] * n, [1] * n, [i % 127 for i in range(n)]]
        opt_inner = parse_option_type(ty)
        if opt_inner is not None:
            ep = _pool(opt_inner, depth + 1)
            return [{"__option__": "None"}] + [{"__option__": "Some", "value": x, "ty": opt_inner} for x in ep[:3]]
        res_pair = parse_result_type(ty)
        if res_pair is not None:
            ok_ty, err_ty = res_pair
            okp = _pool(ok_ty, depth + 1)
            errp = _pool(err_ty, depth + 1)
            return (
                [{"__result__": "Ok", "value": x, "ty": ok_ty} for x in okp[:2]]
                + [{"__result__": "Err", "value": x, "ty": err_ty} for x in errp[:2]]
            )
        vec_inner = parse_vec_type(ty)
        if vec_inner is not None:
            ep = _pool(vec_inner, depth + 1)
            return [[], [ep[0]], [ep[0], ep[0]], [ep[i % len(ep)] for i in range(5)]]
        slice_inner = parse_slice_type(ty)
        if slice_inner is not None:
            ep = _pool(slice_inner, depth + 1)
            return [[], [ep[0]], [ep[0], ep[0]], [ep[i % len(ep)] for i in range(5)]]
        map_pair = parse_map_type(ty)
        if map_pair is not None:
            k_ty, v_ty = map_pair
            kp = _pool(k_ty, depth + 1)
            vp = _pool(v_ty, depth + 1)
            return [
                {"__map__": [], "kty": k_ty, "vty": v_ty},
                {"__map__": [(kp[0], vp[0])], "kty": k_ty, "vty": v_ty},
                {"__map__": [(kp[0], vp[0]), (kp[0], vp[1 % len(vp)])], "kty": k_ty, "vty": v_ty},
                {"__map__": [(kp[i], vp[i % len(vp)]) for i in range(min(4, len(kp)))], "kty": k_ty, "vty": v_ty},
            ]
        set_inner = parse_set_type(ty)
        if set_inner is not None:
            ep = _pool(set_inner, depth + 1)
            return [
                {"__set__": [], "ty": set_inner},
                {"__set__": [ep[0]], "ty": set_inner},
                {"__set__": [ep[0], ep[0]], "ty": set_inner},
                {"__set__": ep[:min(4, len(ep))], "ty": set_inner},
            ]
        if ty == "()":
            return [None]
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
                        f_pools = [_pool(f["ty"], depth + 1)[:4] for f in vfields]
                        for idx in range(min(4, max(len(p) for p in f_pools))):
                            out.append({
                                "__enum__": ekey,
                                "variant": v["name"],
                                "fields": [(p[idx % len(p)], f["ty"]) for f, p in zip(vfields, f_pools)],
                            })
                    elif vkind == "struct":
                        f_pools = [_pool(f["ty"], depth + 1)[:4] for f in vfields]
                        for idx in range(min(4, max(len(p) for p in f_pools))):
                            out.append({
                                "__enum__": ekey,
                                "variant": v["name"],
                                "named_fields": {
                                    f["name"]: (p[idx % len(p)], f["ty"]) for f, p in zip(vfields, f_pools)
                                },
                            })
                if out:
                    return out
        skey = _resolve_known(ty, structs)
        if skey is not None:
            s = structs[skey]
            fields = s.get("fields", [])
            if fields:
                f_pools = [_pool(f["ty"], depth + 1)[:4] for f in fields]
                out = []
                for idx in range(min(6, max(len(p) for p in f_pools))):
                    fmap = {f["name"]: (p[idx % len(p)], f["ty"]) for f, p in zip(fields, f_pools)}
                    out.append({"__struct__": skey, "fields": fmap})
                return out
        raise Problem(f"unsupported parameter type for automatic case generation: {ty}")

    pools = [_pool(t) for t in param_types]
    if not pools:
        return [[]]
    max_len = max(len(p) for p in pools)
    rows: list[list[Any]] = []
    for i in range(max_len):
        rows.append([p[i % len(p)] for p in pools])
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
                elif opt_inner in ("str", "String"):
                    ival = json.loads(inner_s)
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
        elif result_type in ("str", "String"):
            val = json.loads(s)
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
                out = [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert {rv}.len() == {len(items)}u64",
                ]
                for i, x in enumerate(items):
                    ev = _next_tmp("ve")
                    sub = _emit_blood_bool(ev, x, expected["ty"])
                    out.append(f"{indent}assert match {rv}.get_cloned({i}u64) {{ .Some({ev}) => {sub}, .None => false, }}")
                return out
            if isinstance(expected, dict) and "__struct__" in expected:
                rv = _next_tmp("st")
                out = [f"{indent}let {rv} = {expr}"]
                for fname, (fval, fty) in expected["fields"].items():
                    out.extend(_emit_blood_asserts(f"{rv}.{fname}", fval, fty, indent))
                return out
            if isinstance(expected, dict) and "__enum__" in expected:
                rv = _next_tmp("en")
                return [
                    f"{indent}let {rv} = {expr}",
                    f"{indent}assert {_emit_blood_bool(rv, expected, ty)}",
                ]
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
                checks = [f"({expr}.len() == {len(items)}u64)"]
                for i, x in enumerate(items):
                    ev = _next_tmp("ve")
                    sub = _emit_blood_bool(ev, x, expected["ty"])
                    checks.append(f"(match {expr}.get_cloned({i}u64) {{ .Some({ev}) => {sub}, .None => false, }})")
                return "(" + " && ".join(checks) + ")"
            if isinstance(expected, dict) and "__struct__" in expected:
                checks = [
                    _emit_blood_bool(f"{expr}.{fname}", fval, fty)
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
            return f"({expr} == {_blood_literal(expected, ty)})"

        assertions = []
        for idx, case in enumerate(cases):
            call_lits = [_blood_literal(v, t) for v, t in zip(case.args, param_types)]
            call = _format_blood_call(symbol, call_lits, case.args, moved_params=moved_params)
            if result_type == "()":
                assertions.append(f"    {call}")
            else:
                assertions.extend(_emit_blood_asserts(call, case.expected, result_type))

        test_code = base_code + '\n\ntest "rust_oracle_cases" {\n' + "\n".join(assertions) + "\n}\n"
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
