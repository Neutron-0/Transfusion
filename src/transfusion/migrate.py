"""Deterministic, non-AI Rust-to-Blood migration (`transfusion migrate`).

Architecture:
- Step 0 (whole-program first): tries `try_whole_program_migrate` (`convert_cli_crate`).
  If the build and parity tests pass, outputs a pure Blood project (100% native).
- Gate 1: Generates a Blood executable whose `main()` calls the original Rust
  program compiled as a C ABI static library (`libtf_orig_wrap.a`). Never edits
  the source crate.
- Gate 2+: Extracts compiler-backed DefIds and exact UTF-8 byte spans via
  `rustc_spans.rs`, verifies pure functions (including private helpers and
  bin-only crates in hybrid mode), builds Blood `@export` wrappers (scalar/slice
  fast path OR deterministic serialized codecs with `&mut` copy-back and
  trap-before-copyback safety), groups self-contained replacements, and patches
  the disposable copy via exact byte spans.
- Reports honest native / bridged / blocked counts for both functions and lines.
  Bridged code is NEVER counted as converted.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
from typing import Any

from .core import atomic, mkdir
from .crate_port import (
    _copy_crate_disposable,
    _evaluate_crate_dir,
    _first_error_line,
    _resolve_crate_dir,
    _split_top_level_blood_blocks,
    _vendor_cache_key,
    default_eval_cache_dir,
    default_vendor_cache_dir,
)
from .migrate_bridge import (
    AbiTypeDescriptor,
    blood_sig_matches,
    build_blood_codec_helpers,
    build_export_wrapper,
    build_mut_copyback_wrapper,
    build_rust_call_body,
    build_rust_codec_helpers,
    build_rust_extern_decl,
    build_serialized_bridge_spec,
    c_abi_param_info,
    c_abi_ret_info,
    parse_rust_params,
)
from .migrate_common import (
    count_source_lines,
    hash_source_tree as _hash_source_tree,
    parse_cargo_info,
    run_docker_sh,
    sanitize_pkg_name,
    tf_main_wrapper,
    write_cargo_toml_as_staticlib,
    write_cargo_vendor_config,
    write_lib_bin_wrapper,
)
from .migrate_modules import (
    apply_replacements_to_copy,
    apply_span_replacements,
    extract_crate_spans,
    find_free_fn_span,
    find_self_contained_groups,
    plan_module_group_replacements,
    resolve_rs_file,
    split_free_fn_name,
)
from .migrate_whole import try_whole_program_migrate
from .port import DEFAULT_SANDBOX_IMAGE


def _extract_sig_from_span(raw_bytes: bytes, item: dict[str, Any]) -> tuple[str, str] | None:
    """Extract `(params_str, ret_str)` from `[byte_start, body_byte_start)` of a `rustc_spans` item."""
    start = item.get("byte_start")
    b_start = item.get("body_byte_start")
    if not isinstance(start, int) or not isinstance(b_start, int) or start < 0 or b_start <= start or b_start > len(raw_bytes):
        return None
    header = raw_bytes[start:b_start].decode("utf-8", errors="replace")
    paren_open = header.find("(")
    if paren_open == -1:
        return None
    depth = 0
    paren_close = -1
    for i in range(paren_open, len(header)):
        if header[i] == "(":
            depth += 1
        elif header[i] == ")":
            depth -= 1
            if depth == 0:
                paren_close = i
                break
    if paren_close == -1:
        return None
    params_str = header[paren_open + 1:paren_close].strip()
    tail = header[paren_close + 1:].strip()
    ret_str = ""
    if "->" in tail:
        ret_str = tail.split("->", 1)[1].split("where", 1)[0].strip()
    return params_str, ret_str


def _match_span_item(span_items: list[dict[str, Any]], fn_name: str, rel_file: str) -> dict[str, Any] | None:
    """Match a verified translator item name to its unique `rustc_spans` DefId item."""
    if not span_items or fn_name == "main":
        return None
    norm_fn = fn_name.replace(".", "::")
    exact_hits = []
    suffix_hits = []
    for it in span_items:
        if it.get("is_test") or it.get("kind") not in ("fn", "method"):
            continue
        dp = str(it.get("def_path") or "")
        if dp == norm_fn or dp.endswith(f"::{norm_fn}"):
            exact_hits.append(it)
        elif it.get("name") == fn_name.split("::")[-1].split(".")[-1] and str(it.get("file", "")).endswith(rel_file):
            suffix_hits.append(it)
    if len(exact_hits) == 1:
        return exact_hits[0]
    if len(suffix_hits) == 1:
        return suffix_hits[0]
    return None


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
    parity_cases: list[dict[str, Any]] | None = None,
    try_whole_program: bool = True,
) -> dict[str, Any]:
    """Build a pure-Blood or hybrid Blood+Rust project in `out_dir` without editing `crate_path`."""
    crate_dir = _resolve_crate_dir(crate_path)
    out_dir = out_dir.resolve()
    mkdir(out_dir)

    # Step 0: Try whole-program pure-Blood converter first.
    whole_diag: dict[str, Any] = {}
    if try_whole_program:
        pure_report = try_whole_program_migrate(
            crate_dir,
            out_dir,
            image=image,
            parity_cases=parity_cases,
            diag_out=whole_diag,
        )
        if pure_report is not None:
            return pure_report

    src_hash_before = _hash_source_tree(crate_dir)
    info = parse_cargo_info(crate_dir)
    pkg_name = sanitize_pkg_name(info["name"])
    blood_pkg = f"{pkg_name}_blood"
    total_src_lines = count_source_lines(crate_dir)

    # Resolve offline vendor directory (explicit or cached).
    vcache = vendor_cache_dir if vendor_cache_dir is not None else default_vendor_cache_dir()
    vendor_dir: Path | None = None
    if offline_vendor is not None and offline_vendor.is_dir():
        vendor_dir = offline_vendor.resolve()
    elif info["deps"]:
        cached_v = vcache.resolve() / _vendor_cache_key(crate_dir) / "vendor"
        if cached_v.is_dir():
            vendor_dir = cached_v

    # Step 1: Analyze & verify pure functions (including private fns and bin-only crates).
    ev = _evaluate_crate_dir(
        crate_dir,
        image=image,
        vendor_cache_dir=vendor_cache_dir if vendor_cache_dir is not None else default_vendor_cache_dir(),
        eval_cache_dir=eval_cache_dir if eval_cache_dir is not None else default_eval_cache_dir(),
        use_cache=use_cache,
        partial_dir=out_dir / ".partial",
        resume=False,
        include_blood_code=True,
        include_private=True,
        include_bins=True,
        progress=progress,
    )

    # Step 1b: Extract compiler-backed DefIds and exact UTF-8 byte spans via rustc_spans.
    span_items: list[dict[str, Any]] = []
    span_index: dict[str, dict[str, Any]] = {}
    spans_diag = ""
    try:
        span_items = extract_crate_spans(crate_dir, image=image, include_tests=False)
        span_index = {str(it["def_id"]): it for it in span_items}
    except Exception as exc:
        spans_diag = str(exc)

    work_root = out_dir / "_work"
    if work_root.exists():
        shutil.rmtree(work_root)
    mkdir(work_root)

    rust_copy_dir = work_root / ("rust_lib" if info["has_lib"] and info["has_main"] else "rust_wrap")
    _copy_crate_disposable(crate_dir, rust_copy_dir)
    if vendor_dir is not None:
        write_cargo_vendor_config(rust_copy_dir, vendor_dir)

    # Step 2: Select verified functions that can safely cross the C ABI boundary
    # (fast scalar/slice wrapper OR serialized codec + &mut copy-back wrapper).
    seen_blocks: set[str] = set()
    ordered_blocks: list[str] = []
    candidates: list[dict[str, Any]] = []
    bridged_verified: list[dict[str, Any]] = []
    blocked_items = [it for it in ev["items"] if it["status"] != "verified"]

    file_cache: dict[Path, str] = {}
    bytes_cache: dict[Path, bytes] = {}
    export_idx = 0

    for it in ev["items"]:
        if it["status"] != "verified" or not it.get("blood_code"):
            continue
        rel_file = it.get("file", "")
        fn_name = it.get("name", "")
        if fn_name == "main" or fn_name.endswith("::main"):
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "entrypoint_main"})
            continue

        # Prefer compiler-backed DefId byte span from rustc_spans.rs.
        span_item = _match_span_item(span_items, fn_name, rel_file)
        short_name = fn_name.split("::")[-1].split(".")[-1]
        params_str = ""
        ret_str = ""
        target_rs: Path | None = None
        open_idx = -1
        close_idx = -1

        if span_item is not None:
            cand_rs = rust_copy_dir / str(span_item["file"])
            if cand_rs.is_file():
                if cand_rs not in bytes_cache:
                    bytes_cache[cand_rs] = cand_rs.read_bytes()
                sig = _extract_sig_from_span(bytes_cache[cand_rs], span_item)
                if sig is not None:
                    target_rs = cand_rs
                    params_str, ret_str = sig
                    open_idx = int(span_item["body_byte_start"])
                    close_idx = int(span_item["body_byte_end"]) - 1
                    body_lines = max(1, bytes_cache[cand_rs][open_idx:close_idx + 1].count(b"\n") + 1)

        if target_rs is None:
            # Fallback to legacy text span lookup when rustc_spans couldn't uniquely match.
            name_parts = split_free_fn_name(fn_name)
            if name_parts is None:
                bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
                continue
            _mod_rel, short_name = name_parts
            target_rs = resolve_rs_file(rust_copy_dir, rel_file, fn_name)
            if target_rs is None or not target_rs.is_file():
                bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
                continue
            if target_rs not in file_cache:
                file_cache[target_rs] = target_rs.read_text(encoding="utf-8", errors="replace")
            sp = find_free_fn_span(file_cache[target_rs], short_name)
            if sp is None:
                bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
                continue
            open_idx, close_idx, params_str, ret_str = sp
            body_lines = max(1, file_cache[target_rs][open_idx:close_idx + 1].count("\n") + 1)

        # Match Blood function signature in lowered code.
        parsed_params = parse_rust_params(params_str)
        if parsed_params is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "unsupported_param_syntax"})
            continue

        sig_match = blood_sig_matches(it["blood_code"], short_name, len(parsed_params))
        if sig_match is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "blood_sig_mismatch"})
            continue
        b_fn, b_ptypes, b_ret = sig_match

        # Path A: Fast scalar/slice C ABI wrapper (zero serialization overhead).
        p_infos = []
        fast_ok = True
        for pname, pty in parsed_params:
            pi = c_abi_param_info(pty)
            if pi is None:
                fast_ok = False
                break
            p_infos.append((pname, pi))
        r_info = c_abi_ret_info(ret_str) if fast_ok else None
        wrapper = None
        codec_types: list[AbiTypeDescriptor] = []
        bridge_kind = "scalar"
        extern_decl = ""
        call_body = ""

        if fast_ok and r_info is not None:
            export_idx += 1
            sym = f"tf_blood_{export_idx}_{re.sub(r'[^a-z0-9_]', '_', short_name.lower())}"
            wrapper = build_export_wrapper(sym, b_fn, p_infos, b_ptypes, r_info, b_ret)
            if wrapper is not None:
                extern_decl = build_rust_extern_decl(sym, p_infos, r_info)
                call_body = build_rust_call_body(sym, p_infos, r_info)
            else:
                export_idx -= 1

        # Path B: Serialized codec + &mut copy-back bridge (for String, Vec<T>, Option, Result, &mut).
        if wrapper is None:
            export_idx += 1
            sym = f"tf_blood_{export_idx}_{re.sub(r'[^a-z0-9_]', '_', short_name.lower())}"
            spec = build_serialized_bridge_spec(sym, b_fn, params_str, ret_str)
            if spec is not None and not any(p.ty.rust_ty == "char" for p in spec.params) and spec.ret_ty.rust_ty != "char":
                wrapped = build_mut_copyback_wrapper(spec)
                wrapper = wrapped["blood_wrapper"]
                extern_decl = wrapped["rust_extern"]
                call_body = wrapped["rust_body"]
                codec_types = [spec.ret_ty] + [
                    (p.ty.args[0] if p.ty.kind == "mut_ref" else p.ty) for p in spec.params
                ]
                bridge_kind = "serialized"
            else:
                export_idx -= 1
                bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "blood_abi_wrap_unsupported"})
                continue

        candidates.append({
            "sym": sym,
            "def_id": str(span_item["def_id"]) if span_item is not None else "",
            "span_item": span_item,
            "name": fn_name,
            "short_name": short_name,
            "file": str(span_item["file"]) if span_item is not None else rel_file,
            "target_rs": target_rs,
            "open_idx": open_idx,
            "close_idx": close_idx,
            "body_lines": body_lines,
            "wrapper": wrapper,
            "blood_code": it["blood_code"],
            "extern_decl": extern_decl,
            "call_body": call_body,
            "bridge_kind": bridge_kind,
            "codec_types": codec_types,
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
        all_codec_types: list[AbiTypeDescriptor] = []
        for c in candidates:
            all_codec_types.extend(c["codec_types"])
            for blk in _split_top_level_blood_blocks(c["blood_code"]):
                if blk not in seen_blocks:
                    seen_blocks.add(blk)
                    ordered_blocks.append(blk)
        blood_codecs_src = build_blood_codec_helpers(all_codec_types) if all_codec_types else ""
        exports_src = "\n\n".join(c["wrapper"] for c in candidates)
        parts_src = ["namespace tf_native"]
        if ordered_blocks:
            parts_src.append("\n\n".join(ordered_blocks))
        if blood_codecs_src:
            parts_src.append(blood_codecs_src)
        parts_src.append(exports_src)
        native_src = "\n\n".join(parts_src) + "\n"
        syms = [c["sym"] for c in candidates]
        sym_list = ", ".join(f'"{s}"' for s in syms)
        atomic(
            native_dir / "package.blood",
            f'Package {{\n    name: "tf_native"\n    version: "0.1.0"\n    ffi: Ffi {{\n        symbols: [{sym_list}]\n    }}\n}}\n'.encode("utf-8"),
        )
        atomic(native_dir / "src" / "native.blood", native_src.encode("utf-8"))
        first_entry = f"tf_native.{syms[0]}"
        build_native = run_docker_sh(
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

    # Step 4: Patch disposable Rust copy using DefId byte spans (preferred) or legacy fallback.
    def _build_rust_wrap(use_candidates: list[dict[str, Any]]):
        if work_root.exists():
            shutil.rmtree(work_root)
        mkdir(work_root)
        copy_dir = work_root / ("rust_lib" if info["has_lib"] and info["has_main"] else "rust_wrap")
        _copy_crate_disposable(crate_dir, copy_dir)
        if vendor_dir is not None and not (info["has_lib"] and info["has_main"]):
            write_cargo_vendor_config(copy_dir, vendor_dir)

        span_cands = [c for c in use_candidates if c.get("def_id") and c["def_id"] in span_index]
        legacy_cands = [c for c in use_candidates if not (c.get("def_id") and c["def_id"] in span_index)]

        # Patch DefId byte-span candidates via plan_module_group_replacements + apply_span_replacements.
        if span_cands:
            groups = [[c["def_id"]] for c in span_cands]
            # Validate SCC/self-contained grouping metadata if call edges exist.
            scc_groups = find_self_contained_groups(span_items, {c["def_id"] for c in span_cands})
            if scc_groups:
                seen_scc = {d for g in scc_groups for d in g}
                # Keep SCC groups + any verified standalone functions whose lowered Blood is self-contained.
                groups = list(scc_groups) + [[c["def_id"]] for c in span_cands if c["def_id"] not in seen_scc]
            plans = plan_module_group_replacements(
                groups,
                span_index,
                call_bodies={c["def_id"]: c["call_body"] for c in span_cands},
                extern_decls={c["def_id"]: c["extern_decl"] for c in span_cands},
            )
            apply_span_replacements(copy_dir, plans, info["edition"])

            # Inject Rust codec helpers into files that have serialized candidates.
            codec_files: dict[str, list[AbiTypeDescriptor]] = {}
            for c in span_cands:
                if c["codec_types"]:
                    codec_files.setdefault(c["file"], []).extend(c["codec_types"])
            for rel_f, ctypes in codec_files.items():
                fpath = copy_dir / rel_f
                if fpath.is_file():
                    r_codecs = build_rust_codec_helpers(ctypes)
                    atomic(fpath, (fpath.read_text(encoding="utf-8", errors="replace") + "\n" + r_codecs).encode("utf-8"))

        if legacy_cands:
            apply_replacements_to_copy(copy_dir, legacy_cands, info["edition"])
            codec_files_leg: dict[Path, list[AbiTypeDescriptor]] = {}
            for c in legacy_cands:
                if c["codec_types"]:
                    rp = resolve_rs_file(copy_dir, c["file"], c["name"])
                    if rp is not None:
                        codec_files_leg.setdefault(rp, []).extend(c["codec_types"])
            for fpath, ctypes in codec_files_leg.items():
                r_codecs = build_rust_codec_helpers(ctypes)
                atomic(fpath, (fpath.read_text(encoding="utf-8", errors="replace") + "\n" + r_codecs).encode("utf-8"))

        if info["has_lib"] and info["has_main"]:
            main_txt = (copy_dir / "src" / "main.rs").read_text(encoding="utf-8", errors="replace")
            wrap_dir = write_lib_bin_wrapper(work_root, copy_dir, info, [], main_txt, vendor_dir)
        elif info["has_main"]:
            wrap_dir = copy_dir
            main_path = wrap_dir / "src" / "main.rs"
            mtxt = main_path.read_text(encoding="utf-8", errors="replace")
            atomic(main_path, (mtxt + "\n" + tf_main_wrapper(info["edition"])).encode("utf-8"))
            write_cargo_toml_as_staticlib(info["raw_toml"], wrap_dir / "Cargo.toml", "src/main.rs")
        else:
            wrap_dir = copy_dir
            lib_path = wrap_dir / "src" / "lib.rs"
            ltxt = lib_path.read_text(encoding="utf-8", errors="replace")
            attr = "#[unsafe(no_mangle)]" if info["edition"] == "2024" else "#[no_mangle]"
            stub = f'\n{attr}\npub extern "C" fn tf_run_main() -> i32 {{ 0 }}\n'
            atomic(lib_path, (ltxt + stub).encode("utf-8"))
            write_cargo_toml_as_staticlib(info["raw_toml"], wrap_dir / "Cargo.toml", "src/lib.rs")

        return run_docker_sh(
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
        blood_proc = run_docker_sh(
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

    # Step 7b: Record file, line, and real non-empty reason for every blocked function.
    whole_blockers = list(whole_diag.get("blockers") or [])
    blocked_detail: list[dict[str, Any]] = []
    for it in blocked_items:
        b_name = str(it.get("name") or "")
        b_file = str(it.get("file") or "")
        b_line = int(it.get("line") or 0)
        b_span = _match_span_item(span_items, b_name, b_file)
        if b_span is not None:
            span_rel = str(b_span.get("file") or "")
            if span_rel:
                b_file = span_rel
            b_start = b_span.get("byte_start")
            cand_rs = rust_copy_dir / span_rel
            if isinstance(b_start, int) and b_start >= 0 and cand_rs.is_file():
                if cand_rs not in bytes_cache:
                    bytes_cache[cand_rs] = cand_rs.read_bytes()
                raw_b = bytes_cache[cand_rs]
                if b_start <= len(raw_b):
                    b_line = raw_b[:b_start].count(b"\n") + 1
        raw_reason = str(it.get("reason") or "").strip()
        if not raw_reason or raw_reason == "None":
            raw_reason = str(whole_diag.get("reason") or "").strip()
        if not raw_reason or raw_reason == "None":
            raw_reason = f"blocked in {it.get('category') or 'unsupported_feature'} (no compiler diagnostic captured)"
        entry_b: dict[str, Any] = {
            "name": b_name,
            "file": b_file or ("src/main.rs" if info["has_main"] else "src/lib.rs"),
            "line": b_line if b_line > 0 else 1,
            "category": str(it.get("category") or "unsupported_feature"),
            "reason": raw_reason,
        }
        blocked_detail.append(entry_b)

    report = {
        "crate": info["name"],
        "source": str(crate_dir),
        "out_dir": str(out_dir),
        "binary": str(bin_path) if gate1_ok else None,
        "kind": "lib+bin" if (info["has_lib"] and info["has_main"]) else ("bin" if info["has_main"] else "lib"),
        "mode": "hybrid",
        "pure_blood": False,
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
        "native_def_ids": [c["def_id"] for c in active_candidates if c.get("def_id")],
        "bridge_kinds": {c["sym"]: c["bridge_kind"] for c in active_candidates},
        "spans_extracted": len(span_items),
        "bridged_verified": bridged_verified,
        "blocked_functions_detail": blocked_detail,
        "whole_program_blockers": whole_blockers,
        "diagnostics": {
            "whole_program": str(whole_diag.get("reason") or ""),
            "native": native_diag,
            "gate2": gate2_diag,
            "rust": rust_diag,
            "blood": blood_diag,
            "spans": spans_diag,
        },
        "grouped_errors": ev["grouped_errors"],
    }
    report_path = out_dir / "report.json"
    atomic(report_path, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    report["report_path"] = str(report_path)
    return report
