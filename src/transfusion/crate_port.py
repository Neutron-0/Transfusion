"""Whole-Cargo-crate vendoring, compiler analysis (RUSTC_WRAPPER), and sandboxed oracle verification."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
from typing import Any

from .core import Problem, atomic, mkdir
from .port import (
    DEFAULT_SANDBOX_IMAGE,
    MIN_NONFINITE_CASES,
    PortCase,
    _blood_literal,
    _escape_rust_str,
    _format_blood_call,
    _parse_rust_debug_str,
    _rust_literal,
    _verify_blood_package,
    extract_ir_bytes_constants,
    extract_ir_constants,
    extract_ir_shift_widths,
    extract_ir_str_constants,
    generate_inputs_with_meta,
)
from .rust_ir import (
    RUSTC_IR_RS,
    _is_fixed_array,
    count_crate_functions,
    detect_rust_edition,
    lower_rust_ir_to_blood,
    parse_map_type,
    parse_option_type,
    parse_result_type,
    parse_set_type,
    parse_slice_type,
    parse_tuple_type,
    parse_vec_type,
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
        if "[check] rejected" in ln:
            return ln[:220]
    for ln in lines:
        if ln.startswith("error[") or (ln.startswith("error:") and "definition(s) refused" not in ln):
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


def default_eval_cache_dir() -> Path:
    """Return a persistent evaluation cache path outside OS temp directories."""
    return Path.home() / ".cache" / "transfusion" / "eval-cache"


_IMAGE_ID_LOCK = threading.Lock()
_IMAGE_ID_CACHE: dict[str, str] = {}


def _docker_image_id(image: str) -> str:
    """Return the immutable Docker image ID (or 'unknown' if unavailable), cached per process."""
    with _IMAGE_ID_LOCK:
        if image in _IMAGE_ID_CACHE:
            return _IMAGE_ID_CACHE[image]
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True, text=True, timeout=15,
        )
        val = proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else f"name:{image}"
    except (OSError, subprocess.SubprocessError):
        val = f"name:{image}"
    with _IMAGE_ID_LOCK:
        _IMAGE_ID_CACHE[image] = val
    return val


def converter_version_key() -> str:
    """Return a deterministic SHA-256 prefix covering all converter Python and Rust sources."""
    pkg_dir = Path(__file__).resolve().parent
    h = hashlib.sha256()
    files = sorted(
        p for p in pkg_dir.rglob("*")
        if p.is_file() and p.suffix in (".py", ".rs") and "__pycache__" not in p.parts
    )
    for p in files:
        rel = p.relative_to(pkg_dir).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:24]


def crate_source_key(manifest_dir: Path) -> str:
    """Return a deterministic SHA-256 prefix of all source and manifest files in stage_root."""
    manifest_dir = manifest_dir.resolve()
    stage_root = _find_stage_root(manifest_dir)
    rel_manifest = manifest_dir.relative_to(stage_root).as_posix()
    h = hashlib.sha256()
    h.update(rel_manifest.encode("utf-8"))
    h.update(b"\0")
    tracked_names = {"Cargo.toml", "Cargo.lock", "rust-toolchain", "rust-toolchain.toml", "config.toml"}
    candidates: list[Path] = []
    for root, dirs, files in os.walk(stage_root):
        dirs[:] = sorted(d for d in dirs if d not in ("target", ".git", "node_modules", "vendor"))
        rpath = Path(root)
        for fname in sorted(files):
            if fname.endswith(".rs") or fname in tracked_names:
                candidates.append(rpath / fname)
    for p in candidates:
        rel = p.relative_to(stage_root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:24]


def eval_cache_key(crate_label: str, manifest_dir: Path, image: str = DEFAULT_SANDBOX_IMAGE) -> str:
    """Combine crate label, source hash, pinned toolchain, image ID, and converter version."""
    h = hashlib.sha256()
    for part in (crate_label, crate_source_key(manifest_dir), PINNED_TOOLCHAIN, _docker_image_id(image), converter_version_key()):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:24]


def _read_json_cache(path: Path, expected_key: str) -> Any | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and data.get("cache_key") == expected_key and "value" in data:
        return data["value"]
    return None


def _write_json_cache(path: Path, key: str, value: Any) -> None:
    mkdir(path.parent)
    payload = json.dumps({"cache_key": key, "value": value}, sort_keys=True)
    atomic(path, payload.encode("utf-8"))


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
        if not m.get("public") or m.get("blocked_reason") or m.get("trait"):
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
        if not m.get("public") or m.get("blocked_reason") or m.get("trait"):
            continue
        mtype = m.get("type", "")
        st = ir_structs.get(mtype)
        if not st:
            continue
        params = m.get("params", [])
        if len(params) != 1 or params[0].get("name") != "self":
            continue
        body = _unwrap_plain_block_node(m.get("body"))
        is_ref_getter = False
        if isinstance(body, dict) and body.get("kind") in ("ref", "addr_of"):
            body = _unwrap_plain_block_node(body.get("expr"))
            is_ref_getter = True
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
        res_ty = m.get("result", "")
        if res_ty != fobj.get("ty") and not (is_ref_getter and res_ty == f"&{fobj.get('ty')}"):
            continue
        getters.setdefault((mtype, fname), m["name"])
    return getters


def _find_public_value_ctors(
    ir_structs: dict[str, Any],
    ir_methods: list[dict[str, Any]] | None,
    lowered_methods: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Find public unblocked constructors (`pub fn m(...) -> Self`) for private-field structs.

    Values for private-field types are built ONLY through these constructors so type
    invariants are preserved — never from arbitrary raw field values.
    """
    if not ir_methods:
        return {}
    private_structs = {
        sn for sn, st in ir_structs.items()
        if st.get("fields") and any(not f.get("public") for f in st.get("fields", []))
    }
    if not private_structs:
        return {}
    buildable_scalars = {
        "i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize",
        "f64", "bool", "str", "String", "&str", "&[u8]",
        "std::string::String", "alloc::string::String",
    }

    def _param_buildable(ty: str) -> bool:
        t = ty.strip()
        if t.startswith("&") and not t.startswith("&mut ") and not t.startswith("&[") and t != "&str":
            t = t[1:].strip()
        if t in buildable_scalars:
            return True
        if _is_fixed_array(t) is not None:
            return True
        vi = parse_vec_type(t) or parse_slice_type(t)
        if vi is not None:
            return _param_buildable(vi)
        tup = parse_tuple_type(t)
        if tup is not None:
            return all(_param_buildable(et) for et in tup)
        return False

    ctors: dict[str, list[dict[str, Any]]] = {}
    for m in ir_methods:
        if not m.get("public") or m.get("blocked_reason") or m.get("type_params"):
            continue
        mtype = m.get("type", "")
        if mtype not in private_structs:
            continue
        full = f"{mtype}.{m['name']}"
        if lowered_methods is not None and full not in lowered_methods:
            continue
        res = m.get("result", "")
        if res != mtype and res.split("::")[-1] != mtype:
            continue
        params = m.get("params", [])
        if any(p.get("name") == "self" for p in params):
            continue
        if not all(_param_buildable(p.get("ty", "")) for p in params):
            continue
        ctors.setdefault(mtype, []).append({
            "name": m["name"],
            "params": [p.get("ty", "") for p in params],
            "orig_params": [p.get("orig_ty") or p.get("ty", "") for p in params],
        })
    return ctors


def _find_lib_rs_path(pkg_dir: Path) -> Path | None:
    toml = pkg_dir / "Cargo.toml"
    if toml.is_file():
        txt = toml.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'(?ms)^\[lib\].*?^\s*path\s*=\s*"([^"]+)"', txt)
        if m:
            cand = pkg_dir / m.group(1)
            if cand.is_file():
                return cand
    for rel in ("src/lib.rs", "lib.rs"):
        cand = pkg_dir / rel
        if cand.is_file():
            return cand
    return None


def _find_mod_rs_path(pkg_dir: Path, lib_rs: Path, st_path: str) -> Path | None:
    parts = [p for p in st_path.split("::") if p]
    if len(parts) <= 1:
        return lib_rs
    mod_parts = parts[:-1]
    base_dir = lib_rs.parent
    cand1 = base_dir.joinpath(*mod_parts).with_suffix(".rs")
    if cand1.is_file():
        return cand1
    cand2 = base_dir.joinpath(*mod_parts, "mod.rs")
    if cand2.is_file():
        return cand2
    return None


