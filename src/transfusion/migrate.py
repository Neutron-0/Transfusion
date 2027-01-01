"""Deterministic, non-AI hybrid Rust-to-Blood migration (`transfusion migrate`).

Architecture:
- Gate 1: Generates a Blood executable whose `main()` calls the original Rust
  program compiled as a C ABI static library (`libtf_orig_wrap.a`). Never edits
  the source crate.
- Gate 2+: On a disposable copy, replaces every translator-verified function
  whose signature safely crosses the C ABI boundary with a Blood `@export`
  implementation compiled into `libtf_native.a` (`--rt-prefix tfb`), checking
  `tfb_last_trap_code()` on every call so Blood traps surface as Rust panics.
- Reports honest native / bridged / blocked counts for both functions and lines.
  Bridged code is NEVER counted as converted.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from .core import Problem, atomic, mkdir
from .crate_port import (
    PINNED_TOOLCHAIN,
    _copy_crate_disposable,
    _evaluate_crate_dir,
    _first_error_line,
    _resolve_crate_dir,
    _split_top_level_blood_blocks,
    _vendor_cache_key,
    default_eval_cache_dir,
    default_vendor_cache_dir,
)
from .port import DEFAULT_SANDBOX_IMAGE

# Safe C ABI scalar types (Rust name -> (Blood type, C/Rust extern type)).
_SCALAR_MAP: dict[str, tuple[str, str]] = {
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

_UNIT_TYPES = {"()", ""}


def _hash_source_tree(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in ("target", ".git", "node_modules", "vendor") for part in rel.parts):
            continue
        h.update(rel.as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _sanitize_pkg_name(name: str) -> str:
    s = re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_")
    if not s or s[0].isdigit():
        s = "tf_" + s
    return s


def _docker_path(p: Path) -> str:
    return str(p.resolve())


def _parse_cargo_info(crate_dir: Path) -> dict[str, Any]:
    txt = (crate_dir / "Cargo.toml").read_text(encoding="utf-8", errors="replace")
    pkg_name = crate_dir.name
    edition = "2021"
    in_pkg = False
    in_deps = False
    deps: list[str] = []
    for raw in txt.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_pkg = line == "[package]"
            in_deps = (
                line in ("[dependencies]", "[target.'cfg(unix)'.dependencies]")
                or (line.startswith("[dependencies.") and not line.startswith("[dev-dependencies"))
            )
            continue
        if in_pkg:
            m = re.match(r'^name\s*=\s*"([^"]+)"', line)
            if m:
                pkg_name = m.group(1)
            m = re.match(r'^edition\s*=\s*"([^"]+)"', line)
            if m:
                edition = m.group(1)
        elif in_deps and "=" in line:
            deps.append(line.split("=", 1)[0].strip())
    has_lib = (crate_dir / "src" / "lib.rs").is_file()
    has_main = (crate_dir / "src" / "main.rs").is_file()
    return {
        "name": pkg_name,
        "lib_name": pkg_name.replace("-", "_"),
        "edition": edition,
        "deps": deps,
        "has_lib": has_lib,
        "has_main": has_main,
        "raw_toml": txt,
    }


def _count_source_lines(crate_dir: Path) -> int:
    total = 0
    src_dir = crate_dir / "src"
    if not src_dir.is_dir():
        return 0
    for p in src_dir.rglob("*.rs"):
        if any(part in ("target", ".git", "vendor") for part in p.parts):
            continue
        total += sum(1 for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
    return total


def _find_matching_brace(text: str, open_idx: int) -> int:
    """Return index of '}' matching '{' at open_idx, skipping strings and comments."""
    n = len(text)
    depth = 0
    i = open_idx
    while i < n:
        ch = text[i]
        # Line comment
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            i = n if j == -1 else j + 1
            continue
        # Block comment (nested)
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            cd = 1
            while i < n and cd > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    cd += 1
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    cd -= 1
                    i += 2
                else:
                    i += 1
            continue
        # Raw string r#"..."#
        if ch in ("r", "b") and i + 1 < n:
            k = i + 1
            if ch == "b" and k < n and text[k] == "r":
                k += 1
            if ch == "r" or (ch == "b" and k > i + 1):
                hashes = 0
                while k < n and text[k] == "#":
                    hashes += 1
                    k += 1
                if k < n and text[k] == '"':
                    end_pat = '"' + "#" * hashes
                    j = text.find(end_pat, k + 1)
                    i = n if j == -1 else j + len(end_pat)
                    continue
        # Normal string literal
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        # Char literal (avoid lifetimes like 'a)
        if ch == "'":
            if i + 2 < n and text[i + 1] == "\\":
                j = text.find("'", i + 3)
                if j != -1 and j - i <= 12:
                    i = j + 1
                    continue
            elif i + 2 < n and text[i + 2] == "'":
                i += 3
                continue
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _strip_test_mod_region(text: str) -> list[tuple[int, int]]:
    """Return character ranges belonging to `#[cfg(test)] mod ... { ... }` blocks."""
    ranges: list[tuple[int, int]] = []
    for m in re.finditer(r"#\[cfg\(test\)\]\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+\w+\s*\{", text):
        open_idx = m.end() - 1
        close_idx = _find_matching_brace(text, open_idx)
        if close_idx != -1:
            ranges.append((m.start(), close_idx + 1))
    return ranges


def _find_free_fn_span(text: str, fn_name: str) -> tuple[int, int, str, str] | None:
    """Find a unique non-test `fn <fn_name>(<params>) [-> <ret>] { <body> }` span.

    Returns (body_open_idx, body_close_idx, params_str, ret_str) or None if
    missing or ambiguous.
    """
    test_ranges = _strip_test_mod_region(text)
    pat = re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?fn\s+"
        + re.escape(fn_name)
        + r"\s*\((?P<params>[^)]*)\)\s*(?:->\s*(?P<ret>[^{;]+?))?\s*\{"
    )
    matches = []
    for m in pat.finditer(text):
        pos = m.start()
        if any(a <= pos < b for a, b in test_ranges):
            continue
        open_idx = m.end() - 1
        close_idx = _find_matching_brace(text, open_idx)
        if close_idx == -1:
            continue
        matches.append((open_idx, close_idx, m.group("params").strip(), (m.group("ret") or "").strip()))
    if len(matches) != 1:
        return None
    return matches[0]


def _parse_rust_params(params_str: str) -> list[tuple[str, str]] | None:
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


def _c_abi_param_info(rust_ty: str) -> dict[str, str] | None:
    """Map a Rust parameter type to C ABI bridge info, or None if not safe in v1."""
    t = re.sub(r"\s+", " ", rust_ty.strip())
    if t in _SCALAR_MAP:
        b_ty, c_ty = _SCALAR_MAP[t]
        return {"kind": "scalar", "rust_ty": t, "blood_ty": b_ty, "c_ty": c_ty}
    if t in ("&str", "&'static str"):
        return {"kind": "str", "rust_ty": t, "blood_ty": "[u8]", "c_ty": "*const u8, usize"}
    if t in ("&[u8]", "&'static [u8]"):
        return {"kind": "bytes", "rust_ty": t, "blood_ty": "[u8]", "c_ty": "*const u8, usize"}
    return None


def _c_abi_ret_info(rust_ty: str) -> dict[str, str] | None:
    """Map a Rust return type to C ABI bridge info, or None if not safe in v1."""
    t = re.sub(r"\s+", " ", rust_ty.strip())
    if t in _UNIT_TYPES:
        return {"kind": "unit", "rust_ty": "()", "blood_ty": "", "c_ty": "()"}
    if t in _SCALAR_MAP:
        b_ty, c_ty = _SCALAR_MAP[t]
        return {"kind": "scalar", "rust_ty": t, "blood_ty": b_ty, "c_ty": c_ty}
    return None


def _blood_sig_matches(blood_code: str, fn_name: str, expected_params: int) -> tuple[str, list[str], str] | None:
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


def _build_export_wrapper(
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
    for idx, ((pname, pinfo), b_orig_ty) in enumerate(zip(params, blood_ptypes)):
        arg_name = f"_p{idx}"
        if pinfo["kind"] == "scalar":
            sig_parts.append(f"{arg_name}: {pinfo['blood_ty']}")
            rt = pinfo["rust_ty"]
            if rt == "bool" and b_orig_ty == "bool":
                call_args.append(f"({arg_name} != 0)")
            elif rt == "char" and b_orig_ty == "char":
                # Blood char from u32 requires validation; skip unless int/u32.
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
                pre_stmts.append(f"    let _s{idx} = std.bytes.validate_utf8({arg_name}).to_str()")
                # validate_utf8 returns Result; only wrap directly when blood fn takes [u8] or safe str.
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


def _build_rust_extern_decl(sym: str, params: list[tuple[str, dict[str, str]]], ret_info: dict[str, str]) -> str:
    ps = []
    for idx, (_pname, pinfo) in enumerate(params):
        if pinfo["kind"] == "scalar":
            ps.append(f"_p{idx}: {pinfo['c_ty']}")
        else:
            ps.append(f"_p{idx}_ptr: *const u8, _p{idx}_len: usize")
    ret_s = "" if ret_info["kind"] == "unit" else f" -> {ret_info['c_ty']}"
    return f"    fn {sym}({', '.join(ps)}){ret_s};"


def _build_rust_call_body(sym: str, params: list[tuple[str, dict[str, str]]], ret_info: dict[str, str]) -> str:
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
        elif pinfo["kind"] == "str":
            args.append(f"{pname}.as_ptr(), {pname}.len()")
        elif pinfo["kind"] == "bytes":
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
            conv = "char::from_u32(_r).expect(\"invalid char from Blood\")"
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


_TF_MAIN_WRAPPER = r"""
#[no_mangle]
pub extern "C" fn tf_run_main() -> i32 {
    trait _TfExitStatus { fn _tf_code(self) -> i32; }
    impl _TfExitStatus for () { fn _tf_code(self) -> i32 { 0 } }
    impl<E: std::fmt::Debug> _TfExitStatus for std::result::Result<(), E> {
        fn _tf_code(self) -> i32 {
            match self {
                Ok(()) => 0,
                Err(e) => {
                    eprintln!("Error: {:?}", e);
                    1
                }
            }
        }
    }
    impl _TfExitStatus for std::process::ExitCode {
        fn _tf_code(self) -> i32 {
            if self == std::process::ExitCode::SUCCESS {
                0
            } else {
                let s = format!("{:?}", self);
                let digits: String = s.chars().filter(|c| c.is_ascii_digit()).collect();
                digits.parse::<i32>().unwrap_or(1)
            }
        }
    }
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        _TfExitStatus::_tf_code(main())
    })) {
        Ok(code) => code,
        Err(_) => 101,
    }
}
"""


def _tf_main_wrapper(edition: str) -> str:
    attr = "#[unsafe(no_mangle)]" if edition == "2024" else "#[no_mangle]"
    return _TF_MAIN_WRAPPER.replace("#[no_mangle]", attr)


def _extern_block_open(edition: str) -> str:
    return 'unsafe extern "C" {' if edition == "2024" else 'extern "C" {'


def _split_free_fn_name(fn_name: str) -> tuple[str | None, str] | None:
    """Split `mod::sub::foo` into (`mod/sub`, `foo`). Returns None for struct methods (`T.m`)."""
    if "." in fn_name:
        return None
    if "::" in fn_name:
        mod_part, short = fn_name.rsplit("::", 1)
        return mod_part.replace("::", "/"), short
    return None, fn_name


def _resolve_rs_file(copy_dir: Path, rel_file: str, fn_name: str) -> Path | None:
    """Resolve `it['file']` and `fn_name` to a concrete `.rs` path inside `copy_dir`."""
    direct = copy_dir / rel_file
    if direct.is_file():
        return direct
    parts = _split_free_fn_name(fn_name)
    if parts is None:
        return None
    mod_rel, short_name = parts
    if mod_rel:
        for cand in (copy_dir / "src" / f"{mod_rel}.rs", copy_dir / "src" / mod_rel / "mod.rs"):
            if cand.is_file():
                txt = cand.read_text(encoding="utf-8", errors="replace")
                if _find_free_fn_span(txt, short_name) is not None:
                    return cand
    # `crate_port` often reports module name (e.g. `semcmp::sub`) instead of `src/lib.rs`.
    src_dir = copy_dir / "src"
    if not src_dir.is_dir():
        return None
    hits = []
    for p in sorted(src_dir.rglob("*.rs")):
        txt = p.read_text(encoding="utf-8", errors="replace")
        if _find_free_fn_span(txt, short_name) is not None:
            hits.append(p)
    return hits[0] if len(hits) == 1 else None


def _write_cargo_toml_as_staticlib(src_toml: str, out_path: Path, entry_rel: str) -> None:
    """Ensure the disposable copy builds as a `staticlib` named `tf_orig_wrap`."""
    # Strip any existing [lib] / [[bin]] section and disable autobins in the disposable copy.
    lines = src_toml.splitlines()
    kept: list[str] = []
    skip = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("["):
            skip = s in ("[lib]", "[[bin]]")
            if s == "[package]":
                kept.append(ln)
                kept.append("autobins = false")
                continue
        if skip or s.startswith("autobins"):
            continue
        kept.append(ln)
    kept.append("")
    kept.append("[lib]")
    kept.append('name = "tf_orig_wrap"')
    kept.append('crate-type = ["staticlib"]')
    kept.append(f'path = "{entry_rel}"')
    atomic(out_path, ("\n".join(kept) + "\n").encode("utf-8"))


def _write_cargo_vendor_config(crate_work: Path, vendor_dir: Path | None) -> None:
    if vendor_dir is None or not vendor_dir.is_dir():
        return
    dst_vendor = crate_work / "tf_vendor"
    if dst_vendor.exists():
        shutil.rmtree(dst_vendor)
    shutil.copytree(vendor_dir, dst_vendor)
    cfg_dir = crate_work / ".cargo"
    mkdir(cfg_dir)
    cfg = (
        "[source.crates-io]\n"
        'replace-with = "vendored-sources"\n\n'
        "[source.vendored-sources]\n"
        'directory = "tf_vendor"\n'
    )
    atomic(cfg_dir / "config.toml", cfg.encode("utf-8"))


def _run_docker_sh(mounts: list[tuple[Path, str, bool]], script: str, *, image: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "run", "--rm", "--network=none", "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}"]
    for host, container, ro in mounts:
        mode = ":ro" if ro else ""
        cmd.extend(["-v", f"{_docker_path(host)}:{container}{mode}"])
    cmd.extend([image, "sh", "-c", script])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _strip_bin_sections(src_toml: str) -> str:
    """Drop [[bin]] sections in the disposable lib copy when wrapping lib+bin crates."""
    lines = src_toml.splitlines()
    kept: list[str] = []
    skip = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("["):
            skip = s == "[[bin]]"
        if not skip:
            kept.append(ln)
    return "\n".join(kept) + "\n"


def _write_lib_bin_wrapper(
    work_root: Path,
    lib_copy: Path,
    info: dict[str, Any],
    extern_decls: list[str],
    main_text: str,
    vendor_dir: Path | None,
) -> Path:
    """Create a disposable `rust_wrap` crate that depends on `lib_copy` and exposes `tf_run_main`."""
    wrap = work_root / "rust_wrap"
    mkdir(wrap / "src")
    # Copy any non-lib source files alongside main.rs so `mod foo;` inside main.rs still works.
    for p in (lib_copy / "src").rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(lib_copy / "src")
        if rel.as_posix() == "lib.rs":
            continue
        dst = wrap / "src" / rel
        mkdir(dst.parent)
        shutil.copy2(p, dst)

    # Extract original [dependencies] section (verbatim) and add path dep on the original lib crate.
    dep_lines: list[str] = []
    in_deps = False
    for raw in info["raw_toml"].splitlines():
        s = raw.strip()
        if s.startswith("["):
            in_deps = s == "[dependencies]"
            continue
        if in_deps and s and not s.startswith("#"):
            dep_lines.append(raw)

    toml_out = [
        "[package]",
        'name = "tf_orig_wrap"',
        'version = "0.1.0"',
        f'edition = "{info["edition"]}"',
        "autobins = false",
        "",
        "[lib]",
        'name = "tf_orig_wrap"',
        'crate-type = ["staticlib"]',
        'path = "src/main.rs"',
        "",
        "[dependencies]",
        f'{info["name"]} = {{ path = "../rust_lib" }}',
        *dep_lines,
        "",
    ]
    atomic(wrap / "Cargo.toml", "\n".join(toml_out).encode("utf-8"))

    # Also ensure lib_copy builds as rlib only (no bin targets colliding with wrapper).
    if (lib_copy / "src" / "main.rs").is_file():
        (lib_copy / "src" / "main.rs").unlink()
    lib_toml = _strip_bin_sections(info["raw_toml"])
    atomic(lib_copy / "Cargo.toml", lib_toml.encode("utf-8"))
    if vendor_dir is not None and vendor_dir.is_dir():
        _write_cargo_vendor_config(wrap, vendor_dir)

    extra = ""
    if extern_decls:
        extra = f"\n{_extern_block_open(info['edition'])}\n    fn tfb_last_trap_code() -> i32;\n" + "\n".join(extern_decls) + "\n}\n"
    atomic(wrap / "src" / "main.rs", (main_text + "\n" + extra + _tf_main_wrapper(info["edition"])).encode("utf-8"))
    return wrap


def migrate_crate(
    crate_path: Path,
    out_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
    offline_vendor: Path | None = None,
    vendor_cache_dir: Path | None = None,
    eval_cache_dir: Path | None = None,
    use_cache: bool = True,
    progress: bool = False,
) -> dict[str, Any]:
    """Build a hybrid Blood+Rust migration project in `out_dir` without editing `crate_path`."""
    crate_dir = _resolve_crate_dir(crate_path)
    out_dir = out_dir.resolve()
    mkdir(out_dir)

    src_hash_before = _hash_source_tree(crate_dir)
    info = _parse_cargo_info(crate_dir)
    pkg_name = _sanitize_pkg_name(info["name"])
    blood_pkg = f"{pkg_name}_blood"
    total_src_lines = _count_source_lines(crate_dir)

    # Resolve offline vendor directory (explicit or cached).
    vcache = vendor_cache_dir if vendor_cache_dir is not None else default_vendor_cache_dir()
    vendor_dir: Path | None = None
    if offline_vendor is not None and offline_vendor.is_dir():
        vendor_dir = offline_vendor.resolve()
    elif info["deps"]:
        cached_v = vcache.resolve() / _vendor_cache_key(crate_dir) / "vendor"
        if cached_v.is_dir():
            vendor_dir = cached_v

    # Step 1: Analyze & verify pure functions via existing deterministic pipeline.
    ev = _evaluate_crate_dir(
        crate_dir,
        image=image,
        vendor_cache_dir=vendor_cache_dir if vendor_cache_dir is not None else default_vendor_cache_dir(),
        eval_cache_dir=eval_cache_dir if eval_cache_dir is not None else default_eval_cache_dir(),
        use_cache=use_cache,
        partial_dir=out_dir / ".partial",
        resume=False,
        include_blood_code=True,
        progress=progress,
    )

    # Prepare disposable work tree inside out_dir (NEVER touch crate_dir).
    work_root = out_dir / "_work"
    if work_root.exists():
        shutil.rmtree(work_root)
    mkdir(work_root)

    rust_copy_dir = work_root / ("rust_lib" if info["has_lib"] and info["has_main"] else "rust_wrap")
    _copy_crate_disposable(crate_dir, rust_copy_dir)
    if vendor_dir is not None:
        _write_cargo_vendor_config(rust_copy_dir, vendor_dir)

    # Step 2: Select verified functions that can safely cross the C ABI boundary.
    seen_blocks: set[str] = set()
    ordered_blocks: list[str] = []
    candidates: list[dict[str, Any]] = []
    bridged_verified: list[dict[str, Any]] = []
    blocked_items = [it for it in ev["items"] if it["status"] != "verified"]

    file_cache: dict[Path, str] = {}
    export_idx = 0

    for it in ev["items"]:
        if it["status"] != "verified" or not it.get("blood_code"):
            continue
        rel_file = it.get("file", "")
        fn_name = it.get("name", "")
        name_parts = _split_free_fn_name(fn_name)
        if name_parts is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
            continue
        _mod_rel, short_name = name_parts
        target_rs = _resolve_rs_file(rust_copy_dir, rel_file, fn_name)
        if target_rs is None or not target_rs.is_file():
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
            continue
        if target_rs not in file_cache:
            file_cache[target_rs] = target_rs.read_text(encoding="utf-8", errors="replace")
        span = _find_free_fn_span(file_cache[target_rs], short_name)
        if span is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
            continue
        open_idx, close_idx, params_str, ret_str = span
        parsed_params = _parse_rust_params(params_str)
        if parsed_params is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "unsupported_param_syntax"})
            continue
        p_infos = []
        p_ok = True
        for pname, pty in parsed_params:
            pi = _c_abi_param_info(pty)
            if pi is None:
                p_ok = False
                bridged_verified.append({"name": fn_name, "file": rel_file, "reason": f"non_c_abi_param:{pty}"})
                break
            p_infos.append((pname, pi))
        if not p_ok:
            continue
        r_info = _c_abi_ret_info(ret_str)
        if r_info is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": f"non_c_abi_ret:{ret_str}"})
            continue
        sig_match = _blood_sig_matches(it["blood_code"], short_name, len(p_infos))
        if sig_match is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "blood_sig_mismatch"})
            continue
        b_fn, b_ptypes, b_ret = sig_match
        export_idx += 1
        sym = f"tf_blood_{export_idx}_{re.sub(r'[^a-z0-9_]', '_', short_name.lower())}"
        wrapper = _build_export_wrapper(sym, b_fn, p_infos, b_ptypes, r_info, b_ret)
        if wrapper is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "blood_abi_wrap_unsupported"})
            continue
        body_lines = max(1, file_cache[target_rs][open_idx:close_idx + 1].count("\n") + 1)
        candidates.append({
            "sym": sym,
            "name": fn_name,
            "short_name": short_name,
            "file": rel_file,
            "target_rs": target_rs,
            "open_idx": open_idx,
            "close_idx": close_idx,
            "body_lines": body_lines,
            "wrapper": wrapper,
            "blood_code": it["blood_code"],
            "extern_decl": _build_rust_extern_decl(sym, p_infos, r_info),
            "call_body": _build_rust_call_body(sym, p_infos, r_info),
        })

    # Step 3: Build Blood native staticlib (if any candidates exist).
    blood_app = out_dir / "blood_app"
    vendor_lib = blood_app / "vendor" / "lib"
    mkdir(vendor_lib)
    mkdir(blood_app / "src")
    mkdir(out_dir / "bin")

    native_lib_ok = False
    native_diag = ""
    active_candidates: list[dict[str, Any]] = []

    if candidates:
        native_dir = out_dir / "native"
        mkdir(native_dir / "src")
        for c in candidates:
            for blk in _split_top_level_blood_blocks(c["blood_code"]):
                if blk not in seen_blocks:
                    seen_blocks.add(blk)
                    ordered_blocks.append(blk)
        exports_src = "\n\n".join(c["wrapper"] for c in candidates)
        native_src = "namespace tf_native\n\n" + "\n\n".join(ordered_blocks) + "\n\n" + exports_src + "\n"
        syms = [c["sym"] for c in candidates]
        sym_list = ", ".join(f'"{s}"' for s in syms)
        atomic(
            native_dir / "package.blood",
            f'Package {{\n    name: "tf_native"\n    version: "0.1.0"\n    ffi: Ffi {{\n        symbols: [{sym_list}]\n    }}\n}}\n'.encode("utf-8"),
        )
        atomic(native_dir / "src" / "native.blood", native_src.encode("utf-8"))
        first_entry = f"tf_native.{syms[0]}"
        build_native = _run_docker_sh(
            [(native_dir, "/native", False), (vendor_lib, "/vlib", False)],
            f"cd /native && /opt/blood/blood build {first_entry} --emit staticlib --rt-prefix tfb --emit-header /native/tf_native.h -o /vlib/libtf_native.a --release 2>&1 && nm -g --defined-only /vlib/libtf_native.a | awk '{{print $3}}' | grep '^tf_blood_' || true",
            image=image,
            timeout=300,
        )
        exported_set = {ln.strip() for ln in build_native.stdout.splitlines() if ln.strip().startswith("tf_blood_")}
        if build_native.returncode == 0 and (vendor_lib / "libtf_native.a").is_file() and exported_set:
            native_lib_ok = True
            for c in candidates:
                if c["sym"] in exported_set:
                    active_candidates.append(c)
                else:
                    bridged_verified.append({"name": c["name"], "file": c["file"], "reason": "symbol_not_exported"})
        else:
            native_diag = _first_error_line(build_native.stdout + "\n" + build_native.stderr)
            for c in candidates:
                bridged_verified.append({"name": c["name"], "file": c["file"], "reason": "native_staticlib_build_failed"})

    # Step 4: Patch disposable Rust copy and build `libtf_orig_wrap.a`.
    def _build_rust_wrap(use_candidates: list[dict[str, Any]]) -> subprocess.CompletedProcess[str]:
        # Restore fresh disposable copy before patching.
        if work_root.exists():
            shutil.rmtree(work_root)
        mkdir(work_root)
        copy_dir = work_root / ("rust_lib" if info["has_lib"] and info["has_main"] else "rust_wrap")
        _copy_crate_disposable(crate_dir, copy_dir)
        if vendor_dir is not None and not (info["has_lib"] and info["has_main"]):
            _write_cargo_vendor_config(copy_dir, vendor_dir)

        by_file: dict[Path, list[dict[str, Any]]] = {}
        for c in use_candidates:
            resolved = _resolve_rs_file(copy_dir, c["file"], c["name"])
            if resolved is not None:
                by_file.setdefault(resolved, []).append(c)

        extern_decls: list[str] = []
        for fpath, clist in by_file.items():
            txt = fpath.read_text(encoding="utf-8", errors="replace")
            # Re-find spans and replace from back to front so indices stay valid.
            repls: list[tuple[int, int, str]] = []
            for c in clist:
                sp = _find_free_fn_span(txt, c.get("short_name", c["name"]))
                if sp is not None:
                    repls.append((sp[0], sp[1], c["call_body"]))
                    extern_decls.append(c["extern_decl"])
            for oi, ci, body in sorted(repls, key=lambda x: x[0], reverse=True):
                txt = txt[:oi] + body + txt[ci + 1:]
            # Declare externs in the same module so calls resolve without cross-mod paths.
            if repls:
                ext_block = (
                    f"\n{_extern_block_open(info['edition'])}\n    fn tfb_last_trap_code() -> i32;\n"
                    + "\n".join(c["extern_decl"] for c in clist)
                    + "\n}\n"
                )
                txt = txt + ext_block
            atomic(fpath, txt.encode("utf-8"))

        if info["has_lib"] and info["has_main"]:
            main_txt = (copy_dir / "src" / "main.rs").read_text(encoding="utf-8", errors="replace")
            wrap_dir = _write_lib_bin_wrapper(work_root, copy_dir, info, [], main_txt, vendor_dir)
        elif info["has_main"]:
            wrap_dir = copy_dir
            main_path = wrap_dir / "src" / "main.rs"
            mtxt = main_path.read_text(encoding="utf-8", errors="replace")
            atomic(main_path, (mtxt + "\n" + _tf_main_wrapper(info["edition"])).encode("utf-8"))
            _write_cargo_toml_as_staticlib(info["raw_toml"], wrap_dir / "Cargo.toml", "src/main.rs")
        else:
            # Library-only crate: expose tf_run_main returning 0.
            wrap_dir = copy_dir
            lib_path = wrap_dir / "src" / "lib.rs"
            ltxt = lib_path.read_text(encoding="utf-8", errors="replace")
            attr = "#[unsafe(no_mangle)]" if info["edition"] == "2024" else "#[no_mangle]"
            stub = f'\n{attr}\npub extern "C" fn tf_run_main() -> i32 {{ 0 }}\n'
            atomic(lib_path, (ltxt + stub).encode("utf-8"))
            _write_cargo_toml_as_staticlib(info["raw_toml"], wrap_dir / "Cargo.toml", "src/lib.rs")

        return _run_docker_sh(
            [(work_root, "/work", False), (vendor_lib, "/vlib", False)],
            "cd /work/rust_wrap && cargo build --release --offline 2>&1 && cp /work/rust_wrap/target/release/libtf_orig_wrap.a /vlib/libtf_orig_wrap.a",
            image=image,
            timeout=600,
        )

    rust_proc = _build_rust_wrap(active_candidates)
    gate2_ok = bool(native_lib_ok and active_candidates and rust_proc.returncode == 0)
    gate2_diag = ""

    if rust_proc.returncode != 0 and active_candidates:
        gate2_diag = _first_error_line(rust_proc.stdout + "\n" + rust_proc.stderr)
        # Fall back cleanly to Gate 1 (no replacements) so the binary still runs.
        for c in active_candidates:
            bridged_verified.append({"name": c["name"], "file": c["file"], "reason": "rust_patch_build_failed"})
        active_candidates = []
        native_lib_ok = False
        if (vendor_lib / "libtf_native.a").exists():
            (vendor_lib / "libtf_native.a").unlink()
        rust_proc = _build_rust_wrap([])

    rust_ok = rust_proc.returncode == 0 and (vendor_lib / "libtf_orig_wrap.a").is_file()
    rust_diag = "" if rust_ok else _first_error_line(rust_proc.stdout + "\n" + rust_proc.stderr)

    # Step 5: Emit outer Blood project and build final executable.
    libs = ["tf_orig_wrap", "tf_native"] if (native_lib_ok and active_candidates) else ["tf_orig_wrap"]
    libs_toml = ", ".join(f'"{lb}"' for lb in libs)
    atomic(
        blood_app / "package.blood",
        (
            f'Package {{\n'
            f'    name: "{blood_pkg}"\n'
            f'    version: "0.1.0"\n'
            f'    entry: "{blood_pkg}.main"\n'
            f'    ffi: Ffi {{\n'
            f'        symbols: ["tf_run_main"]\n'
            f'        common: Link {{\n'
            f'            libs: [{libs_toml}]\n'
            f'            ld_flags: ["-Lvendor/lib"]\n'
            f'        }}\n'
            f'    }}\n'
            f'}}\n'
        ).encode("utf-8"),
    )
    atomic(
        blood_app / "src" / "main.blood",
        (
            f"namespace {blood_pkg}\n\n"
            'extern service OrigRust {\n'
            '    fn tf_run_main() -> i32 = "tf_run_main";\n'
            '}\n\n'
            "pub fn main() {\n"
            "    provide { OrigRust, std.os.Libc } {\n"
            "        let code = OrigRust.tf_run_main()\n"
            "        if code != 0 {\n"
            "            std.os.exit((code & 255).to_u8())\n"
            "        }\n"
            "    }\n"
            "}\n"
        ).encode("utf-8"),
    )

    gate1_ok = False
    blood_diag = ""
    bin_path = out_dir / "bin" / pkg_name
    if rust_ok:
        blood_proc = _run_docker_sh(
            [(blood_app, "/app", False), (out_dir / "bin", "/outbin", False)],
            f"cd /app && /opt/blood/blood build {blood_pkg}.main -o /outbin/{pkg_name} --release 2>&1",
            image=image,
            timeout=300,
        )
        gate1_ok = blood_proc.returncode == 0 and bin_path.is_file()
        blood_diag = "" if gate1_ok else _first_error_line(blood_proc.stdout + "\n" + blood_proc.stderr)

    # Step 6: Verify source tree was never modified.
    src_hash_after = _hash_source_tree(crate_dir)
    source_unchanged = src_hash_before == src_hash_after

    # Step 7: Honest accounting (never count bridged code as converted!).
    native_fns = len(active_candidates)
    native_lines = sum(c["body_lines"] for c in active_candidates)
    total_fns = ev["total"]
    bridged_fns = len(bridged_verified)
    blocked_fns = len(blocked_items)
    remaining_lines = max(0, total_src_lines - native_lines)
    if total_fns > 0:
        bridged_lines = round(remaining_lines * (bridged_fns / max(1, bridged_fns + blocked_fns)))
        blocked_lines = remaining_lines - bridged_lines
    else:
        bridged_lines = 0
        blocked_lines = remaining_lines

    report = {
        "crate": info["name"],
        "source": str(crate_dir),
        "out_dir": str(out_dir),
        "binary": str(bin_path) if gate1_ok else None,
        "kind": "lib+bin" if (info["has_lib"] and info["has_main"]) else ("bin" if info["has_main"] else "lib"),
        "external_deps": info["deps"],
        "gate1_ok": gate1_ok,
        "gate2_ok": gate2_ok,
        "source_unchanged": source_unchanged,
        "native_functions": native_fns,
        "bridged_functions": bridged_fns,
        "blocked_functions": blocked_fns,
        "total_functions": total_fns,
        "verified_by_translator": ev["verified"],
        "native_lines": native_lines,
        "bridged_lines": bridged_lines,
        "blocked_lines": blocked_lines,
        "total_lines": total_src_lines,
        "native_fn_pct": round(100.0 * native_fns / total_fns, 2) if total_fns else 0.0,
        "native_line_pct": round(100.0 * native_lines / total_src_lines, 2) if total_src_lines else 0.0,
        "native_symbols": [c["sym"] for c in active_candidates],
        "native_replaced": [f"{c['file']}::{c['name']}" for c in active_candidates],
        "bridged_verified": bridged_verified,
        "diagnostics": {
            "native": native_diag,
            "gate2": gate2_diag,
            "rust": rust_diag,
            "blood": blood_diag,
        },
        "grouped_errors": ev["grouped_errors"],
    }
    report_path = out_dir / "report.json"
    atomic(report_path, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    report["report_path"] = str(report_path)
    return report
