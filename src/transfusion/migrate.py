"""Deterministic, non-AI Rust-to-Blood migration (`transfusion migrate`).

Architecture:
- Step 0 (whole-program first): tries `try_whole_program_migrate` (`convert_cli_crate`).
  If the build and parity tests pass, outputs a pure Blood project (100% native).
- Gate 1: Generates a Blood executable whose `main()` calls the original Rust
  program compiled as a C ABI static library (`libtf_orig_wrap.a`). Never edits
  the source crate.
- Gate 2+: On a disposable copy, replaces every translator-verified function
  whose signature safely crosses the C ABI boundary with a Blood `@export`
  implementation compiled into `libtf_native.a` (`--rt-prefix tfb`), checking
  `tfb_last_trap_code()` on every call so Blood traps surface as Rust panics.
- Reports honest native / bridged / blocked counts for both functions and lines.
  Bridged code is NEVER counted as converted.

Modules:
- `migrate_common`: Cargo metadata, staticlib wrapping, Docker execution.
- `migrate_bridge`: C ABI type mapping, `@export` & Rust extern call generation.
- `migrate_modules`: Span/file resolution and disposable-copy patching.
- `migrate_whole`: Whole-program pure-Blood converter & parity gate.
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
    blood_sig_matches,
    build_export_wrapper,
    build_rust_call_body,
    build_rust_extern_decl,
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
    find_free_fn_span,
    resolve_rs_file,
    split_free_fn_name,
)
from .migrate_whole import try_whole_program_migrate
from .port import DEFAULT_SANDBOX_IMAGE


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
    if try_whole_program:
        pure_report = try_whole_program_migrate(
            crate_dir,
            out_dir,
            image=image,
            parity_cases=parity_cases,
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

    work_root = out_dir / "_work"
    if work_root.exists():
        shutil.rmtree(work_root)
    mkdir(work_root)

    rust_copy_dir = work_root / ("rust_lib" if info["has_lib"] and info["has_main"] else "rust_wrap")
    _copy_crate_disposable(crate_dir, rust_copy_dir)
    if vendor_dir is not None:
        write_cargo_vendor_config(rust_copy_dir, vendor_dir)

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
        span = find_free_fn_span(file_cache[target_rs], short_name)
        if span is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "non_unique_or_method"})
            continue
        open_idx, close_idx, params_str, ret_str = span
        parsed_params = parse_rust_params(params_str)
        if parsed_params is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "unsupported_param_syntax"})
            continue
        p_infos = []
        p_ok = True
        for pname, pty in parsed_params:
            pi = c_abi_param_info(pty)
            if pi is None:
                p_ok = False
                bridged_verified.append({"name": fn_name, "file": rel_file, "reason": f"non_c_abi_param:{pty}"})
                break
            p_infos.append((pname, pi))
        if not p_ok:
            continue
        r_info = c_abi_ret_info(ret_str)
        if r_info is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": f"non_c_abi_ret:{ret_str}"})
            continue
        sig_match = blood_sig_matches(it["blood_code"], short_name, len(p_infos))
        if sig_match is None:
            bridged_verified.append({"name": fn_name, "file": rel_file, "reason": "blood_sig_mismatch"})
            continue
        b_fn, b_ptypes, b_ret = sig_match
        export_idx += 1
        sym = f"tf_blood_{export_idx}_{re.sub(r'[^a-z0-9_]', '_', short_name.lower())}"
        wrapper = build_export_wrapper(sym, b_fn, p_infos, b_ptypes, r_info, b_ret)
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
            "extern_decl": build_rust_extern_decl(sym, p_infos, r_info),
            "call_body": build_rust_call_body(sym, p_infos, r_info),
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

    # Step 4: Patch disposable Rust copy and build `libtf_orig_wrap.a`.
    def _build_rust_wrap(use_candidates: list[dict[str, Any]]):
        if work_root.exists():
            shutil.rmtree(work_root)
        mkdir(work_root)
        copy_dir = work_root / ("rust_lib" if info["has_lib"] and info["has_main"] else "rust_wrap")
        _copy_crate_disposable(crate_dir, copy_dir)
        if vendor_dir is not None and not (info["has_lib"] and info["has_main"]):
            write_cargo_vendor_config(copy_dir, vendor_dir)

        apply_replacements_to_copy(copy_dir, use_candidates, info["edition"])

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