def _crate_rust_literal(
    value: Any,
    kind: str,
    crate_name: str,
    ir_structs: dict[str, Any],
    ir_enums: dict[str, Any],
    public_ctors: dict[str, str] | None = None,
    root_prefix: str | None = None,
) -> str:
    prefix = root_prefix or crate_name
    if isinstance(value, dict) and "__ctor__" in value:
        sname = value["struct"]
        st = ir_structs.get(sname, {})
        spath = st.get("path") or sname
        arg_types = value.get("orig_arg_types") or value.get("arg_types", [])
        args = ", ".join(
            _crate_rust_literal(a, t, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)
            for a, t in zip(value.get("args", []), arg_types)
        )
        return f"{prefix}::{spath}::{value['__ctor__']}({args})"
    if isinstance(value, dict) and "__option__" in value:
        if value["__option__"] == "None":
            return "None"
        inner_ty = parse_option_type(kind) or value["ty"]
        return f"Some({_crate_rust_literal(value['value'], inner_ty, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)})"
    if isinstance(value, dict) and "__result__" in value:
        res_pair = parse_result_type(kind)
        if value["__result__"] == "Ok":
            ok_ty = res_pair[0] if res_pair is not None else value["ty"]
            return f"Ok({_crate_rust_literal(value['value'], ok_ty, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)})"
        err_ty = res_pair[1] if res_pair is not None else value["ty"]
        return f"Err({_crate_rust_literal(value['value'], err_ty, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)})"
    if isinstance(value, dict) and "__map__" in value:
        entries = value["__map__"]
        if not entries:
            return "std::collections::HashMap::new()"
        inserts = " ".join(
            f"__m.insert("
            f"{_crate_rust_literal(k, value['kty'], crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)}, "
            f"{_crate_rust_literal(v, value['vty'], crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)});"
            for k, v in entries
        )
        return f"{{ let mut __m = std::collections::HashMap::new(); {inserts} __m }}"
    if isinstance(value, dict) and "__set__" in value:
        entries = value["__set__"]
        if not entries:
            return "std::collections::HashSet::new()"
        inserts = " ".join(
            f"__s.insert({_crate_rust_literal(x, value['ty'], crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)});"
            for x in entries
        )
        return f"{{ let mut __s = std::collections::HashSet::new(); {inserts} __s }}"
    if isinstance(value, dict) and "__enum__" in value:
        en = ir_enums.get(value["__enum__"], {})
        epath = en.get("path") or value["__enum__"]
        variant_obj = next((v for v in en.get("variants", []) if v.get("name") == value["variant"]), {})
        orig_vfields = variant_obj.get("fields", [])
        named = value.get("named_fields")
        fields = value.get("fields")
        if named is not None:
            orig_map = {vf["name"]: (vf.get("orig_ty") or vf["ty"]) for vf in orig_vfields if "name" in vf and ("orig_ty" in vf or "ty" in vf)}
            args = ", ".join(
                f"{k}: {_crate_rust_literal(v, orig_map.get(k, t), crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)}"
                for k, (v, t) in named.items()
            )
            return f"{prefix}::{epath}::{value['variant']} {{ {args} }}"
        if fields:
            args = ", ".join(
                _crate_rust_literal(
                    v,
                    (orig_vfields[i].get("orig_ty") or orig_vfields[i]["ty"]) if i < len(orig_vfields) and ("orig_ty" in orig_vfields[i] or "ty" in orig_vfields[i]) else t,
                    crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix,
                )
                for i, (v, t) in enumerate(fields)
            )
            return f"{prefix}::{epath}::{value['variant']}({args})"
        return f"{prefix}::{epath}::{value['variant']}"
    if isinstance(value, dict) and "__struct__" in value:
        sname = value["__struct__"]
        st = ir_structs.get(sname, {})
        spath = st.get("path") or sname
        sfields = st.get("fields", [])
        orig_fmap = {f["name"]: (f.get("orig_ty") or f["ty"]) for f in sfields if "name" in f and ("orig_ty" in f or "ty" in f)}
        if st.get("is_tuple"):
            ordered = sorted(value["fields"].items(), key=lambda kv: int(kv[0][1:]) if kv[0].startswith("f") and kv[0][1:].isdigit() else 0)
            args = ", ".join(
                _crate_rust_literal(v, orig_fmap.get(fname, t), crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)
                for fname, (v, t) in ordered
            )
            if sfields and any(not f.get("public") for f in sfields):
                ctor_meth = (public_ctors or {}).get(sname)
                if ctor_meth:
                    return f"{prefix}::{spath}::{ctor_meth}({args})"
                raise Problem(f"tuple struct {sname} has private constructor and no public pass-through constructor")
            return f"{prefix}::{spath}({args})"
        priv = next((f["name"] for f in sfields if not f.get("public")), None)
        if priv is not None:
            raise Problem(f"struct {sname} has private field {priv} and no public constructor")
        fields = ", ".join(
            f"{k}: {_crate_rust_literal(v, orig_fmap.get(k, t), crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)}"
            for k, (v, t) in value["fields"].items()
        )
        return f"{prefix}::{spath} {{ {fields} }}"
    if isinstance(value, dict) and "__tuple__" in value:
        elems = ", ".join(
            _crate_rust_literal(v, t, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)
            for v, t in value["__tuple__"]
        )
        if len(value["__tuple__"]) == 1:
            return f"({elems},)"
        return f"({elems})"
    vec_inner = parse_vec_type(kind)
    if vec_inner is not None:
        items = ", ".join(
            _crate_rust_literal(x, vec_inner, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)
            for x in value
        )
        return f"vec![{items}]"
    slice_inner = parse_slice_type(kind)
    if slice_inner is not None:
        items = ", ".join(
            _crate_rust_literal(x, slice_inner, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)
            for x in value
        )
        return f"&[{items}]"
    map_pair = parse_map_type(kind)
    if map_pair is not None:
        k_ty, v_ty = map_pair
        entries = value["__map__"] if isinstance(value, dict) and "__map__" in value else value
        if not entries:
            return "std::collections::HashMap::new()"
        inserts = " ".join(
            f"__m.insert("
            f"{_crate_rust_literal(k, k_ty, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)}, "
            f"{_crate_rust_literal(v, v_ty, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)});"
            for k, v in entries
        )
        return f"{{ let mut __m = std::collections::HashMap::new(); {inserts} __m }}"
    set_inner = parse_set_type(kind)
    if set_inner is not None:
        entries = value["__set__"] if isinstance(value, dict) and "__set__" in value else value
        if not entries:
            return "std::collections::HashSet::new()"
        inserts = " ".join(
            f"__s.insert({_crate_rust_literal(x, set_inner, crate_name, ir_structs, ir_enums, public_ctors, root_prefix=prefix)});"
            for x in entries
        )
        return f"{{ let mut __s = std::collections::HashSet::new(); {inserts} __s }}"
    if kind in ("std::string::String", "alloc::string::String"):
        return f"String::from({_escape_rust_str(str(value))})"
    if kind == "&str":
        return _escape_rust_str(str(value))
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


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in text:
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            item = "".join(cur).strip()
            if item:
                parts.append(item)
            cur = []
            continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _extract_rust_fn_sig_hints(
    mod_src: str,
    fn_name: str,
    ty_name: str | None = None,
) -> tuple[list[str], str] | None:
    """Best-effort extraction of (param_types, ret_type) from a Rust module source file.

    Used only when emitting temporary #[cfg(test)] oracle wrappers so normalized IR
    types (e.g. u64 vs usize, missing &, or Option<str> vs Option<&'static str>)
    match the real Rust function signature.
    """
    src = re.sub(r"//[^\n]*", "", mod_src)
    search_text = src
    if ty_name:
        impl_pat = re.compile(rf"\bimpl\s+(?:<[^>]*>\s+)?{re.escape(ty_name)}\b[^{{]*\{{")
        blocks: list[str] = []
        for m in impl_pat.finditer(src):
            start = m.end()
            depth = 1
            i = start
            while i < len(src) and depth > 0:
                if src[i] == "{":
                    depth += 1
                elif src[i] == "}":
                    depth -= 1
                i += 1
            blocks.append(src[start:max(start, i - 1)])
        if not blocks:
            return None
        search_text = "\n".join(blocks)
    fn_pat = re.compile(rf"\bfn\s+{re.escape(fn_name)}\s*(?:<[^>]*>\s*)?\(")
    m = fn_pat.search(search_text)
    if not m:
        return None
    i = m.end()
    depth = 1
    while i < len(search_text) and depth > 0:
        ch = search_text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    if depth != 0:
        return None
    params_raw = search_text[m.end():i - 1]
    rest = search_text[i:]
    ret_ty = "()"
    rm = re.match(r"\s*->\s*([^{;]+?)(?=\s*(?:\bwhere\b|\{))", rest)
    if rm:
        ret_ty = " ".join(rm.group(1).split())
    ptys: list[str] = []
    for p in _split_top_level_commas(params_raw):
        ps = " ".join(p.split())
        if ps in ("self", "&self", "&mut self") or re.match(r"^(?:mut\s+)?self$", ps):
            ptys.append(ps)
            continue
        if ":" in ps:
            ptys.append(ps.split(":", 1)[1].strip())
    return ptys, ret_ty


