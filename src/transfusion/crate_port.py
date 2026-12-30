"""Whole-Cargo-crate vendoring, compiler analysis (RUSTC_WRAPPER), and sandboxed oracle verification."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .core import Problem, atomic, mkdir
from .port import (
    DEFAULT_SANDBOX_IMAGE,
    PortCase,
    _blood_literal,
    _format_blood_call,
    _generate_inputs_for_ir,
    _rust_literal,
    _verify_blood_package,
)
from .rust_ir import (
    RUSTC_IR_RS,
    _is_fixed_array,
    count_crate_functions,
    detect_rust_edition,
    lower_rust_ir_to_blood,
    parse_option_type,
    parse_result_type,
)


def find_cargo_roots(root: Path) -> list[Path]:
    """Return top-level Cargo workspace/package directories under root."""
    root = root.resolve()
    if (root / "Cargo.toml").is_file():
        return [root]
    candidates: list[Path] = []
    for depth1 in sorted(root.iterdir()):
        if not depth1.is_dir() or depth1.name in ("target", ".git"):
            continue
        if (depth1 / "Cargo.toml").is_file():
            candidates.append(depth1)
            continue
        for depth2 in sorted(depth1.iterdir()):
            if not depth2.is_dir() or depth2.name in ("target", ".git"):
                continue
            if (depth2 / "Cargo.toml").is_file():
                candidates.append(depth2)
    return candidates


def _first_error_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in lines:
        if ln.startswith("error[") or ln.startswith("error:"):
            return ln[:220]
    for ln in lines:
        if "error" in ln.lower() or "failed" in ln.lower():
            return ln[:220]
    return (lines[-1][:220] if lines else "unknown error")


def _normalize_error(err: str) -> str:
    first = _first_error_line(err)
    first = re.sub(r"/tmp/[^\s:]+", "<tmp>", first)
    first = re.sub(r"/work/[^\s:]+", "<work>", first)
    return first


def _copy_crate_disposable(src: Path, dst: Path) -> None:
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("target", ".git", "node_modules"),
    )


PINNED_TOOLCHAIN = "nightly-2026-12-20"


def _find_stage_root(manifest_dir: Path) -> Path:
    """Include sibling path dependencies escaping manifest_dir by finding their common ancestor."""
    manifest_dir = manifest_dir.resolve()
    paths = [manifest_dir]
    for toml in manifest_dir.rglob("Cargo.toml"):
        if "target" in toml.parts or "vendor" in toml.parts or ".git" in toml.parts:
            continue
        txt = toml.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'\bpath\s*=\s*"([^"]+)"', txt):
            rel = m.group(1)
            if rel.startswith("."):
                resolved = (toml.parent / rel).resolve()
                if resolved.exists():
                    paths.append(resolved)
    common = Path(os.path.commonpath([str(p) for p in paths]))
    return common


def _detect_toolchain_note(manifest_dir: Path) -> str | None:
    """Return a note if rust-toolchain(.toml) requests a different toolchain than PINNED_TOOLCHAIN."""
    for name in ("rust-toolchain.toml", "rust-toolchain"):
        tc_file = manifest_dir / name
        if tc_file.is_file():
            txt = tc_file.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'(?m)^\s*channel\s*=\s*"([^"]+)"', txt)
            requested = m.group(1) if m else txt.strip().splitlines()[0].strip()
            if requested and requested != PINNED_TOOLCHAIN:
                return f"{name} requested '{requested}'; used pinned '{PINNED_TOOLCHAIN}' for offline analysis"
    return None


def default_vendor_cache_dir() -> Path:
    """Return a persistent vendor cache path outside OS temp directories."""
    return Path.home() / ".cache" / "transfusion" / "vendor-cache"


def _vendor_cache_key(manifest_dir: Path) -> str:
    h = hashlib.sha256()
    h.update(str(manifest_dir.resolve()).encode("utf-8"))
    for fname in ("Cargo.toml", "Cargo.lock"):
        p = manifest_dir / fname
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def _is_vendor_cache_complete(vendor_dir: Path, cfg_file: Path) -> bool:
    if not cfg_file.is_file() or not vendor_dir.is_dir():
        return False
    cfg_text = cfg_file.read_text(encoding="utf-8")
    subdirs = [p for p in vendor_dir.iterdir() if p.is_dir() and not p.name.startswith(".")]
    if "[source." in cfg_text and not subdirs:
        return False
    return all((sub / "Cargo.toml").is_file() for sub in subdirs)


def vendor_cargo_deps(
    manifest_dir: Path,
    vendor_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
) -> tuple[bool, str]:
    """Vendor dependencies in a separate container step without running build scripts."""
    manifest_dir = manifest_dir.resolve()
    if vendor_cache_dir is not None:
        key_dir = vendor_cache_dir.resolve() / _vendor_cache_key(manifest_dir)
        cfg_file = key_dir / "vendor_config.toml"
        cached_vendor = key_dir / "vendor"
        if _is_vendor_cache_complete(cached_vendor, cfg_file):
            return True, cfg_file.read_text(encoding="utf-8")
        if key_dir.exists():
            shutil.rmtree(key_dir, ignore_errors=True)
        target_vendor_parent = key_dir
        target_vendor = cached_vendor
    else:
        target_vendor_parent = vendor_dir.parent
        target_vendor = vendor_dir
    mkdir(target_vendor)
    stage_root = _find_stage_root(manifest_dir)
    rel_manifest_dir = manifest_dir.relative_to(stage_root).as_posix()
    work_dir = "/src" if rel_manifest_dir == "." else f"/src/{rel_manifest_dir}"
    with TemporaryDirectory(prefix="tf-vendor-stage-") as tmp:
        stage = Path(tmp) / "src"
        _copy_crate_disposable(stage_root, stage)
        lock_path = (stage / rel_manifest_dir / "Cargo.lock") if rel_manifest_dir != "." else (stage / "Cargo.lock")
        has_lock = lock_path.is_file()
        lock_flag = "--locked " if has_lock else ""
        try:
            proc = subprocess.run(
                [
                    "docker", "run", "--rm",
                    "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                    "-v", f"{stage.resolve()}:/src",
                    "-v", f"{target_vendor_parent.resolve()}:/out",
                    "-w", work_dir,
                    image, "sh", "-c",
                    f"cargo vendor {lock_flag}/out/vendor",
                ],
                capture_output=True, text=True, timeout=900,
            )
            combined = proc.stderr + "\n" + proc.stdout
            if (
                proc.returncode != 0
                and has_lock
                and ("--locked" in combined or "lock file" in combined or "lockfile" in combined)
            ):
                proc = subprocess.run(
                    [
                        "docker", "run", "--rm",
                        "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                        "-v", f"{stage.resolve()}:/src",
                        "-v", f"{target_vendor_parent.resolve()}:/out",
                        "-w", work_dir,
                        image, "sh", "-c",
                        "cargo vendor /out/vendor",
                    ],
                    capture_output=True, text=True, timeout=900,
                )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"Docker vendor failed: {exc}"
        if proc.returncode != 0:
            tail = "\n".join((proc.stderr + "\n" + proc.stdout).strip().splitlines()[-15:])
            return False, tail or _first_error_line(proc.stderr + "\n" + proc.stdout)
        if lock_path.is_file():
            atomic(target_vendor_parent / "Cargo.lock.updated", lock_path.read_bytes())
        if vendor_cache_dir is not None:
            atomic(target_vendor_parent / "vendor_config.toml", proc.stdout.encode("utf-8"))
        return True, proc.stdout


def _unwrap_plain_block_node(node: Any) -> Any:
    while isinstance(node, dict) and node.get("kind") == "block" and not node.get("stmts") and node.get("tail") is not None:
        node = node["tail"]
    return node


def _find_public_tuple_ctors(
    ir_structs: dict[str, Any],
    ir_methods: list[dict[str, Any]] | None,
) -> dict[str, str]:
    """Find pure pass-through public constructors for tuple structs with private fields."""
    if not ir_methods:
        return {}
    private_tuples: dict[str, list[str]] = {}
    for sname, st in ir_structs.items():
        fields = st.get("fields", [])
        if st.get("is_tuple") and fields and any(not f.get("public") for f in fields):
            ordered = sorted(
                fields,
                key=lambda f: int(f["name"][1:]) if f["name"].startswith("f") and f["name"][1:].isdigit() else 0,
            )
            private_tuples[sname] = [f["ty"] for f in ordered]
    if not private_tuples:
        return {}
    ctors: dict[str, str] = {}
    for m in ir_methods:
        if not m.get("public") or m.get("blocked_reason"):
            continue
        mtype = m.get("type", "")
        if mtype not in private_tuples or mtype in ctors:
            continue
        if m.get("result") != mtype:
            continue
        params = m.get("params", [])
        expected_tys = private_tuples[mtype]
        if [p.get("ty") for p in params] != expected_tys:
            continue
        body = _unwrap_plain_block_node(m.get("body"))
        if not isinstance(body, dict) or body.get("kind") != "call":
            continue
        callee = body.get("callee")
        if not isinstance(callee, dict) or callee.get("kind") != "ctor":
            continue
        if callee.get("path", "").split("::")[-1] != mtype:
            continue
        args = body.get("args", [])
        if len(args) != len(params):
            continue
        if all(
            isinstance(a, dict) and a.get("kind") == "local" and a.get("name") == p.get("name")
            for a, p in zip(args, params)
        ):
            ctors[mtype] = m["name"]
    return ctors


def _find_public_field_getters(
    ir_structs: dict[str, Any],
    ir_methods: list[dict[str, Any]] | None,
) -> dict[tuple[str, str], str]:
    """Find pure pass-through public field getters (`pub fn f(&self) -> T { self.field }`) for private fields."""
    if not ir_methods:
        return {}
    getters: dict[tuple[str, str], str] = {}
    for m in ir_methods:
        if not m.get("public") or m.get("blocked_reason"):
            continue
        mtype = m.get("type", "")
        st = ir_structs.get(mtype)
        if not st:
            continue
        params = m.get("params", [])
        if len(params) != 1 or params[0].get("name") != "self":
            continue
        body = _unwrap_plain_block_node(m.get("body"))
        if not isinstance(body, dict) or body.get("kind") != "field":
            continue
        base = body.get("base")
        if not isinstance(base, dict) or base.get("kind") != "local" or base.get("name") != "self":
            continue
        raw_field = str(body.get("field", ""))
        fname = f"f{raw_field}" if raw_field.isdigit() else raw_field
        fobj = next((f for f in st.get("fields", []) if f.get("name") == fname), None)
        if not fobj or fobj.get("public"):
            continue
        if m.get("result") != fobj.get("ty"):
            continue
        getters.setdefault((mtype, fname), m["name"])
    return getters


def _crate_rust_literal(
    value: Any,
    kind: str,
    crate_name: str,
    ir_structs: dict[str, Any],
    ir_enums: dict[str, Any],
    public_ctors: dict[str, str] | None = None,
) -> str:
    if isinstance(value, dict) and "__enum__" in value:
        en = ir_enums.get(value["__enum__"], {})
        epath = en.get("path") or value["__enum__"]
        return f"{crate_name}::{epath}::{value['variant']}"
    if isinstance(value, dict) and "__struct__" in value:
        sname = value["__struct__"]
        st = ir_structs.get(sname, {})
        spath = st.get("path") or sname
        if st.get("is_tuple"):
            ordered = sorted(value["fields"].items(), key=lambda kv: int(kv[0][1:]) if kv[0].startswith("f") and kv[0][1:].isdigit() else 0)
            args = ", ".join(
                _crate_rust_literal(v, t, crate_name, ir_structs, ir_enums, public_ctors)
                for _, (v, t) in ordered
            )
            fields = st.get("fields", [])
            if fields and any(not f.get("public") for f in fields):
                ctor_meth = (public_ctors or {}).get(sname)
                if ctor_meth:
                    return f"{crate_name}::{spath}::{ctor_meth}({args})"
                raise Problem(f"tuple struct {sname} has private constructor and no public pass-through constructor")
            return f"{crate_name}::{spath}({args})"
        fields = ", ".join(
            f"{k}: {_crate_rust_literal(v, t, crate_name, ir_structs, ir_enums, public_ctors)}"
            for k, (v, t) in value["fields"].items()
        )
        return f"{crate_name}::{spath} {{ {fields} }}"
    return _rust_literal(value, kind)


def _find_pkg_dir(crate_copy: Path, crate_name: str) -> Path:
    for toml in sorted(crate_copy.rglob("Cargo.toml")):
        if "target" in toml.parts or "vendor" in toml.parts:
            continue
        txt = toml.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'(?m)^\s*name\s*=\s*"([^"]+)"', txt)
        if m and m.group(1).replace("-", "_") == crate_name:
            return toml.parent
    return crate_copy


def _record_crate_oracle_cases(
    crate_copy: Path,
    manifest_copy: Path,
    vendor_dir: Path,
    crate_name: str,
    fn_path: str,
    param_types: list[str],
    result_type: str,
    inputs: list[list[Any]],
    ir_structs: dict[str, Any],
    ir_enums: dict[str, Any],
    *,
    ir_methods: list[dict[str, Any]] | None = None,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> list[PortCase]:
    """Compile and run a temporary bin oracle inside the disposable crate copy under --network=none."""
    opt_inner = parse_option_type(result_type)
    res_pair = parse_result_type(result_type)
    is_opt_res = opt_inner is not None or res_pair is not None
    ret_struct = ir_structs.get(result_type) if not is_opt_res else None
    ret_is_struct = ret_struct is not None
    ret_fields = ret_struct.get("fields", []) if ret_is_struct else []
    ret_is_tuple = bool(ret_struct.get("is_tuple")) if ret_is_struct else False
    scalar_field_types = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize", "f64", "bool", "str", "String", "std::string::String", "alloc::string::String"}
    def _is_printable_oracle_ty(ty: str) -> bool:
        return ty in scalar_field_types or _is_fixed_array(ty) is not None

    if ret_is_struct and (not ret_fields or any(not _is_printable_oracle_ty(f["ty"]) for f in ret_fields)):
        raise Problem(f"unsupported struct return type for oracle comparison: {result_type}")

    def _emit_print_val(expr: str, ty: str, depth: int = 0) -> list[str]:
        if depth > 2:
            raise Problem(f"unsupported nested return type for oracle comparison: {ty}")
        if ty == "()":
            return ['println!("UNIT");']
        if ty in ("bool", "str", "String", "std::string::String", "alloc::string::String") or _is_fixed_array(ty) is not None:
            return [f'println!("{{:?}}", {expr});']
        if ty in scalar_field_types:
            return [f'println!("{{}}", {expr});']
        if ty in ir_enums:
            en = ir_enums[ty]
            epath = en.get("path") or ty
            arms = []
            for v in en.get("variants", []):
                vk = v.get("kind", "unit")
                vn = v["name"]
                if vk == "unit":
                    arms.append(f'{crate_name}::{epath}::{vn} => {{ println!("{ty}::{vn}"); }}')
                elif vk == "tuple":
                    vfs = v.get("fields", [])
                    binds = [f"_f{depth}_{fi}" for fi in range(len(vfs))]
                    sub: list[str] = [f'println!("{ty}::{vn}");']
                    for bname, vf in zip(binds, vfs):
                        sub.extend(_emit_print_val(bname, vf["ty"], depth + 1))
                    arms.append(f'{crate_name}::{epath}::{vn}({", ".join("ref " + b for b in binds)}) => {{ {" ".join(sub)} }}')
                else:
                    raise Problem(f"unsupported enum variant kind {vk} in oracle output for {ty}")
            return [f"match {expr} {{ " + " ".join(arms) + " }"]
        raise Problem(f"unsupported inner return type for oracle comparison: {ty}")

    def _parse_val_from_lines(raw: list[str], pos: int, ty: str) -> tuple[Any, int]:
        if ty == "()":
            if raw[pos].strip() != "UNIT":
                raise Problem(f"expected UNIT oracle marker, got {raw[pos]!r}")
            return None, pos + 1
        if ty == "bool":
            return raw[pos].strip() == "true", pos + 1
        if ty == "f64":
            return float(raw[pos].strip()), pos + 1
        if ty in ("str", "String", "std::string::String", "alloc::string::String"):
            return json.loads(raw[pos].strip()), pos + 1
        if _is_fixed_array(ty) is not None:
            return json.loads(raw[pos].strip()), pos + 1
        if ty in scalar_field_types:
            return int(raw[pos].strip()), pos + 1
        if ty in ir_enums:
            tag = raw[pos].strip()
            pos += 1
            prefix = f"{ty}::"
            if not tag.startswith(prefix):
                raise Problem(f"expected enum marker {prefix}*, got {tag!r}")
            vn = tag[len(prefix):]
            en = ir_enums[ty]
            variant = next((v for v in en.get("variants", []) if v["name"] == vn), None)
            if variant is None:
                raise Problem(f"unknown enum variant {tag!r}")
            if variant.get("kind", "unit") == "unit":
                return {"__enum__": ty, "variant": vn}, pos
            fields_out = []
            for vf in variant.get("fields", []):
                fv, pos = _parse_val_from_lines(raw, pos, vf["ty"])
                fty = "str" if vf["ty"] in ("String", "std::string::String", "alloc::string::String") else vf["ty"]
                fields_out.append((fv, fty))
            return {"__enum__": ty, "variant": vn, "fields": fields_out}, pos
        raise Problem(f"cannot parse oracle output for type {ty}")

    public_ctors = _find_public_tuple_ctors(ir_structs, ir_methods)
    public_getters = _find_public_field_getters(ir_structs, ir_methods)
    lines = [
        "#![allow(dead_code)]",
        "fn main() {",
    ]
    fmt = "{:?}" if result_type in ("bool", "str", "String", "std::string::String", "alloc::string::String", "()") or _is_fixed_array(result_type) is not None else "{}"
    for row in inputs:
        lits = [_crate_rust_literal(v, t, crate_name, ir_structs, ir_enums, public_ctors) for v, t in zip(row, param_types)]
        if "." in fn_path:
            ty_name, meth = fn_path.split(".", 1)
            if param_types and row and isinstance(row[0], dict):
                call = f"({lits[0]}).{meth}({', '.join(lits[1:])})"
            else:
                ty_info = ir_structs.get(ty_name) or ir_enums.get(ty_name) or {}
                ty_path = ty_info.get("path") or ty_name
                call = f"{crate_name}::{ty_path}::{meth}({', '.join(lits)})"
        else:
            call = f"{crate_name}::{fn_path}({', '.join(lits)})"
        if opt_inner is not None:
            lines.append(f"    let _r = {call};")
            some_stmts = 'println!("SOME"); ' + " ".join(_emit_print_val("_v", opt_inner))
            lines.append(f'    match _r {{ Some(ref _v) => {{ {some_stmts} }} None => {{ println!("NONE"); }} }}')
        elif res_pair is not None:
            ok_ty, err_ty = res_pair
            lines.append(f"    let _r = {call};")
            ok_stmts = 'println!("OK"); ' + " ".join(_emit_print_val("_v", ok_ty))
            err_stmts = 'println!("ERR"); ' + " ".join(_emit_print_val("_e", err_ty))
            lines.append(f"    match _r {{ Ok(ref _v) => {{ {ok_stmts} }} Err(ref _e) => {{ {err_stmts} }} }}")
        elif ret_is_struct:
            lines.append(f"    let _r = {call};")
            for fi, f in enumerate(ret_fields):
                if f.get("public"):
                    acc = f"_r.{fi}" if ret_is_tuple else f"_r.{f['name']}"
                else:
                    gmeth = public_getters.get((result_type, f["name"]))
                    if not gmeth:
                        raise Problem(f"struct return type {result_type} has private field {f['name']} and no public getter")
                    acc = f"_r.{gmeth}()"
                ffmt = "{:?}" if f["ty"] in ("bool", "str", "String", "std::string::String", "alloc::string::String") or _is_fixed_array(f["ty"]) is not None else "{}"
                lines.append(f'    println!("{ffmt}", {acc});')
        else:
            lines.append(f'    println!("{fmt}", {call});')
    lines.append("}")

    pkg_dir = _find_pkg_dir(manifest_copy, crate_name)
    bin_dir = pkg_dir / "src" / "bin"
    mkdir(bin_dir)
    oracle_rs = bin_dir / "_tf_oracle.rs"
    oracle_rs.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rel_manifest_dir = manifest_copy.relative_to(crate_copy).as_posix()
    work_dir = "/crate" if rel_manifest_dir == "." else f"/crate/{rel_manifest_dir}"
    rel_manifest = (pkg_dir / "Cargo.toml").relative_to(crate_copy).as_posix()
    try:
        cmd = f"cargo run --offline --quiet --manifest-path /crate/{rel_manifest} --bin _tf_oracle"
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                "-v", f"{crate_copy.resolve()}:/crate",
                "-v", f"{vendor_dir.resolve()}:/vendor:ro",
                "-w", work_dir,
                image, "sh", "-c", cmd,
            ],
            capture_output=True, text=True, timeout=120,
        )
    finally:
        if oracle_rs.exists():
            oracle_rs.unlink()
    if proc.returncode != 0:
        raise Problem(f"crate oracle failed: {_first_error_line(proc.stderr + proc.stdout)}")
    def _parse_scalar(out: str, ty: str) -> Any:
        s = out.strip()
        if ty == "bool":
            return s == "true"
        if ty == "f64":
            return float(s)
        if ty in ("str", "String", "std::string::String", "alloc::string::String") or _is_fixed_array(ty) is not None:
            return json.loads(s)
        if ty == "()":
            return None
        return int(s)

    raw_lines = [ln.rstrip("\r\n") for ln in proc.stdout.splitlines() if ln.strip() != ""]
    recorded: list[PortCase] = []
    if opt_inner is not None:
        pos = 0
        for row in inputs:
            if pos >= len(raw_lines):
                raise Problem(f"truncated Option oracle output at row {len(recorded)}")
            tag = raw_lines[pos].strip()
            pos += 1
            if tag == "NONE":
                recorded.append(PortCase(args=list(row), expected={"__option__": "None"}))
            elif tag == "SOME":
                val, pos = _parse_val_from_lines(raw_lines, pos, opt_inner)
                recorded.append(PortCase(args=list(row), expected={"__option__": "Some", "value": val, "ty": opt_inner}))
            else:
                raise Problem(f"unexpected Option oracle marker: {tag!r}")
    elif res_pair is not None:
        ok_ty, err_ty = res_pair
        pos = 0
        for row in inputs:
            if pos >= len(raw_lines):
                raise Problem(f"truncated Result oracle output at row {len(recorded)}")
            tag = raw_lines[pos].strip()
            pos += 1
            if tag == "OK":
                val, pos = _parse_val_from_lines(raw_lines, pos, ok_ty)
                recorded.append(PortCase(args=list(row), expected={"__result__": "Ok", "value": val, "ty": ok_ty}))
            elif tag == "ERR":
                val, pos = _parse_val_from_lines(raw_lines, pos, err_ty)
                recorded.append(PortCase(args=list(row), expected={"__result__": "Err", "value": val, "ty": err_ty}))
            else:
                raise Problem(f"unexpected Result oracle marker: {tag!r}")
    elif ret_is_struct:
        expected_lines = len(inputs) * len(ret_fields)
        if len(raw_lines) != expected_lines:
            raise Problem(f"expected {expected_lines} oracle lines, got {len(raw_lines)}")
        pos = 0
        for row in inputs:
            fmap = {}
            for f in ret_fields:
                fty = "str" if f["ty"] in ("String", "std::string::String", "alloc::string::String") else f["ty"]
                fmap[f["name"]] = (_parse_scalar(raw_lines[pos], f["ty"]), fty)
                pos += 1
            recorded.append(PortCase(args=list(row), expected={"__struct__": result_type, "fields": fmap}))
    else:
        if len(raw_lines) != len(inputs):
            raise Problem(f"expected {len(inputs)} oracle lines, got {len(raw_lines)}")
        for row, out in zip(inputs, raw_lines):
            recorded.append(PortCase(args=list(row), expected=_parse_scalar(out, result_type)))
    return recorded


def _slice_ir_for_target(
    ir: dict[str, Any],
    target_key: str,
    is_method: bool,
) -> dict[str, Any]:
    """Extract only the structs, enums, functions, and methods reachable from target_key."""
    by_fn: dict[str, dict[str, Any]] = {}
    for fn in ir.get("functions", []):
        fpath = fn.get("path") or fn["name"]
        by_fn[fpath] = fn
        by_fn.setdefault(fn["name"], fn)
    by_m: dict[str, dict[str, Any]] = {f"{m['type']}.{m['name']}": m for m in ir.get("methods", [])}
    by_s: dict[str, dict[str, Any]] = {s["name"]: s for s in ir.get("structs", [])}
    by_e: dict[str, dict[str, Any]] = {e["name"]: e for e in ir.get("enums", [])}

    used_fns: set[str] = set()
    used_ms: set[str] = set()
    used_ss: set[str] = set()
    used_es: set[str] = set()
    queue: list[tuple[str, str]] = [("m" if is_method else "f", target_key)]

    def _note_ty(ty: str) -> None:
        if not ty:
            return
        opt_inner = parse_option_type(ty)
        if opt_inner is not None:
            _note_ty(opt_inner)
            return
        res_pair = parse_result_type(ty)
        if res_pair is not None:
            _note_ty(res_pair[0])
            _note_ty(res_pair[1])
            return
        if ty in by_s and ty not in used_ss:
            used_ss.add(ty)
            queue.append(("s", ty))
        if ty in by_e and ty not in used_es:
            used_es.add(ty)
            queue.append(("e", ty))

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
            return
        if not isinstance(node, dict):
            return
        if "ty" in node and isinstance(node["ty"], str):
            _note_ty(node["ty"])
        k = node.get("kind")
        if k in ("path", "ctor"):
            raw = node.get("path", "")
            parts = raw.split("::")
            if raw in by_fn and raw not in used_fns:
                used_fns.add(raw)
                queue.append(("f", raw))
            elif len(parts) >= 2:
                mk = f"{parts[-2]}.{parts[-1]}"
                if mk in by_m and mk not in used_ms:
                    used_ms.add(mk)
                    queue.append(("m", mk))
                if parts[-2] in by_e and parts[-2] not in used_es:
                    used_es.add(parts[-2])
                    queue.append(("e", parts[-2]))
                if parts[-1] in by_s and parts[-1] not in used_ss:
                    used_ss.add(parts[-1])
                    queue.append(("s", parts[-1]))
        if k == "struct_lit":
            sn = node.get("path", "").split("::")[-1]
            _note_ty(sn)
        if k == "method_call" and isinstance(node.get("recv"), dict):
            rty = node["recv"].get("ty", "")
            mk = f"{rty}.{node.get('method', '')}"
            if mk in by_m and mk not in used_ms:
                used_ms.add(mk)
                queue.append(("m", mk))
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v)

    while queue:
        kind, key = queue.pop()
        if kind == "f":
            fn = by_fn.get(key)
            if not fn:
                continue
            used_fns.add(fn.get("path") or fn["name"])
            for p in fn.get("params", []):
                _note_ty(p.get("ty", ""))
            _note_ty(fn.get("result", ""))
            _walk(fn.get("body"))
        elif kind == "m":
            m = by_m.get(key)
            if not m:
                continue
            used_ms.add(key)
            _note_ty(m.get("type", ""))
            for p in m.get("params", []):
                _note_ty(p.get("ty", ""))
            _note_ty(m.get("result", ""))
            _walk(m.get("body"))
        elif kind == "s":
            s = by_s.get(key)
            if not s:
                continue
            for f in s.get("fields", []):
                _note_ty(f.get("ty", ""))
        elif kind == "e":
            e = by_e.get(key)
            if not e:
                continue
            for v in e.get("variants", []):
                for f in v.get("fields", []):
                    _note_ty(f.get("ty", ""))

    return {
        "crate": ir.get("crate", ""),
        "crate_type": ir.get("crate_type", "lib"),
        "structs": [s for s in ir.get("structs", []) if s["name"] in used_ss],
        "enums": [e for e in ir.get("enums", []) if e["name"] in used_es],
        "functions": [fn for fn in ir.get("functions", []) if (fn.get("path") or fn["name"]) in used_fns],
        "methods": [m for m in ir.get("methods", []) if f"{m['type']}.{m['name']}" in used_ms],
    }


def evaluate_cargo_root(
    crate_label: str,
    manifest_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Vendor, analyze with RUSTC_WRAPPER, build lib, and port+verify functions on a disposable copy."""
    manifest_dir = manifest_dir.resolve()
    toolchain_note = _detect_toolchain_note(manifest_dir)
    counts = count_crate_functions(manifest_dir, image=image)
    prod_fns = [fn for fn in counts["functions"] if not fn["is_test"]]
    total = counts["prod_fns"]

    def _fail_all(reason: str) -> dict[str, Any]:
        err = _normalize_error(reason)
        items = [
            {
                "crate": crate_label,
                "file": fn["file"],
                "name": f"{fn['impl_type']}.{fn['name']}" if fn["impl_type"] else fn["name"],
                "status": "blocked",
                "category": "project_loading",
                "reason": err,
            }
            for fn in prod_fns
        ]
        out: dict[str, Any] = {
            "crate": crate_label,
            "verified": 0,
            "total": total,
            "test_fns": counts["test_fns"],
            "items": items,
        }
        if toolchain_note:
            out["toolchain_note"] = toolchain_note
        return out

    with TemporaryDirectory(prefix="tf-cargo-work-") as tmp:
        work = Path(tmp)
        vendor_dir = work / "vendor"
        ok, vendor_out = vendor_cargo_deps(
            manifest_dir, vendor_dir, image=image, vendor_cache_dir=vendor_cache_dir,
        )
        if not ok:
            return _fail_all(f"cargo vendor failed: {vendor_out}")
        if vendor_cache_dir is not None:
            vendor_dir = vendor_cache_dir.resolve() / _vendor_cache_key(manifest_dir) / "vendor"

        stage_root = _find_stage_root(manifest_dir)
        rel_manifest_dir = manifest_dir.relative_to(stage_root).as_posix()
        crate_copy = work / "crate"
        _copy_crate_disposable(stage_root, crate_copy)
        manifest_copy = crate_copy if rel_manifest_dir == "." else crate_copy / rel_manifest_dir
        updated_lock = vendor_dir.parent / "Cargo.lock.updated"
        if updated_lock.is_file():
            atomic(manifest_copy / "Cargo.lock", updated_lock.read_bytes())
        work_dir = "/crate" if rel_manifest_dir == "." else f"/crate/{rel_manifest_dir}"
        cargo_cfg_dir = manifest_copy / ".cargo"
        mkdir(cargo_cfg_dir)
        cargo_cfg = (
            vendor_out.replace("/out/vendor", "/vendor")
            if "[source." in vendor_out
            else ""
        )
        if cargo_cfg:
            atomic(cargo_cfg_dir / "config.toml", cargo_cfg.encode("utf-8"))

        ir_out_dir = work / "ir_out"
        mkdir(ir_out_dir)
        tools_dir = work / "tools"
        mkdir(tools_dir)
        shutil.copyfile(RUSTC_IR_RS, tools_dir / "rustc_ir.rs")
        atomic(
            tools_dir / "rustc_wrapper.sh",
            (
                "#!/bin/sh\n"
                "RUSTC_BIN=\"$1\"\n"
                "shift\n"
                "if [ \"${CARGO_PRIMARY_PACKAGE:-0}\" = \"1\" ]; then\n"
                "  case \" $* \" in\n"
                "    *\" --crate-type proc-macro \"*|*\" build_script_build \"*|*\" --print \"*) ;;\n"
                "    *)\n"
                "      SYSROOT=$(rustc --print sysroot)\n"
                "      LD_LIBRARY_PATH=\"$SYSROOT/lib\" TRANSFUSION_IR_OUT_DIR=/ir_out /tmp/rustc_ir \"$@\" >/dev/null 2>/ir_out/err_$$.log || true\n"
                "      ;;\n"
                "  esac\n"
                "fi\n"
                "exec \"$RUSTC_BIN\" \"$@\"\n"
            ).encode("utf-8"),
        )

        # Build rustc_ir and run cargo check + cargo build --lib in --network=none
        cmd = (
            "cp /tools/rustc_wrapper.sh /tmp/rustc_wrapper.sh && "
            "chmod +x /tmp/rustc_wrapper.sh && "
            "rustc /tools/rustc_ir.rs -o /tmp/rustc_ir && "
            "CARGO_TARGET_DIR=/tmp/ir_target RUSTC_WRAPPER=/tmp/rustc_wrapper.sh cargo check --offline --workspace --lib --bins && "
            "if cargo build --offline --workspace --lib; then true; else echo 'NO_LIB_OR_BUILD_FAIL' >&2; fi"
        )
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                "-v", f"{crate_copy.resolve()}:/crate",
                "-v", f"{vendor_dir.resolve()}:/vendor:ro",
                "-v", f"{ir_out_dir.resolve()}:/ir_out",
                "-v", f"{tools_dir.resolve()}:/tools",
                "-w", work_dir,
                image, "sh", "-c", cmd,
            ],
            capture_output=True, text=True, timeout=900,
        )
        if proc.returncode != 0:
            return _fail_all(proc.stderr + "\n" + proc.stdout)

        ir_errors: list[str] = []
        for ef in sorted(ir_out_dir.glob("err_*.log")):
            txt = ef.read_text(encoding="utf-8", errors="replace")
            if "unexpected sort of node" in txt or "panicked" in txt or "error[E" in txt:
                ir_errors.append(_normalize_error(txt))

        ir_files = sorted(ir_out_dir.glob("*.json"))
        if not ir_files:
            extra = f" ({ir_errors[0]})" if ir_errors else ""
            return _fail_all(f"RUSTC_WRAPPER produced no IR JSON files{extra}")

        # Process lib targets before bin targets so lib takes priority on duplicate crate names.
        loaded_irs = [json.loads(f.read_text(encoding="utf-8")) for f in ir_files]
        loaded_irs.sort(key=lambda d: (0 if d.get("crate_type") == "lib" else 1, d.get("crate", "")))

        items: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        seen_keys: set[tuple[str, str]] = set()
        rlib_crates: set[str] = set()
        for rlib in (crate_copy / "target").rglob("lib*.rlib"):
            m = re.match(r"^lib([a-zA-Z0-9_]+)(?:-[0-9a-f]+)?\.rlib$", rlib.name)
            if m:
                rlib_crates.add(m.group(1))

        for ir in loaded_irs:
            cname = ir.get("crate", "")
            ctype = ir.get("crate_type", "lib")
            has_lib = ctype == "lib" and cname in rlib_crates
            lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
            ir_structs = {s["name"]: s for s in ir.get("structs", [])}
            ir_enums = {e["name"]: e for e in ir.get("enums", [])}
            blocked_map = {b["name"]: b["reason"] for b in lowered.get("blocked", [])}

            all_targets: list[tuple[str, bool, dict[str, Any] | None, str]] = []
            for fn in ir.get("functions", []):
                fpath = fn.get("path") or fn["name"]
                seen_names.add(fn["name"])
                if (cname, fpath) in seen_keys:
                    continue
                seen_keys.add((cname, fpath))
                entry = lowered["functions"].get(fpath) or lowered["functions"].get(fn["name"])
                all_targets.append((fpath, False, entry, blocked_map.get(fpath, blocked_map.get(fn["name"], ""))))
            for m in ir.get("methods", []):
                full = f"{m['type']}.{m['name']}"
                seen_names.add(m["name"])
                if (cname, full) in seen_keys:
                    continue
                seen_keys.add((cname, full))
                entry = lowered["methods"].get(full)
                all_targets.append((full, True, entry, blocked_map.get(full, "")))

            for idx, (tkey, is_method, entry, breason) in enumerate(all_targets):
                if entry is None:
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": _normalize_error(breason or "unsupported by deterministic lowering"),
                    })
                    continue
                if ctype != "lib" or not has_lib:
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": f"binary-only target (no lib{cname}.rlib)",
                    })
                    continue
                if not entry.get("public"):
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": "private function (not pub)",
                    })
                    continue

                # Extract minimal reachable slice for this function (no unrelated broken helpers).
                sub_ir = _slice_ir_for_target(ir, tkey, is_method)
                sub_low = lower_rust_ir_to_blood(sub_ir, allow_enums=True)
                sub_entry = (
                    sub_low["methods"].get(tkey) if is_method
                    else (sub_low["functions"].get(tkey) or sub_low["functions"].get(entry["name"]))
                )
                if sub_entry is None:
                    sub_reason = next(
                        (b["reason"] for b in sub_low.get("blocked", []) if b["name"] == tkey),
                        "dependency in reachable slice blocked",
                    )
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": _normalize_error(sub_reason),
                    })
                    continue

                pkg_dir = work / "blood_pkgs" / f"{cname}_{ctype}_{idx}"
                mkdir(pkg_dir)
                atomic(pkg_dir / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
                atomic(pkg_dir / "port.blood", sub_low["blood_code"].encode("utf-8"))
                try:
                    inputs = _generate_inputs_for_ir(
                        sub_entry["params"], ir_structs, ir_enums, 16, 42, -100, 100,
                    )
                    fn_oracle_path = tkey if is_method else sub_entry.get("path", tkey)
                    oracle_params = sub_entry.get("orig_params") or sub_entry["params"]
                    recorded = _record_crate_oracle_cases(
                        crate_copy, manifest_copy, vendor_dir, cname, fn_oracle_path,
                        oracle_params, sub_entry["result"], inputs, ir_structs, ir_enums,
                        ir_methods=ir.get("methods", []), image=image,
                    )
                    ok_blood, diag = _verify_blood_package(
                        pkg_dir, sub_entry["symbol"], sub_entry["params"], sub_entry["result"], recorded, image=image,
                    )
                    if ok_blood:
                        items.append({
                            "crate": crate_label,
                            "file": cname,
                            "name": tkey,
                            "status": "verified",
                            "cases_passed": len(recorded),
                        })
                    else:
                        items.append({
                            "crate": crate_label,
                            "file": cname,
                            "name": tkey,
                            "status": "blocked",
                            "category": "unsupported_feature",
                            "reason": _normalize_error(f"blood verification failed: {diag}"),
                        })
                except Problem as exc:
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": _normalize_error(str(exc)),
                    })

        # Account for AST-discovered functions not compiled in Linux --lib/--bins (e.g. #[cfg(windows)], benches)
        if len(items) < total:
            for fn in prod_fns:
                if fn["name"] not in seen_names and len(items) < total:
                    items.append({
                        "crate": crate_label,
                        "file": fn["file"],
                        "name": f"{fn['impl_type']}.{fn['name']}" if fn["impl_type"] else fn["name"],
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": "not compiled in Linux --lib/--bins target (cfg/bench/example)",
                    })

        verified = sum(1 for it in items if it["status"] == "verified")
        out = {
            "crate": crate_label,
            "verified": verified,
            "total": total,
            "test_fns": counts["test_fns"],
            "items": items,
        }
        if toolchain_note:
            out["toolchain_note"] = toolchain_note
        if ir_errors:
            out["ir_errors"] = ir_errors[:10]
        return out


def group_blocked_errors(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group blocked items by category (project_loading vs unsupported_feature) and first real error."""
    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for it in items:
        if it["status"] == "verified":
            continue
        cat = it.get("category", "unsupported_feature")
        reason = it.get("reason") or "unknown error"
        buckets[(cat, reason)].append(f"{it['crate']}::{it['file']}::{it['name']}")

    out: dict[str, list[dict[str, Any]]] = {"project_loading": [], "unsupported_feature": []}
    for (cat, reason), examples in sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0][1])):
        out.setdefault(cat, []).append({
            "error": reason,
            "count": len(examples),
            "examples": examples[:3],
        })
    return out