def _ret_conv_expr(call_expr: str, rust_ret: str, wrap_ret: str) -> str:
    """Emit a safe conversion expression when wrap_ret widens usize/isize to u64/i64."""
    r = " ".join(rust_ret.split())
    w = " ".join(wrap_ret.split())
    if r == "usize" and w == "u64":
        return f"({call_expr}) as u64"
    if r == "isize" and w == "i64":
        return f"({call_expr}) as i64"
    ro = parse_option_type(r)
    wo = parse_option_type(w)
    if ro is not None and wo is not None and ro != wo:
        if ro == "usize" and wo == "u64":
            return f"({call_expr}).map(|_v| _v as u64)"
        if ro == "isize" and wo == "i64":
            return f"({call_expr}).map(|_v| _v as i64)"
    rr = parse_result_type(r)
    wr = parse_result_type(w)
    if rr is not None and wr is not None and rr[0] != wr[0]:
        if rr[0] == "usize" and wr[0] == "u64":
            return f"({call_expr}).map(|_v| _v as u64)"
        if rr[0] == "isize" and wr[0] == "i64":
            return f"({call_expr}).map(|_v| _v as i64)"
    return call_expr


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
    ir_functions: list[dict[str, Any]] | None = None,
    image: str = DEFAULT_SANDBOX_IMAGE,
    mut_ref_params: list[bool] | None = None,
    force_in_crate: bool = False,
    target_kind: str = "lib",
    target_bin: str = "",
    is_private: bool = False,
) -> list[PortCase]:
    """Compile and run a temporary bin oracle inside the disposable crate copy under --network=none."""
    opt_inner = parse_option_type(result_type)
    res_pair = parse_result_type(result_type)
    is_opt_res = opt_inner is not None or res_pair is not None
    public_ctors = _find_public_tuple_ctors(ir_structs, ir_methods)
    public_getters = _find_public_field_getters(ir_structs, ir_methods)
    scalar_field_types = {
        "i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize",
        "f64", "bool", "str", "String", "std::string::String", "alloc::string::String",
    }

    def _resolve_struct_name(ty: str) -> str | None:
        if ty in ir_structs:
            return ty
        if "::" in ty and not ty.startswith(("std::", "core::", "alloc::")):
            short = ty.split("::")[-1]
            if short in ir_structs:
                return short
        return None

    def _resolve_enum_name(ty: str) -> str | None:
        if ty in ir_enums:
            return ty
        if "::" in ty and not ty.startswith(("std::", "core::", "alloc::")):
            short = ty.split("::")[-1]
            if short in ir_enums:
                return short
        return None

    def _strip_shared_ref(ty: str) -> str:
        t = ty.strip()
        if t.startswith("&mut "):
            return t[5:].strip()
        if t.startswith("&") and not t.startswith("&[") and t != "&str":
            return t[1:].strip()
        return t

    def _norm_blood_ty(ty: str) -> str:
        t = _strip_shared_ref(ty)
        if t in ("&str", "String", "std::string::String", "alloc::string::String"):
            return "str"
        if t == "usize":
            return "u64"
        if t == "isize":
            return "i64"
        if "::" in t and not t.startswith(("std::", "core::", "alloc::")):
            return t.split("::")[-1]
        return t

    def _needs_in_crate_structs(tys: list[str]) -> set[str]:
        found: set[str] = set()
        seen: set[str] = set()

        def _scan(t: str) -> None:
            t = _strip_shared_ref(t)
            if t in seen:
                return
            seen.add(t)
            for inner in (parse_option_type(t), parse_vec_type(t), parse_slice_type(t), parse_set_type(t)):
                if inner is not None:
                    _scan(inner)
                    return
            rp = parse_result_type(t) or parse_map_type(t)
            if rp is not None:
                _scan(rp[0])
                _scan(rp[1])
                return
            tp = parse_tuple_type(t)
            if tp is not None:
                for et in tp:
                    _scan(et)
                return
            sn = _resolve_struct_name(t)
            if sn is not None:
                st = ir_structs[sn]
                for f in st.get("fields", []):
                    if not f.get("public") and not public_getters.get((sn, f["name"])):
                        found.add(sn)
                    _scan(f["ty"])
                return
            en = _resolve_enum_name(t)
            if en is not None:
                for v in ir_enums[en].get("variants", []):
                    for vf in v.get("fields", []):
                        _scan(vf["ty"])

        for t in tys:
            _scan(t)
        return found

    def _qualify_ty_for_crate(ty: str, *, for_return: bool = False) -> str:
        t = ty.strip()
        if t.startswith("&mut "):
            return f"&mut {_qualify_ty_for_crate(t[5:], for_return=True)}"
        if t.startswith("&") and not t.startswith("&["):
            lt_m = re.match(r"^&('[A-Za-z0-9_]+)\s+(.+)$", t)
            if lt_m:
                lt, inner = lt_m.group(1), lt_m.group(2).strip()
                if inner == "str":
                    return f"&{lt} str"
                slice_lt = parse_slice_type(inner) if inner.startswith("[") else None
                if slice_lt is not None and _is_fixed_array(inner) is None:
                    return f"&{lt} [{_qualify_ty_for_crate(slice_lt, for_return=True)}]"
                return f"&{lt} {_qualify_ty_for_crate(inner, for_return=True)}"
            inner = t[1:].strip()
            if inner == "str":
                return "&str"
            return f"&{_qualify_ty_for_crate(inner, for_return=True)}"
        if t == "str":
            return "String" if for_return else "&str"
        if t == "()":
            return "()"
        if t in scalar_field_types:
            return t
        vec_in = parse_vec_type(t)
        if vec_in is not None:
            return f"Vec<{_qualify_ty_for_crate(vec_in, for_return=True)}>"
        slice_in = parse_slice_type(t)
        if slice_in is not None:
            return f"&[{_qualify_ty_for_crate(slice_in, for_return=True)}]"
        arr = _is_fixed_array(t)
        if arr is not None:
            elem_ty, arr_len = arr
            return f"[{_qualify_ty_for_crate(elem_ty, for_return=True)}; {arr_len}]"
        opt_in = parse_option_type(t)
        if opt_in is not None:
            return f"Option<{_qualify_ty_for_crate(opt_in, for_return=True)}>"
        res_p = parse_result_type(t)
        if res_p is not None:
            ok_ty, err_ty = res_p
            return f"Result<{_qualify_ty_for_crate(ok_ty, for_return=True)}, {_qualify_ty_for_crate(err_ty, for_return=True)}>"
        map_p = parse_map_type(t)
        if map_p is not None:
            k_ty, v_ty = map_p
            prefix = "std::collections::BTreeMap" if "BTreeMap" in t else "std::collections::HashMap"
            return f"{prefix}<{_qualify_ty_for_crate(k_ty, for_return=True)}, {_qualify_ty_for_crate(v_ty, for_return=True)}>"
        set_in = parse_set_type(t)
        if set_in is not None:
            prefix = "std::collections::BTreeSet" if "BTreeSet" in t else "std::collections::HashSet"
            return f"{prefix}<{_qualify_ty_for_crate(set_in, for_return=True)}>"
        tup_elems = parse_tuple_type(t)
        if tup_elems is not None:
            if len(tup_elems) == 1:
                return f"({_qualify_ty_for_crate(tup_elems[0], for_return=True)},)"
            return f"({', '.join(_qualify_ty_for_crate(et, for_return=True) for et in tup_elems)})"
        sn = _resolve_struct_name(t)
        if sn is not None:
            spath = ir_structs[sn].get("path") or sn
            return spath if spath.startswith("crate::") else f"crate::{spath}"
        en = _resolve_enum_name(t)
        if en is not None:
            epath = ir_enums[en].get("path") or en
            return epath if epath.startswith("crate::") else f"crate::{epath}"
        if "::" in t and not t.startswith(("std::", "core::", "alloc::", "crate::")):
            return f"crate::{t}"
        return t

    # Emit a temporary #[cfg(test)] pub(crate) wrapper inside the defining submodule
    # for private free functions or private inherent methods so _tf_oracle_mod avoids E0603.
    submod_fn_helper: tuple[str, str, list[str], str] | None = None
    # (target_mod_path_for_lookup, call_kind, helper_lines, call_expr_target)
    _pkg_dir_for_sig = _find_pkg_dir(manifest_copy, crate_name)
    _entry_rs_for_sig = (
        (_pkg_dir_for_sig / "src" / "main.rs")
        if target_kind == "bin"
        else _find_lib_rs_path(_pkg_dir_for_sig)
    )

    def _build_wrapper_body(
        callee_expr: str,
        w_ptys: list[str],
        w_ret: str,
        start_idx: int,
        p_infos: list[dict[str, Any]] | None,
        sig_hints: tuple[list[str], str] | None,
    ) -> tuple[str, str]:
        rust_ptys = sig_hints[0] if sig_hints else []
        rust_ret = sig_hints[1] if sig_hints else ""
        pre_stmts: list[str] = []
        post_stmts: list[str] = []
        call_args: list[str] = []
        for i in range(start_idx, len(w_ptys)):
            wt = w_ptys[i]
            rt = rust_ptys[i] if i < len(rust_ptys) else ""
            is_mut = bool(mut_ref_params and i < len(mut_ref_params) and mut_ref_params[i])
            is_ref_ir = bool(p_infos and i < len(p_infos) and p_infos[i].get("is_ref"))
            if is_mut:
                if wt == "&mut u64" and rt == "&mut usize":
                    pre_stmts.append(f"let mut _m{i}: usize = (*_p{i}) as usize;")
                    call_args.append(f"&mut _m{i}")
                    post_stmts.append(f"*_p{i} = _m{i} as u64;")
                elif wt == "&mut i64" and rt == "&mut isize":
                    pre_stmts.append(f"let mut _m{i}: isize = (*_p{i}) as isize;")
                    call_args.append(f"&mut _m{i}")
                    post_stmts.append(f"*_p{i} = _m{i} as i64;")
                else:
                    call_args.append(f"_p{i}")
            elif not wt.startswith("&") and (is_ref_ir or (rt.startswith("&") and not rt.startswith("&mut "))):
                if wt == "u64" and rt == "&usize":
                    pre_stmts.append(f"let _r{i}: usize = _p{i} as usize;")
                    call_args.append(f"&_r{i}")
                elif wt == "i64" and rt == "&isize":
                    pre_stmts.append(f"let _r{i}: isize = _p{i} as isize;")
                    call_args.append(f"&_r{i}")
                else:
                    call_args.append(f"&_p{i}")
            elif wt == "u64" and rt == "usize":
                call_args.append(f"_p{i} as usize")
            elif wt == "i64" and rt == "isize":
                call_args.append(f"_p{i} as isize")
            else:
                call_args.append(f"_p{i}")
        raw_call = f"{callee_expr}({', '.join(call_args)})"
        ret_expr = _ret_conv_expr(raw_call, rust_ret, w_ret) if rust_ret else raw_call
        if pre_stmts or post_stmts:
            parts = [*pre_stmts, f"let _tf_res = {ret_expr};", *post_stmts, "_tf_res"]
            return " ".join(parts), w_ret
        return ret_expr, w_ret

    def _read_sig_hints(lookup_path: str, short_name: str, ty_name: str | None = None) -> tuple[list[str], str] | None:
        if _entry_rs_for_sig is None or not _entry_rs_for_sig.is_file():
            return None
        mod_file = _find_mod_rs_path(_pkg_dir_for_sig, _entry_rs_for_sig, lookup_path)
        if mod_file is None or not mod_file.is_file():
            return None
        return _extract_rust_fn_sig_hints(mod_file.read_text(encoding="utf-8"), short_name, ty_name=ty_name)

    if "." in fn_path:
        _ty_name, _meth = fn_path.split(".", 1)
        _m_info = next((m for m in (ir_methods or []) if m.get("type") == _ty_name and m.get("name") == _meth), None)
        _m_trait = _m_info.get("trait") if _m_info else None
        _is_priv_meth = is_private or (_m_info is not None and not _m_info.get("public"))
        _ty_info = ir_structs.get(_ty_name) or ir_enums.get(_ty_name) or {}
        _ty_path = _ty_info.get("path") or _ty_name
        if not _m_trait and _is_priv_meth and "::" in _ty_path:
            _mod_path = _ty_path.rsplit("::", 1)[0]
            _safe_ty = re.sub(r"[^A-Za-z0-9_]", "_", _ty_name)
            _safe_meth = re.sub(r"[^A-Za-z0-9_]", "_", _meth)
            _sig_hints = _read_sig_hints(_ty_path, _meth, ty_name=_ty_name)
            _w_ptys = [_qualify_ty_for_crate(pt, for_return=False) for pt in param_types]
            if mut_ref_params:
                _w_ptys = [
                    (f"&mut {pt}" if (i < len(mut_ref_params) and mut_ref_params[i] and not pt.startswith("&mut ")) else pt)
                    for i, pt in enumerate(_w_ptys)
                ]
            _raw_ret = (_m_info.get("result") if _m_info else None) or result_type
            _w_ret = _qualify_ty_for_crate(_raw_ret, for_return=True)
            _has_self = bool(_m_info and _m_info.get("params") and _m_info["params"][0].get("name") == "self")
            _p_infos = _m_info.get("params") if _m_info else None
            if _has_self:
                _self_is_mut = bool(mut_ref_params and mut_ref_params[0])
                _self_is_ref = bool(_m_info["params"][0].get("is_ref"))
                _self_p = "&mut self" if _self_is_mut else ("&self" if _self_is_ref else "self")
                _rest_p = ", ".join(f"_p{i}: {pt}" for i, pt in enumerate(_w_ptys[1:], start=1))
                _sig_p = f"{_self_p}, {_rest_p}" if _rest_p else _self_p
                _hname = f"_tf_call_{_safe_meth}"
                _body_expr, _w_ret = _build_wrapper_body(f"self.{_meth}", _w_ptys, _w_ret, 1, _p_infos, _sig_hints)
                submod_fn_helper = (
                    _ty_path,
                    "method",
                    [f"#[cfg(test)]\nimpl {_ty_name} {{\n    pub(crate) fn {_hname}({_sig_p}) -> {_w_ret} {{ {_body_expr} }}\n}}"],
                    _hname,
                )
            else:
                _hname = f"_tf_call_{_safe_ty}_{_safe_meth}"
                _all_p = ", ".join(f"_p{i}: {pt}" for i, pt in enumerate(_w_ptys))
                _body_expr, _w_ret = _build_wrapper_body(f"{_ty_name}::{_meth}", _w_ptys, _w_ret, 0, _p_infos, _sig_hints)
                submod_fn_helper = (
                    _ty_path,
                    "free",
                    [f"#[cfg(test)]\npub(crate) fn {_hname}({_all_p}) -> {_w_ret} {{ {_body_expr} }}"],
                    f"crate::{_mod_path}::{_hname}",
                )
    elif is_private and "::" in fn_path:
        _mod_path, _short_fn = fn_path.rsplit("::", 1)
        _safe_fn = re.sub(r"[^A-Za-z0-9_]", "_", _short_fn)
        _hname = f"_tf_call_{_safe_fn}"
        _fn_info = next(
            (f for f in (ir_functions or []) if (f.get("path") or f.get("name")) == fn_path),
            None,
        )
        _sig_hints = _read_sig_hints(fn_path, _short_fn)
        _w_ptys = [_qualify_ty_for_crate(pt, for_return=False) for pt in param_types]
        if mut_ref_params:
            _w_ptys = [
                (f"&mut {pt}" if (i < len(mut_ref_params) and mut_ref_params[i] and not pt.startswith("&mut ")) else pt)
                for i, pt in enumerate(_w_ptys)
            ]
        _raw_ret = (_fn_info.get("result") if _fn_info else None) or result_type
        _w_ret = _qualify_ty_for_crate(_raw_ret, for_return=True)
        if _sig_hints and _raw_ret == result_type:
            # If ir_functions was omitted, recover &'static str in Option/Result from source.
            _sr = _sig_hints[1]
            if "&" in _sr and ("str" in _sr) and "&" not in _w_ret:
                _w_ret = _qualify_ty_for_crate(_sr, for_return=True)
        _all_p = ", ".join(f"_p{i}: {pt}" for i, pt in enumerate(_w_ptys))
        _p_infos = _fn_info.get("params") if _fn_info else None
        _body_expr, _w_ret = _build_wrapper_body(_short_fn, _w_ptys, _w_ret, 0, _p_infos, _sig_hints)
        submod_fn_helper = (
            fn_path,
            "free",
            [f"#[cfg(test)]\npub(crate) fn {_hname}({_all_p}) -> {_w_ret} {{ {_body_expr} }}"],
            f"crate::{_mod_path}::{_hname}",
        )

    obs_types = [result_type]
    if mut_ref_params:
        obs_types.extend(pt for pt, m in zip(param_types, mut_ref_params) if m)
    priv_obs_structs = _needs_in_crate_structs(obs_types)
    in_crate = bool(priv_obs_structs) or bool(submod_fn_helper) or force_in_crate or (target_kind == "bin")
    root_prefix = "crate" if in_crate else crate_name
    submod_helpers: dict[str, tuple[str, list[str]]] = {}  # sname -> (mod_path, helper_code)
    for sn in sorted(priv_obs_structs):
        st = ir_structs[sn]
        spath = st.get("path") or sn
        if "::" in spath:
            mod_path = spath.rsplit("::", 1)[0]
            sfields = st.get("fields", [])
            is_tup = bool(st.get("is_tuple"))
            ret_tys = ", ".join(f"&{f.get('orig_ty') or f['ty']}" for f in sfields)
            if len(sfields) == 1:
                ret_tys = f"({ret_tys},)"
            else:
                ret_tys = f"({ret_tys})"
            accs = ", ".join(f"&v.{fi}" if is_tup else f"&v.{f['name']}" for fi, f in enumerate(sfields))
            if len(sfields) == 1:
                accs = f"({accs},)"
            else:
                accs = f"({accs})"
            hname = f"_tf_fields_{sn}"
            submod_helpers[sn] = (
                f"crate::{mod_path}::{hname}",
                [f"#[cfg(test)]\npub(crate) fn {hname}(v: &{sn}) -> {ret_tys} {{ {accs} }}"],
            )

    def _emit_print_val(expr: str, ty: str, depth: int = 0) -> list[str]:
        if depth > 4:
            raise Problem(f"unsupported nested return type for oracle comparison: {ty}")
        ty = _strip_shared_ref(ty)
        if ty == "()":
            return ['println!("UNIT");']
        if ty in ("bool", "str", "String", "std::string::String", "alloc::string::String") or _is_fixed_array(ty) is not None:
            return [f'println!("{{:?}}", {expr});']
        if ty in scalar_field_types:
            return [f'println!("{{}}", {expr});']
        vec_in = parse_vec_type(ty) or parse_slice_type(ty)
        if vec_in is not None:
            lv = f"_len{depth}"
            ev = f"_el{depth}"
            inner = " ".join(_emit_print_val(ev, vec_in, depth + 1))
            return [f'let {lv} = ({expr}).len(); println!("VEC {{}}", {lv}); for {ev} in ({expr}).iter() {{ {inner} }}']
        map_p = parse_map_type(ty)
        if map_p is not None:
            k_ty, v_ty = map_p
            lv = f"_mlen{depth}"
            kv, vv = f"_mk{depth}", f"_mv{depth}"
            k_stmts = " ".join(_emit_print_val(kv, k_ty, depth + 1))
            v_stmts = " ".join(_emit_print_val(vv, v_ty, depth + 1))
            return [f'let {lv} = ({expr}).len(); println!("MAP {{}}", {lv}); for ({kv}, {vv}) in ({expr}).iter() {{ {k_stmts} {v_stmts} }}']
        set_in = parse_set_type(ty)
        if set_in is not None:
            lv = f"_slen{depth}"
            ev = f"_se{depth}"
            inner = " ".join(_emit_print_val(ev, set_in, depth + 1))
            return [f'let {lv} = ({expr}).len(); println!("SET {{}}", {lv}); for {ev} in ({expr}).iter() {{ {inner} }}']
        opt_in = parse_option_type(ty)
        if opt_in is not None:
            ov = f"_ov{depth}"
            inner = " ".join(_emit_print_val(ov, opt_in, depth + 1))
            return [f'match {expr} {{ Some(ref {ov}) => {{ println!("SOME"); {inner} }} None => {{ println!("NONE"); }} }}']
        res_p = parse_result_type(ty)
        if res_p is not None:
            ok_ty, err_ty = res_p
            ov, ev = f"_rok{depth}", f"_rerr{depth}"
            ok_s = " ".join(_emit_print_val(ov, ok_ty, depth + 1))
            err_s = " ".join(_emit_print_val(ev, err_ty, depth + 1))
            return [f'match {expr} {{ Ok(ref {ov}) => {{ println!("OK"); {ok_s} }} Err(ref {ev}) => {{ println!("ERR"); {err_s} }} }}']
        sname = _resolve_struct_name(ty)
        if sname is not None:
            st = ir_structs[sname]
            sfields = st.get("fields", [])
            if not sfields:
                raise Problem(f"unsupported empty struct return type for oracle comparison: {ty}")
            is_tup = bool(st.get("is_tuple"))
            if sname in submod_helpers:
                hcall, _ = submod_helpers[sname]
                tv = f"_tfv{depth}"
                stmts: list[str] = [f"let {tv} = {hcall}(&({expr}));"]
                for fi, f in enumerate(sfields):
                    stmts.extend(_emit_print_val(f"{tv}.{fi}", f["ty"], depth + 1))
                return stmts
            stmts = []
            for fi, f in enumerate(sfields):
                if f.get("public") or in_crate:
                    acc = f"({expr}).{fi}" if is_tup else f"({expr}).{f['name']}"
                else:
                    gmeth = public_getters.get((sname, f["name"]))
                    if not gmeth:
                        raise Problem(f"struct return type {sname} has private field {f['name']} and no public getter")
                    acc = f"({expr}).{gmeth}()"
                stmts.extend(_emit_print_val(acc, f["ty"], depth + 1))
            return stmts
        ename = _resolve_enum_name(ty)
        if ename is not None:
            en = ir_enums[ename]
            epath = en.get("path") or ename
            arms = []
            for v in en.get("variants", []):
                vk = v.get("kind", "unit")
                vn = v["name"]
                if vk == "unit":
                    arms.append(f'{root_prefix}::{epath}::{vn} => {{ println!("{ename}::{vn}"); }}')
                elif vk == "tuple":
                    vfs = v.get("fields", [])
                    binds = [f"_f{depth}_{fi}" for fi in range(len(vfs))]
                    sub: list[str] = [f'println!("{ename}::{vn}");']
                    for bname, vf in zip(binds, vfs):
                        sub.extend(_emit_print_val(bname, vf["ty"], depth + 1))
                    arms.append(f'{root_prefix}::{epath}::{vn}({", ".join("ref " + b for b in binds)}) => {{ {" ".join(sub)} }}')
                elif vk == "struct":
                    vfs = v.get("fields", [])
                    binds = [f"_sf{depth}_{fi}" for fi in range(len(vfs))]
                    pats = ", ".join(f"{vf['name']}: ref {b}" for vf, b in zip(vfs, binds))
                    sub = [f'println!("{ename}::{vn}");']
                    for bname, vf in zip(binds, vfs):
                        sub.extend(_emit_print_val(bname, vf["ty"], depth + 1))
                    arms.append(f'{root_prefix}::{epath}::{vn} {{ {pats} }} => {{ {" ".join(sub)} }}')
                else:
                    raise Problem(f"unsupported enum variant kind {vk} in oracle output for {ename}")
            return [f"match {expr} {{ " + " ".join(arms) + " }"]
        tup_elems = parse_tuple_type(ty)
        if tup_elems is not None:
            tv = f"_tup{depth}"
            stmts = [f"let ref {tv} = {expr};"]
            for ti, et in enumerate(tup_elems):
                stmts.extend(_emit_print_val(f"{tv}.{ti}", et, depth + 1))
            return stmts
        raise Problem(f"unsupported inner return type for oracle comparison: {ty}")

    def _parse_val_from_lines(raw: list[str], pos: int, ty: str) -> tuple[Any, int]:
        ty = _strip_shared_ref(ty)
        if ty == "()":
            if raw[pos].strip() != "UNIT":
                raise Problem(f"expected UNIT oracle marker, got {raw[pos]!r}")
            return None, pos + 1
        if ty == "bool":
            return raw[pos].strip() == "true", pos + 1
        if ty == "f64":
            return float(raw[pos].strip()), pos + 1
        if ty in ("str", "String", "std::string::String", "alloc::string::String"):
            return _parse_rust_debug_str(raw[pos].strip()), pos + 1
        if _is_fixed_array(ty) is not None:
            return json.loads(raw[pos].strip()), pos + 1
        if ty in scalar_field_types:
            return int(raw[pos].strip()), pos + 1
        vec_in = parse_vec_type(ty) or parse_slice_type(ty)
        if vec_in is not None:
            hdr = raw[pos].strip()
            if not hdr.startswith("VEC "):
                raise Problem(f"expected VEC marker, got {hdr!r}")
            n = int(hdr[4:])
            pos += 1
            items = []
            for _ in range(n):
                iv, pos = _parse_val_from_lines(raw, pos, vec_in)
                items.append(iv)
            return {"__vec__": items, "ty": _norm_blood_ty(vec_in)}, pos
        map_p = parse_map_type(ty)
        if map_p is not None:
            k_ty, v_ty = map_p
            hdr = raw[pos].strip()
            if not hdr.startswith("MAP "):
                raise Problem(f"expected MAP marker, got {hdr!r}")
            n = int(hdr[4:])
            pos += 1
            pairs = []
            for _ in range(n):
                kv, pos = _parse_val_from_lines(raw, pos, k_ty)
                vv, pos = _parse_val_from_lines(raw, pos, v_ty)
                pairs.append((kv, vv))
            return {"__map__": pairs, "kty": _norm_blood_ty(k_ty), "vty": _norm_blood_ty(v_ty)}, pos
        set_in = parse_set_type(ty)
        if set_in is not None:
            hdr = raw[pos].strip()
            if not hdr.startswith("SET "):
                raise Problem(f"expected SET marker, got {hdr!r}")
            n = int(hdr[4:])
            pos += 1
            items = []
            for _ in range(n):
                iv, pos = _parse_val_from_lines(raw, pos, set_in)
                items.append(iv)
            return {"__set__": items, "ty": _norm_blood_ty(set_in)}, pos
        opt_in = parse_option_type(ty)
        if opt_in is not None:
            tag = raw[pos].strip()
            pos += 1
            if tag == "NONE":
                return {"__option__": "None"}, pos
            if tag == "SOME":
                val, pos = _parse_val_from_lines(raw, pos, opt_in)
                return {"__option__": "Some", "value": val, "ty": _norm_blood_ty(opt_in)}, pos
            raise Problem(f"unexpected Option oracle marker: {tag!r}")
        res_p = parse_result_type(ty)
        if res_p is not None:
            ok_ty, err_ty = res_p
            tag = raw[pos].strip()
            pos += 1
            if tag == "OK":
                val, pos = _parse_val_from_lines(raw, pos, ok_ty)
                return {"__result__": "Ok", "value": val, "ty": _norm_blood_ty(ok_ty)}, pos
            if tag == "ERR":
                val, pos = _parse_val_from_lines(raw, pos, err_ty)
                return {"__result__": "Err", "value": val, "ty": _norm_blood_ty(err_ty)}, pos
            raise Problem(f"unexpected Result oracle marker: {tag!r}")
        sname = _resolve_struct_name(ty)
        if sname is not None:
            st = ir_structs[sname]
            fmap = {}
            for f in st.get("fields", []):
                fv, pos = _parse_val_from_lines(raw, pos, f["ty"])
                fmap[f["name"]] = (fv, _norm_blood_ty(f["ty"]))
            return {"__struct__": sname, "fields": fmap}, pos
        ename = _resolve_enum_name(ty)
        if ename is not None:
            tag = raw[pos].strip()
            pos += 1
            prefix = f"{ename}::"
            if not tag.startswith(prefix):
                raise Problem(f"expected enum marker {prefix}*, got {tag!r}")
            vn = tag[len(prefix):]
            en = ir_enums[ename]
            variant = next((v for v in en.get("variants", []) if v["name"] == vn), None)
            if variant is None:
                raise Problem(f"unknown enum variant {tag!r}")
            vk = variant.get("kind", "unit")
            if vk == "unit":
                return {"__enum__": ename, "variant": vn}, pos
            if vk == "struct":
                named_out = {}
                for vf in variant.get("fields", []):
                    fv, pos = _parse_val_from_lines(raw, pos, vf["ty"])
                    named_out[vf["name"]] = (fv, _norm_blood_ty(vf["ty"]))
                return {"__enum__": ename, "variant": vn, "named_fields": named_out}, pos
            fields_out = []
            for vf in variant.get("fields", []):
                fv, pos = _parse_val_from_lines(raw, pos, vf["ty"])
                fields_out.append((fv, _norm_blood_ty(vf["ty"])))
            return {"__enum__": ename, "variant": vn, "fields": fields_out}, pos
        tup_elems = parse_tuple_type(ty)
        if tup_elems is not None:
            elems_out = []
            for et in tup_elems:
                ev, pos = _parse_val_from_lines(raw, pos, et)
                elems_out.append((ev, _norm_blood_ty(et)))
            return {"__tuple__": elems_out}, pos
        raise Problem(f"cannot parse oracle output for type {ty}")

    lines = [
        '#[cfg(test)]',
        'mod _tf_oracle_mod {',
        '    #[allow(unused_imports)]',
        '    use super::*;',
        '    #[test]',
        '    fn _tf_run() {',
        '        println!("__TF_ORACLE_BEGIN__");',
    ] if in_crate else [
        "#![allow(dead_code)]",
        "fn main() {",
    ]
    ind = "        " if in_crate else "    "
    has_mut = bool(mut_ref_params and any(mut_ref_params))
    for row in inputs:
        lits = [
            _crate_rust_literal(v, _strip_shared_ref(t), crate_name, ir_structs, ir_enums, public_ctors, root_prefix=root_prefix)
            for v, t in zip(row, param_types)
        ]
        arg_names = [f"_a{i}" for i in range(len(lits))]
        lines.append(f"{ind}{{")
        for i, (aname, lit) in enumerate(zip(arg_names, lits)):
            mut_kw = "mut " if (mut_ref_params and i < len(mut_ref_params) and mut_ref_params[i]) else ""
            lines.append(f"{ind}    let {mut_kw}{aname} = {lit};")
        pass_args = [
            (f"&mut {aname}" if (mut_ref_params and i < len(mut_ref_params) and mut_ref_params[i]) else aname)
            for i, aname in enumerate(arg_names)
        ]
        if "." in fn_path:
            ty_name, meth = fn_path.split(".", 1)
            m_info = next((m for m in (ir_methods or []) if m.get("type") == ty_name and m.get("name") == meth), None)
            m_trait = m_info.get("trait") if m_info else None
            if m_trait:
                ty_info = ir_structs.get(ty_name) or ir_enums.get(ty_name) or {}
                ty_path = ty_info.get("path") or ty_name
                call_args = []
                for ai, (aname, pa) in enumerate(zip(arg_names, pass_args)):
                    if ai == 0 and m_info and m_info.get("params") and m_info["params"][0].get("name") == "self":
                        if mut_ref_params and mut_ref_params[0]:
                            call_args.append(f"&mut {aname}")
                        elif m_info["params"][0].get("is_ref"):
                            call_args.append(f"&{aname}")
                        else:
                            call_args.append(aname)
                    else:
                        call_args.append(pa)
                call = f"<{root_prefix}::{ty_path} as {m_trait}>::{meth}({', '.join(call_args)})"
            elif submod_fn_helper is not None and submod_fn_helper[1] == "method":
                call = f"({arg_names[0]}).{submod_fn_helper[3]}({', '.join(pass_args[1:])})"
            elif submod_fn_helper is not None and submod_fn_helper[1] == "free":
                call = f"{submod_fn_helper[3]}({', '.join(pass_args)})"
            elif m_info and m_info.get("params") and m_info["params"][0].get("name") == "self" and param_types and row and isinstance(row[0], dict):
                call = f"({arg_names[0]}).{meth}({', '.join(pass_args[1:])})"
            else:
                ty_info = ir_structs.get(ty_name) or ir_enums.get(ty_name) or {}
                ty_path = ty_info.get("path") or ty_name
                call = f"{root_prefix}::{ty_path}::{meth}({', '.join(pass_args)})"
        elif submod_fn_helper is not None and submod_fn_helper[1] == "free":
            call = f"{submod_fn_helper[3]}({', '.join(pass_args)})"
        else:
            call = f"{root_prefix}::{fn_path}({', '.join(pass_args)})"
        lines.append(f"{ind}    let _r = {call};")
        lines.extend(f"{ind}    " + s for s in _emit_print_val("_r", result_type))
        if has_mut and mut_ref_params is not None:
            for i, is_m in enumerate(mut_ref_params):
                if is_m:
                    lines.extend(f"{ind}    " + s for s in _emit_print_val(arg_names[i], param_types[i]))
        lines.append(f"{ind}}}")
    if in_crate:
        lines.extend([
            '        println!("__TF_ORACLE_END__");',
            "    }",
            "}",
        ])
    else:
        lines.append("}")

    pkg_dir = _find_pkg_dir(manifest_copy, crate_name)
    manifest_toml = pkg_dir / "Cargo.toml"
    rel_manifest_dir = manifest_copy.relative_to(crate_copy).as_posix()
    work_dir = "/crate" if rel_manifest_dir == "." else f"/crate/{rel_manifest_dir}"
    rel_manifest = manifest_toml.relative_to(crate_copy).as_posix()

    if in_crate:
        if target_kind == "bin":
            lib_rs = pkg_dir / "src" / "main.rs"
            if not lib_rs.is_file():
                raise Problem(f"in-crate bin oracle requires src/main.rs for crate {crate_name}")
            test_target_flag = f"--bin {target_bin or crate_name}"
        else:
            lib_rs = _find_lib_rs_path(pkg_dir)
            if lib_rs is None:
                raise Problem(f"in-crate oracle requires lib.rs for crate {crate_name}")
            test_target_flag = "--lib"
        backups: list[tuple[Path, str]] = []
        try:
            # Inject submodule read-only field observers if any private struct lives in a submodule
            by_file: dict[Path, list[str]] = {}
            for sn, (_hcall, hlines) in submod_helpers.items():
                mod_file = _find_mod_rs_path(pkg_dir, lib_rs, ir_structs[sn].get("path") or sn)
                if mod_file is None:
                    raise Problem(f"cannot locate defining module file for private-field struct {sn}")
                by_file.setdefault(mod_file, []).extend(hlines)
            if submod_fn_helper is not None:
                _fn_lookup_path, _kind, _fn_hlines, _htarget = submod_fn_helper
                _fn_mod_file = _find_mod_rs_path(pkg_dir, lib_rs, _fn_lookup_path)
                if _fn_mod_file is None:
                    raise Problem(f"cannot locate defining module file for private function {fn_path}")
                by_file.setdefault(_fn_mod_file, []).extend(_fn_hlines)
            for fpath, hlines in by_file.items():
                orig_txt = fpath.read_text(encoding="utf-8")
                backups.append((fpath, orig_txt))
                fpath.write_text(orig_txt + "\n\n" + "\n\n".join(hlines) + "\n", encoding="utf-8")
            # Append in-crate oracle module to lib_rs/main_rs (or append if already backed up)
            cur_lib = lib_rs.read_text(encoding="utf-8")
            if all(p != lib_rs for p, _ in backups):
                backups.append((lib_rs, cur_lib))
            lib_rs.write_text(cur_lib + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
            cmd = f"cargo test --offline --manifest-path /crate/{rel_manifest} {test_target_flag} _tf_oracle_mod::_tf_run -- --exact --nocapture"
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                    "-v", f"{crate_copy.resolve()}:/crate",
                    "-v", f"{vendor_dir.resolve()}:/vendor:ro",
                    "-w", work_dir,
                    image, "sh", "-c", cmd,
                ],
                capture_output=True, text=True, timeout=180,
            )
        finally:
            for fpath, orig_txt in reversed(backups):
                fpath.write_text(orig_txt, encoding="utf-8")
        if proc.returncode != 0:
            raise Problem(f"in-crate oracle failed: {_first_error_line(proc.stderr + proc.stdout)}")
        all_lines = [ln.rstrip("\r\n") for ln in proc.stdout.splitlines()]
        try:
            bi = all_lines.index("__TF_ORACLE_BEGIN__") + 1
            ei = all_lines.index("__TF_ORACLE_END__", bi)
            raw_lines = [ln for ln in all_lines[bi:ei] if ln.strip() != ""]
        except ValueError:
            raise Problem(f"in-crate oracle missing sentinel markers: {_first_error_line(proc.stdout + proc.stderr)}")
    else:
        bin_dir = pkg_dir / "src" / "bin"
        mkdir(bin_dir)
        oracle_rs = bin_dir / "_tf_oracle.rs"
        oracle_rs.write_text("\n".join(lines) + "\n", encoding="utf-8")
        orig_toml = manifest_toml.read_text(encoding="utf-8") if manifest_toml.is_file() else None
        if orig_toml is not None and 'name = "_tf_oracle"' not in orig_toml:
            manifest_toml.write_text(
                orig_toml.rstrip() + '\n\n[[bin]]\nname = "_tf_oracle"\npath = "src/bin/_tf_oracle.rs"\n',
                encoding="utf-8",
            )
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
            if orig_toml is not None:
                manifest_toml.write_text(orig_toml, encoding="utf-8")
            if oracle_rs.exists():
                oracle_rs.unlink()
        if proc.returncode != 0:
            raise Problem(f"crate oracle failed: {_first_error_line(proc.stderr + proc.stdout)}")
        raw_lines = [ln.rstrip("\r\n") for ln in proc.stdout.splitlines() if ln.strip() != ""]
    recorded: list[PortCase] = []
    pos = 0
    for row in inputs:
        if pos >= len(raw_lines):
            raise Problem(f"truncated oracle output at row {len(recorded)} for {result_type}")
        val, pos = _parse_val_from_lines(raw_lines, pos, result_type)
        if has_mut and mut_ref_params is not None:
            mut_vals: dict[int, Any] = {}
            for i, is_m in enumerate(mut_ref_params):
                if is_m:
                    if pos >= len(raw_lines):
                        raise Problem(f"truncated mut oracle output at row {len(recorded)}")
                    mv, pos = _parse_val_from_lines(raw_lines, pos, param_types[i])
                    mut_vals[i] = mv
            recorded.append(PortCase(args=list(row), expected={"__ret__": val, "__mut__": mut_vals}))
        else:
            recorded.append(PortCase(args=list(row), expected=val))
    return recorded


def _slice_ir_for_target(
    ir: dict[str, Any],
    target_key: str,
    is_method: bool,
    extra_methods: list[str] | None = None,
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
    for em in (extra_methods or []):
        if em in by_m and em not in used_ms:
            used_ms.add(em)
            queue.append(("m", em))

    def _note_ty(ty: str) -> None:
        if not ty:
            return
        t = ty.strip()
        if t.startswith("&") and not t.startswith("&mut ") and not t.startswith("&[") and t != "&str":
            _note_ty(t[1:].strip())
            return
        opt_inner = parse_option_type(t)
        if opt_inner is not None:
            _note_ty(opt_inner)
            return
        res_pair = parse_result_type(t)
        if res_pair is not None:
            _note_ty(res_pair[0])
            _note_ty(res_pair[1])
            return
        vec_inner = parse_vec_type(t)
        if vec_inner is not None:
            _note_ty(vec_inner)
            return
        slice_inner = parse_slice_type(t)
        if slice_inner is not None:
            _note_ty(slice_inner)
            return
        map_pair = parse_map_type(t)
        if map_pair is not None:
            _note_ty(map_pair[0])
            _note_ty(map_pair[1])
            return
        set_inner = parse_set_type(t)
        if set_inner is not None:
            _note_ty(set_inner)
            return
        short = t.split("::")[-1] if ("::" in t and not t.startswith(("std::", "core::", "alloc::"))) else t
        if short in by_s and short not in used_ss:
            used_ss.add(short)
            queue.append(("s", short))
        if short in by_e and short not in used_es:
            used_es.add(short)
            queue.append(("e", short))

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
        if k == "call" and isinstance(node.get("callee"), dict) and node["callee"].get("kind") == "path":
            cp = node["callee"].get("path", "")
            if cp in ("std::default::Default::default", "core::default::Default::default", "Default::default"):
                rty = node.get("ty", "")
                rshort = rty.split("::")[-1] if "::" in rty else rty
                dm = f"{rshort}.default"
                if dm in by_m and dm not in used_ms:
                    used_ms.add(dm)
                    queue.append(("m", dm))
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
        "custom_default_types": list(ir.get("custom_default_types") or []),
    }


def evaluate_cargo_root(
    crate_label: str,
    manifest_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
    eval_cache_dir: Path | None = None,
    use_cache: bool = True,
    include_blood_code: bool = False,
    include_private: bool = False,
    include_bins: bool = False,
) -> dict[str, Any]:
    """Vendor, analyze with RUSTC_WRAPPER, build lib, and port+verify functions on a disposable copy."""
    manifest_dir = manifest_dir.resolve()
    full_key = ""
    src_key = ""
    img_id = ""
    cache_sub = "eval_code" if include_blood_code else "eval"
    if include_private or include_bins:
        cache_sub += "_hybrid"
    if use_cache and eval_cache_dir is not None:
        eval_cache_dir = eval_cache_dir.resolve()
        src_key = crate_source_key(manifest_dir)
        img_id = _docker_image_id(image)
        full_key = eval_cache_key(crate_label, manifest_dir, image)
        cached_eval = _read_json_cache(eval_cache_dir / cache_sub / f"{full_key}.json", full_key)
        if isinstance(cached_eval, dict):
            return cached_eval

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
            "exhaustive": 0,
            "limited": 0,
            "total": total,
            "test_fns": counts["test_fns"],
            "items": items,
        }
        if toolchain_note:
            out["toolchain_note"] = toolchain_note
        if use_cache and eval_cache_dir is not None and full_key:
            _write_json_cache(eval_cache_dir / cache_sub / f"{full_key}.json", full_key, out)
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

        _has_lib_target = (manifest_copy / "src" / "lib.rs").is_file() or "[lib]" in (manifest_copy / "Cargo.toml").read_text(encoding="utf-8", errors="replace")
        _has_bin_target = (manifest_copy / "src" / "main.rs").is_file() or (manifest_copy / "src" / "bin").is_dir() or "[[bin]]" in (manifest_copy / "Cargo.toml").read_text(encoding="utf-8", errors="replace")
        if _has_lib_target and _has_bin_target:
            _check_targets = "--lib --bins"
        elif _has_lib_target:
            _check_targets = "--lib"
        elif _has_bin_target:
            _check_targets = "--bins"
        else:
            _check_targets = ""
        # Build rustc_ir and run cargo check + cargo build --lib in --network=none
        cmd = (
            "cp /tools/rustc_wrapper.sh /tmp/rustc_wrapper.sh && "
            "chmod +x /tmp/rustc_wrapper.sh && "
            "rustc /tools/rustc_ir.rs -o /tmp/rustc_ir && "
            f"CARGO_TARGET_DIR=/tmp/ir_target RUSTC_WRAPPER=/tmp/rustc_wrapper.sh cargo check --offline --workspace {_check_targets} && "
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
            try:
                lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
            except Exception as exc:
                err_msg = _normalize_error(f"internal converter error ({type(exc).__name__}): {exc}")
                for fn in ir.get("functions", []):
                    fpath = fn.get("path") or fn.get("name", "<unknown>")
                    seen_names.add(fn.get("name", ""))
                    if (cname, fpath) not in seen_keys:
                        seen_keys.add((cname, fpath))
                        items.append({
                            "crate": crate_label,
                            "file": cname,
                            "name": fpath,
                            "status": "blocked",
                            "category": "internal_error",
                            "reason": err_msg,
                        })
                for m in ir.get("methods", []):
                    full = f"{m.get('type', '?')}.{m.get('name', '?')}"
                    seen_names.add(m.get("name", ""))
                    if (cname, full) not in seen_keys:
                        seen_keys.add((cname, full))
                        items.append({
                            "crate": crate_label,
                            "file": cname,
                            "name": full,
                            "status": "blocked",
                            "category": "internal_error",
                            "reason": err_msg,
                        })
                continue
            ir_structs = {s["name"]: s for s in ir.get("structs", [])}
            ir_enums = {e["name"]: e for e in ir.get("enums", [])}
            blocked_map = {b["name"]: b["reason"] for b in lowered.get("blocked", [])}

            all_targets: list[tuple[str, bool, dict[str, Any] | None, str]] = []
            pending_blood: list[tuple[int, Path, dict[str, Any], list[PortCase], Any, str, dict[str, Any], str, str, dict[str, Any]]] = []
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
                if not include_bins and (ctype != "lib" or not has_lib):
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": f"binary-only target (no lib{cname}.rlib)",
                    })
                    continue
                if not include_private and not entry.get("public"):
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": "private function (not pub)",
                    })
                    continue

                # Include discovered public constructors for private-field param types
                # (including nested fields inside structs/enums/Vec/Option/Result/tuples)
                # so the Blood test harness can construct invariant-preserving instances.
                all_value_ctors = _find_public_value_ctors(ir_structs, ir.get("methods", []), lowered["methods"])
                extra_ctor_ms: list[str] = []
                _seen_ctor_tys: set[str] = set()

                def _collect_nested_ctors(ty: str) -> None:
                    t = ty.strip()
                    if t.startswith("&mut "):
                        t = t[5:].strip()
                    elif t.startswith("&") and not t.startswith("&[") and t != "&str":
                        t = t[1:].strip()
                    if not t or t in _seen_ctor_tys:
                        return
                    _seen_ctor_tys.add(t)
                    for inner in (parse_option_type(t), parse_vec_type(t), parse_slice_type(t), parse_set_type(t)):
                        if inner is not None:
                            _collect_nested_ctors(inner)
                            return
                    rp = parse_result_type(t) or parse_map_type(t)
                    if rp is not None:
                        _collect_nested_ctors(rp[0])
                        _collect_nested_ctors(rp[1])
                        return
                    tp = parse_tuple_type(t)
                    if tp is not None:
                        for et in tp:
                            _collect_nested_ctors(et)
                        return
                    short_p = t.split("::")[-1] if ("::" in t and not t.startswith(("std::", "core::", "alloc::"))) else t
                    if short_p in all_value_ctors:
                        for cinfo in all_value_ctors[short_p]:
                            mk = f"{short_p}.{cinfo['name']}"
                            if mk not in extra_ctor_ms:
                                extra_ctor_ms.append(mk)
                    if short_p in ir_structs:
                        for sf in ir_structs[short_p].get("fields", []):
                            _collect_nested_ctors(sf.get("ty", ""))
                    if short_p in ir_enums:
                        for ev in ir_enums[short_p].get("variants", []):
                            for vf in ev.get("fields", []):
                                _collect_nested_ctors(vf.get("ty", ""))

                for pty in (entry.get("params") or []):
                    _collect_nested_ctors(pty)

                # Extract minimal reachable slice for this function (no unrelated broken helpers).
                try:
                    sub_ir = _slice_ir_for_target(ir, tkey, is_method, extra_methods=extra_ctor_ms)
                    sub_low = lower_rust_ir_to_blood(sub_ir, allow_enums=True)
                except Exception as exc:
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "internal_error",
                        "reason": _normalize_error(f"internal converter error ({type(exc).__name__}): {exc}"),
                    })
                    continue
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
                    ir_consts = extract_ir_constants(sub_ir)
                    ir_str_consts = extract_ir_str_constants(sub_ir)
                    ir_bytes_consts = extract_ir_bytes_constants(sub_ir)
                    ir_shift_widths = extract_ir_shift_widths(sub_ir)
                    inputs, case_meta = generate_inputs_with_meta(
                        sub_entry["params"], ir_structs, ir_enums,
                        MIN_NONFINITE_CASES, 42, -100, 100,
                        constants=ir_consts,
                        str_constants=ir_str_consts,
                        bytes_constants=ir_bytes_consts,
                        struct_ctors=all_value_ctors,
                        shift_widths=ir_shift_widths,
                    )
                    fn_oracle_path = tkey if is_method else sub_entry.get("path", tkey)
                    oracle_params = sub_entry.get("orig_params") or sub_entry["params"]
                    mut_ref_params = sub_entry.get("mut_ref_params")
                    recorded: list[PortCase] | None = None
                    oracle_key = ""
                    if use_cache and eval_cache_dir is not None and src_key:
                        oh = hashlib.sha256(json.dumps({
                            "src": src_key, "tc": PINNED_TOOLCHAIN, "img": img_id,
                            "cname": cname, "fn": fn_oracle_path,
                            "params": oracle_params, "res": sub_entry["result"], "inputs": inputs,
                            "mut_ref_params": mut_ref_params,
                        }, sort_keys=True).encode("utf-8")).hexdigest()[:24]
                        oracle_key = oh
                        cached_rec = _read_json_cache(eval_cache_dir / "oracle" / f"{oracle_key}.json", oracle_key)
                        if isinstance(cached_rec, list):
                            recorded = [PortCase(args=c["args"], expected=c["expected"]) for c in cached_rec]
                    if recorded is None:
                        _is_bin_target = (ctype == "bin") or (not has_lib)
                        _is_priv_fn = not bool(entry.get("public"))
                        recorded = _record_crate_oracle_cases(
                            crate_copy, manifest_copy, vendor_dir, cname, fn_oracle_path,
                            oracle_params, sub_entry["result"], inputs, ir_structs, ir_enums,
                            ir_methods=ir.get("methods", []),
                            ir_functions=ir.get("functions", []),
                            image=image,
                            mut_ref_params=mut_ref_params,
                            force_in_crate=_is_priv_fn or _is_bin_target,
                            target_kind="bin" if _is_bin_target else "lib",
                            target_bin=cname if _is_bin_target else "",
                            is_private=_is_priv_fn,
                        )
                        if use_cache and eval_cache_dir is not None and oracle_key:
                            _write_json_cache(
                                eval_cache_dir / "oracle" / f"{oracle_key}.json",
                                oracle_key,
                                [{"args": c.args, "expected": c.expected} for c in recorded],
                            )
                    ok_blood: bool | None = None
                    diag = ""
                    blood_key = ""
                    if use_cache and eval_cache_dir is not None and img_id:
                        bh = hashlib.sha256(json.dumps({
                            "img": img_id,
                            "code": sub_low["blood_code"],
                            "sym": sub_entry["symbol"],
                            "params": sub_entry["params"],
                            "res": sub_entry["result"],
                            "cases": [{"args": c.args, "expected": c.expected} for c in recorded],
                            "mut_ref_params": mut_ref_params,
                        }, sort_keys=True).encode("utf-8")).hexdigest()[:24]
                        blood_key = bh
                        cached_blood = _read_json_cache(eval_cache_dir / "blood" / f"{blood_key}.json", blood_key)
                        if isinstance(cached_blood, dict) and "ok" in cached_blood:
                            ok_blood = bool(cached_blood["ok"])
                            diag = str(cached_blood.get("diag", ""))
                    if ok_blood is None:
                        item_idx = len(items)
                        items.append({})
                        pending_blood.append((item_idx, pkg_dir, sub_entry, recorded, mut_ref_params, blood_key, case_meta, tkey, cname, sub_low))
                        continue
                    if ok_blood:
                        is_exhaustive = bool(case_meta.get("exhaustive"))
                        if is_exhaustive:
                            v_item: dict[str, Any] = {
                                "crate": crate_label,
                                "file": cname,
                                "name": tkey,
                                "status": "verified",
                                "coverage_kind": "exhaustive",
                                "cases_passed": len(recorded),
                            }
                            if include_blood_code:
                                v_item["symbol"] = sub_entry["symbol"]
                                v_item["blood_code"] = sub_low["blood_code"]
                            items.append(v_item)
                        elif len(recorded) >= MIN_NONFINITE_CASES:
                            v_item = {
                                "crate": crate_label,
                                "file": cname,
                                "name": tkey,
                                "status": "verified",
                                "coverage_kind": "sampled",
                                "cases_passed": len(recorded),
                            }
                            if include_blood_code:
                                v_item["symbol"] = sub_entry["symbol"]
                                v_item["blood_code"] = sub_low["blood_code"]
                            items.append(v_item)
                        else:
                            items.append({
                                "crate": crate_label,
                                "file": cname,
                                "name": tkey,
                                "status": "tested, limited",
                                "coverage_kind": "limited",
                                "cases_passed": len(recorded),
                                "reason": f"only {len(recorded)} valid cases generated (minimum {MIN_NONFINITE_CASES} required for non-finite domain)",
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
                    msg = str(exc)
                    cat = "harness_blocker" if _is_harness_blocker_reason(msg) else "unsupported_feature"
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": cat,
                        "reason": _normalize_error(msg),
                    })
                except Exception as exc:
                    items.append({
                        "crate": crate_label,
                        "file": cname,
                        "name": tkey,
                        "status": "blocked",
                        "category": "internal_error",
                        "reason": _normalize_error(f"internal converter error ({type(exc).__name__}): {exc}"),
                    })

            if pending_blood:
                def _run_blood_job(job: tuple[int, Path, dict[str, Any], list[PortCase], Any, str, dict[str, Any], str, str, dict[str, Any]]) -> tuple[int, bool, str, dict[str, Any], dict[str, Any], list[PortCase], str, str, dict[str, Any], str]:
                    item_idx, pkg_dir, se, rec, mrp, bkey, cm, tk, cn, sl = job
                    ok_b, dg = _verify_blood_package(
                        pkg_dir, se["symbol"], se["params"], se["result"], rec,
                        image=image, mut_ref_params=mrp,
                    )
                    if use_cache and eval_cache_dir is not None and bkey:
                        _write_json_cache(
                            eval_cache_dir / "blood" / f"{bkey}.json",
                            bkey,
                            {"ok": ok_b, "diag": dg},
                        )
                    return item_idx, ok_b, dg, se, cm, rec, tk, cn, sl, bkey

                workers = min(4, len(pending_blood))
                if workers <= 1:
                    blood_results = [_run_blood_job(j) for j in pending_blood]
                else:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        blood_results = list(pool.map(_run_blood_job, pending_blood))
                for item_idx, ok_b, dg, se, cm, rec, tk, cn, sl, _bkey in blood_results:
                    if ok_b:
                        is_exh = bool(cm.get("exhaustive"))
                        if is_exh:
                            v_item = {
                                "crate": crate_label,
                                "file": cn,
                                "name": tk,
                                "status": "verified",
                                "coverage_kind": "exhaustive",
                                "cases_passed": len(rec),
                            }
                            if include_blood_code:
                                v_item["symbol"] = se["symbol"]
                                v_item["blood_code"] = sl["blood_code"]
                            items[item_idx] = v_item
                        elif len(rec) >= MIN_NONFINITE_CASES:
                            v_item = {
                                "crate": crate_label,
                                "file": cn,
                                "name": tk,
                                "status": "verified",
                                "coverage_kind": "sampled",
                                "cases_passed": len(rec),
                            }
                            if include_blood_code:
                                v_item["symbol"] = se["symbol"]
                                v_item["blood_code"] = sl["blood_code"]
                            items[item_idx] = v_item
                        else:
                            items[item_idx] = {
                                "crate": crate_label,
                                "file": cn,
                                "name": tk,
                                "status": "tested, limited",
                                "coverage_kind": "limited",
                                "cases_passed": len(rec),
                                "reason": f"only {len(rec)} valid cases generated (minimum {MIN_NONFINITE_CASES} required for non-finite domain)",
                            }
                    else:
                        items[item_idx] = {
                            "crate": crate_label,
                            "file": cn,
                            "name": tk,
                            "status": "blocked",
                            "category": "unsupported_feature",
                            "reason": _normalize_error(f"blood verification failed: {dg}"),
                        }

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
        exhaustive = sum(1 for it in items if it["status"] == "verified" and it.get("coverage_kind") == "exhaustive")
        limited = sum(1 for it in items if it["status"] == "tested, limited")
        out = {
            "crate": crate_label,
            "verified": verified,
            "exhaustive": exhaustive,
            "limited": limited,
            "total": total,
            "test_fns": counts["test_fns"],
            "items": items,
        }
        if toolchain_note:
            out["toolchain_note"] = toolchain_note
        if ir_errors:
            out["ir_errors"] = ir_errors[:10]
        if use_cache and eval_cache_dir is not None and full_key:
            _write_json_cache(eval_cache_dir / cache_sub / f"{full_key}.json", full_key, out)
        return out


def verify_mut_method_sequences(
    manifest_dir: Path,
    crate_name: str,
    struct_name: str,
    blood_code: str,
    ir_structs: dict[str, Any],
    ir_enums: dict[str, Any],
    sequences: list[dict[str, Any]],
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> tuple[bool, str]:
    """Compare multi-step `&mut self` call sequences in Rust (in-crate) vs Blood.

    Each sequence dict has:
      - "ctor": (ctor_name, args, arg_types)
      - "steps": [(meth_name, args, arg_types, ret_ty, is_mut_self), ...]

    Values are built ONLY via the declared public constructor, and every return
    value plus every field of `self` (including private fields) is compared
    after every `&mut self` step.
    """
    st = ir_structs.get(struct_name)
    if not st:
        return False, f"unknown struct {struct_name}"
    sfields = st.get("fields", [])
    is_tup = bool(st.get("is_tuple"))
    spath = st.get("path") or struct_name
    scalar_tys = {"i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "usize", "isize", "bool", "f64", "str", "String", "&str"}

    with TemporaryDirectory(prefix="tf-seq-") as tmp:
        work = Path(tmp)
        crate_copy = work / "crate"
        _copy_crate_disposable(manifest_dir.resolve(), crate_copy)
        lib_rs = _find_lib_rs_path(crate_copy)
        if lib_rs is None:
            return False, f"cannot find lib.rs in {manifest_dir}"
        orig_lib = lib_rs.read_text(encoding="utf-8")
        # Build Rust in-crate test driver
        rlines = [
            "#[cfg(test)]",
            "mod _tf_seq_mod {",
            "    #[allow(unused_imports)]",
            "    use super::*;",
            "    #[test]",
            "    fn _tf_seq_run() {",
            '        println!("__TF_SEQ_BEGIN__");',
        ]
        for si, seq in enumerate(sequences):
            cname, cargs, ctys = seq["ctor"]
            clits = [_crate_rust_literal(a, t, crate_name, ir_structs, ir_enums, root_prefix="crate") for a, t in zip(cargs, ctys)]
            rlines.append(f"        {{")
            rlines.append(f"            let mut _s = crate::{spath}::{cname}({', '.join(clits)});")
            for fi, f in enumerate(sfields):
                acc = f"_s.{fi}" if is_tup else f"_s.{f['name']}"
                fmt = "{:?}" if f["ty"] in ("bool", "str", "String") else "{}"
                rlines.append(f'            println!("{fmt}", {acc});')
            for stp_i, (mname, margs, mtys, rty, _is_mut) in enumerate(seq["steps"]):
                mlits = [_crate_rust_literal(a, t, crate_name, ir_structs, ir_enums, root_prefix="crate") for a, t in zip(margs, mtys)]
                rlines.append(f"            let _r{stp_i} = _s.{mname}({', '.join(mlits)});")
                if rty != "()":
                    fmt = "{:?}" if rty in ("bool", "str", "String") else "{}"
                    rlines.append(f'            println!("{fmt}", _r{stp_i});')
                if _is_mut:
                    for fi, f in enumerate(sfields):
                        acc = f"_s.{fi}" if is_tup else f"_s.{f['name']}"
                        fmt = "{:?}" if f["ty"] in ("bool", "str", "String") else "{}"
                        rlines.append(f'            println!("{fmt}", {acc});')
            rlines.append("        }")
        rlines.extend([
            '        println!("__TF_SEQ_END__");',
            "    }",
            "}",
        ])
        try:
            lib_rs.write_text(orig_lib + "\n\n" + "\n".join(rlines) + "\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                    "-v", f"{crate_copy.resolve()}:/crate",
                    "-w", "/crate",
                    image, "sh", "-c",
                    "cargo test --offline --lib _tf_seq_mod::_tf_seq_run -- --exact --nocapture",
                ],
                capture_output=True, text=True, timeout=120,
            )
        finally:
            lib_rs.write_text(orig_lib, encoding="utf-8")
        if proc.returncode != 0:
            return False, f"Rust sequence oracle failed: {_first_error_line(proc.stderr + proc.stdout)}"
        all_lines = [ln.rstrip("\r\n") for ln in proc.stdout.splitlines()]
        try:
            bi = all_lines.index("__TF_SEQ_BEGIN__") + 1
            ei = all_lines.index("__TF_SEQ_END__", bi)
            vals = [ln for ln in all_lines[bi:ei] if ln.strip() != ""]
        except ValueError:
            return False, "Rust sequence oracle missing sentinel markers"

        def _parse_scalar(s: str, ty: str) -> Any:
            if ty == "bool":
                return s.strip() == "true"
            if ty == "f64":
                return float(s.strip())
            if ty in ("str", "String", "&str"):
                return _parse_rust_debug_str(s.strip())
            return int(s.strip())

        def _blood_field_assert(expr: str, raw_val: str, ty: str) -> str:
            if ty not in scalar_tys:
                raise Problem(f"unsupported sequence field type {ty}")
            pv = _parse_scalar(raw_val, ty)
            return f"assert {expr} == {_blood_literal(pv, ty)}"

        # Build Blood test asserting initial state, every step return value, and every mutated field!
        pos = 0
        tblocks: list[str] = []
        for si, seq in enumerate(sequences):
            cname, cargs, ctys = seq["ctor"]
            clits = [_blood_literal(a, t) for a, t in zip(cargs, ctys)]
            blines = [f"    let _s = {struct_name}.{cname}({', '.join(clits)})"]
            for f in sfields:
                blines.append("    " + _blood_field_assert(f"_s.{f['name']}", vals[pos], f["ty"]))
                pos += 1
            for stp_i, (mname, margs, mtys, rty, is_mut) in enumerate(seq["steps"]):
                mlits = [_blood_literal(a, t) for a, t in zip(margs, mtys)]
                recv = "mut _s" if is_mut else "_s"
                call = f"{struct_name}.{mname}({', '.join([recv] + mlits)})"
                if rty == "()":
                    blines.append(f"    {call}")
                else:
                    blines.append(f"    let _r{stp_i} = {call}")
                    blines.append("    " + _blood_field_assert(f"_r{stp_i}", vals[pos], rty))
                    pos += 1
                if is_mut:
                    for f in sfields:
                        blines.append("    " + _blood_field_assert(f"_s.{f['name']}", vals[pos], f["ty"]))
                        pos += 1
            tblocks.append(f'test "seq_{si}" {{\n' + "\n".join(blines) + "\n}")

        bpkg = work / "bpkg"
        mkdir(bpkg)
        atomic(bpkg / "package.blood", b'Package {\n    name: "seq"\n    version: "0.1.0"\n}\n')
        atomic(bpkg / "seq.blood", (blood_code + "\n\n" + "\n\n".join(tblocks) + "\n").encode("utf-8"))
        bproc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{bpkg.resolve()}:/pkg", "-w", "/pkg",
                image, "sh", "-c", "blood check && blood test",
            ],
            capture_output=True, text=True, timeout=60,
        )
        if bproc.returncode != 0:
            return False, (bproc.stdout + "\n" + bproc.stderr).strip()[-1000:]
        return True, ""


def _is_harness_blocker_reason(reason: str) -> bool:
    low = reason.lower()
    if "error[e0133]" in low or "is unsafe and requires unsafe" in low:
        return False
    return any(
        needle in low
        for needle in (
            "unsupported parameter type for automatic case generation",
            "unsupported nested return type for oracle comparison",
            "unsupported inner return type for oracle comparison",
            "unsupported empty struct return type for oracle comparison",
            "unsupported enum variant kind",
            "has private field",
            "has private constructor",
            "no public getter",
            "no public constructor",
            "crate oracle failed",
            "truncated oracle output",
            "cannot parse oracle output",
            "unsupported rust literal type",
        )
    )


def group_blocked_errors(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group blocked items by category (project_loading, harness_blocker, unsupported_feature) and first real error."""
    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for it in items:
        if it["status"] in ("verified", "tested, limited"):
            continue
        cat = it.get("category", "unsupported_feature")
        reason = str(it.get("reason") or "").strip()
        if not reason or reason == "None":
            reason = "unknown error"
        buckets[(cat, reason)].append(f"{it['crate']}::{it['file']}::{it['name']}")

    out: dict[str, list[dict[str, Any]]] = {
        "project_loading": [],
        "harness_blocker": [],
        "unsupported_feature": [],
    }
    for (cat, reason), examples in sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0][1])):
        out.setdefault(cat, []).append({
            "error": reason,
            "count": len(examples),
            "examples": examples[:3],
        })
    return out


def _resolve_crate_dir(crate_path: Path) -> Path:
    p = crate_path.resolve()
    if not p.exists():
        raise Problem(f"crate path not found: {crate_path}")
    if p.is_file():
        if p.name == "Cargo.toml":
            return p.parent
        raise Problem(f"expected a Cargo crate directory or Cargo.toml, got file: {crate_path}")
    return p


def _split_top_level_blood_blocks(code: str) -> list[str]:
    blocks: list[str] = []
    cur: list[str] = []
    depth = 0
    for line in code.splitlines():
        if not line.strip() and depth == 0:
            if cur:
                blocks.append("\n".join(cur).strip())
                cur = []
            continue
        cur.append(line)
        depth += line.count("{") - line.count("}")
        if depth < 0:
            depth = 0
    if cur:
        blocks.append("\n".join(cur).strip())
    return [b for b in blocks if b]


def _run_blood_check_pkg(pkg_dir: Path, blood_file: Path, *, image: str = DEFAULT_SANDBOX_IMAGE) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{pkg_dir.resolve()}:/work",
                "-w", "/work",
                image, "sh", "-c",
                f"blood check {blood_file.name}",
            ],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Docker sandbox unavailable: {exc}"
    return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr).strip()


def _check_docker_preflight(image: str = DEFAULT_SANDBOX_IMAGE) -> None:
    """Fail early with actionable Windows/Docker guidance if Docker or sandbox image is unavailable."""
    try:
        info = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True, text=True, timeout=15,
        )
    except FileNotFoundError as exc:
        raise Problem(
            "Docker CLI not found on PATH. Install Docker Desktop (or Docker Engine), "
            "verify 'docker info' succeeds, then re-run."
        ) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem(f"Failed to contact Docker: {exc}. Confirm 'docker info' works and re-run.") from exc
    if info.returncode != 0:
        hint = (
            "On Windows, start Docker Desktop and wait until 'docker info' succeeds, then re-run."
            if os.name == "nt"
            else "Start the Docker daemon and confirm 'docker info' succeeds, then re-run."
        )
        detail = (info.stderr or info.stdout).strip().splitlines()[0] if (info.stderr or info.stdout).strip() else "daemon unreachable"
        raise Problem(f"Docker daemon is not running ({detail}). {hint}")
    img = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image],
        capture_output=True, text=True, timeout=15,
    )
    if img.returncode != 0:
        raise Problem(
            f"Docker sandbox image '{image}' is not available locally. "
            f"Build it from the repo root with: docker build -f docker/Dockerfile.sandbox -t {image} ."
        )


def _evaluate_crate_dir(
    crate_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
    eval_cache_dir: Path | None = None,
    use_cache: bool = True,
    partial_dir: Path | None = None,
    resume: bool = False,
    include_blood_code: bool = False,
    include_private: bool = False,
    include_bins: bool = False,
    progress: bool = False,
) -> dict[str, Any]:
    import sys as _sys
    import time as _time
    cargo_roots = find_cargo_roots(crate_dir)
    if not cargo_roots:
        raise Problem(f"no Cargo.toml found under {crate_dir}")
    _check_docker_preflight(image)
    crate_label = crate_dir.name
    all_items: list[dict[str, Any]] = []
    verified = 0
    exhaustive = 0
    limited = 0
    total = 0
    test_fns = 0
    toolchain_notes: list[str] = []
    ir_errors: list[str] = []
    n_roots = len(cargo_roots)
    for idx, croot in enumerate(cargo_roots, 1):
        t0 = _time.monotonic()
        sub_label = crate_label if n_roots == 1 else f"{crate_label}/{croot.relative_to(crate_dir).as_posix()}"
        key = eval_cache_key(sub_label, croot, image) + (":code" if include_blood_code else "") + (":priv" if include_private else "") + (":bin" if include_bins else "")
        pfile = None
        if partial_dir is not None:
            slug = hashlib.sha256(sub_label.encode("utf-8")).hexdigest()[:12]
            safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in sub_label)[:40]
            pfile = partial_dir / f"{safe}_{slug}.json"
        res = None
        resumed = False
        if resume and pfile is not None:
            res = _read_json_cache(pfile, key)
            resumed = res is not None
        if res is None:
            if progress:
                print(f"[{idx}/{n_roots}] Analyzing {sub_label}...", file=_sys.stderr, flush=True)
            res = evaluate_cargo_root(
                sub_label, croot, image=image,
                vendor_cache_dir=vendor_cache_dir,
                eval_cache_dir=eval_cache_dir,
                use_cache=use_cache,
                include_blood_code=include_blood_code,
                include_private=include_private,
                include_bins=include_bins,
            )
            if pfile is not None:
                _write_json_cache(pfile, key, res)
        if progress:
            tag = " (resumed)" if resumed else f" ({_time.monotonic() - t0:.1f}s)"
            print(
                f"[{idx}/{n_roots}] {sub_label}: {res['verified']}/{res['total']} verified "
                f"({res.get('exhaustive', 0)} exhaustive){tag}",
                file=_sys.stderr, flush=True,
            )
        verified += res["verified"]
        exhaustive += res.get("exhaustive", 0)
        limited += res.get("limited", 0)
        total += res["total"]
        test_fns += res["test_fns"]
        all_items.extend(res["items"])
        if res.get("toolchain_note"):
            toolchain_notes.append(f"{sub_label}: {res['toolchain_note']}")
        for err in res.get("ir_errors", []):
            ir_errors.append(f"{sub_label}: {err}")
    return {
        "crate": crate_label,
        "source": str(crate_dir),
        "verified": verified,
        "exhaustive": exhaustive,
        "limited": limited,
        "blocked": total - verified - limited,
        "total": total,
        "test_fns": test_fns,
        "toolchain_notes": toolchain_notes,
        "ir_errors": ir_errors,
        "items": all_items,
        "grouped_errors": group_blocked_errors(all_items),
    }


def analyze_crate(
    crate_path: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
    eval_cache_dir: Path | None = None,
    use_cache: bool = True,
    partial_dir: Path | None = None,
    resume: bool = False,
    progress: bool = False,
) -> dict[str, Any]:
    """Analyze a Rust crate/workspace: report convertible/verified functions and blocked reasons."""
    crate_dir = _resolve_crate_dir(crate_path)
    return _evaluate_crate_dir(
        crate_dir,
        image=image,
        vendor_cache_dir=vendor_cache_dir if vendor_cache_dir is not None else default_vendor_cache_dir(),
        eval_cache_dir=eval_cache_dir if eval_cache_dir is not None else default_eval_cache_dir(),
        use_cache=use_cache,
        partial_dir=partial_dir,
        resume=resume,
        include_blood_code=False,
        progress=progress,
    )


def port_crate(
    crate_path: Path,
    out_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    vendor_cache_dir: Path | None = None,
    eval_cache_dir: Path | None = None,
    use_cache: bool = True,
    partial_dir: Path | None = None,
    resume: bool = False,
    progress: bool = False,
) -> dict[str, Any]:
    """Port verified functions from a Rust crate into one buildable Blood package + report.json."""
    crate_dir = _resolve_crate_dir(crate_path)
    out_dir = out_dir.resolve()
    mkdir(out_dir)
    if partial_dir is None:
        partial_dir = out_dir / ".partial"

    ev = _evaluate_crate_dir(
        crate_dir,
        image=image,
        vendor_cache_dir=vendor_cache_dir if vendor_cache_dir is not None else default_vendor_cache_dir(),
        eval_cache_dir=eval_cache_dir if eval_cache_dir is not None else default_eval_cache_dir(),
        use_cache=use_cache,
        partial_dir=partial_dir,
        resume=resume,
        include_blood_code=True,
        progress=progress,
    )

    pkg_name = re.sub(r"[^a-z0-9_]", "_", crate_dir.name.lower()).strip("_") or "ported_crate"
    seen_blocks: set[str] = set()
    ordered_blocks: list[str] = []
    verified_entries: list[dict[str, Any]] = []
    report_items: list[dict[str, Any]] = []

    for it in ev["items"]:
        clean_item = {k: v for k, v in it.items() if k not in ("blood_code",)}
        report_items.append(clean_item)
        if it["status"] == "verified" and it.get("blood_code"):
            verified_entries.append(clean_item)
            for blk in _split_top_level_blood_blocks(it["blood_code"]):
                if blk not in seen_blocks:
                    seen_blocks.add(blk)
                    ordered_blocks.append(blk)

    blood_src = "\n\n".join(ordered_blocks) + ("\n" if ordered_blocks else "// No verified functions.\n")
    pkg_manifest = out_dir / "package.blood"
    blood_file = out_dir / f"{pkg_name}.blood"
    atomic(pkg_manifest, f'Package {{\n    name: "{pkg_name}"\n    version: "0.1.0"\n}}\n'.encode("utf-8"))
    atomic(blood_file, blood_src.encode("utf-8"))

    check_ok = True
    check_diag = ""
    if ordered_blocks:
        check_ok, check_diag = _run_blood_check_pkg(out_dir, blood_file, image=image)

    report = {
        "crate": ev["crate"],
        "source": ev["source"],
        "out_dir": str(out_dir),
        "package_blood": str(pkg_manifest),
        "blood_file": str(blood_file),
        "blood_check_ok": check_ok,
        "blood_check_diag": check_diag,
        "verified": ev["verified"],
        "exhaustive": ev["exhaustive"],
        "limited": ev["limited"],
        "blocked": ev["blocked"],
        "total": ev["total"],
        "test_fns": ev["test_fns"],
        "verified_functions": [
            f"{it['file']}::{it['name']} ({it.get('cases_passed', 0)} cases, {it.get('coverage_kind', 'sampled')})"
            for it in verified_entries
        ],
        "grouped_errors": ev["grouped_errors"],
        "items": report_items,
    }
    report_path = out_dir / "report.json"
    atomic(report_path, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    report["report_path"] = str(report_path)
    return report
