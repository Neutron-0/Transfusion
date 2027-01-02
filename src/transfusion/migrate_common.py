"""Shared utilities for `transfusion migrate` (Cargo metadata, Docker, staticlib wrapping)."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from .core import atomic, mkdir
from .crate_port import PINNED_TOOLCHAIN

TF_MAIN_WRAPPER = r"""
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


def hash_source_tree(root: Path) -> str:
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


def sanitize_pkg_name(name: str) -> str:
    s = re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_")
    if not s or s[0].isdigit():
        s = "tf_" + s
    return s


def docker_path(p: Path) -> str:
    return str(p.resolve())


def parse_cargo_info(crate_dir: Path) -> dict[str, Any]:
    txt = (crate_dir / "Cargo.toml").read_text(encoding="utf-8", errors="replace")
    pkg_name = crate_dir.name
    bin_name = ""
    edition = "2021"
    in_pkg = False
    in_bin = False
    in_deps = False
    deps: list[str] = []
    for raw in txt.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_pkg = line == "[package]"
            in_bin = line == "[[bin]]"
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
        elif in_bin and not bin_name:
            m = re.match(r'^name\s*=\s*"([^"]+)"', line)
            if m:
                bin_name = m.group(1)
        elif in_deps and "=" in line:
            deps.append(line.split("=", 1)[0].strip())
    has_lib = (crate_dir / "src" / "lib.rs").is_file()
    has_main = (crate_dir / "src" / "main.rs").is_file()
    return {
        "name": pkg_name,
        "bin_name": bin_name or pkg_name,
        "lib_name": pkg_name.replace("-", "_"),
        "edition": edition,
        "deps": deps,
        "has_lib": has_lib,
        "has_main": has_main,
        "raw_toml": txt,
    }


def count_source_lines(crate_dir: Path) -> int:
    total = 0
    src_dir = crate_dir / "src"
    if not src_dir.is_dir():
        return 0
    for p in src_dir.rglob("*.rs"):
        if any(part in ("target", ".git", "vendor") for part in p.parts):
            continue
        total += sum(1 for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
    return total


def tf_main_wrapper(edition: str) -> str:
    attr = "#[unsafe(no_mangle)]" if edition == "2024" else "#[no_mangle]"
    return TF_MAIN_WRAPPER.replace("#[no_mangle]", attr)


def extern_block_open(edition: str) -> str:
    return 'unsafe extern "C" {' if edition == "2024" else 'extern "C" {'


def write_cargo_toml_as_staticlib(src_toml: str, out_path: Path, entry_rel: str) -> None:
    """Ensure the disposable copy builds as a `staticlib` named `tf_orig_wrap`."""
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


def write_cargo_vendor_config(crate_work: Path, vendor_dir: Path | None) -> None:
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


def strip_bin_sections(src_toml: str) -> str:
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


def write_lib_bin_wrapper(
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
    for p in (lib_copy / "src").rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(lib_copy / "src")
        if rel.as_posix() == "lib.rs":
            continue
        dst = wrap / "src" / rel
        mkdir(dst.parent)
        shutil.copy2(p, dst)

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

    if (lib_copy / "src" / "main.rs").is_file():
        (lib_copy / "src" / "main.rs").unlink()
    lib_toml = strip_bin_sections(info["raw_toml"])
    atomic(lib_copy / "Cargo.toml", lib_toml.encode("utf-8"))
    if vendor_dir is not None and vendor_dir.is_dir():
        write_cargo_vendor_config(wrap, vendor_dir)

    extra = ""
    if extern_decls:
        extra = (
            f"\n{extern_block_open(info['edition'])}\n"
            "    fn tfb_last_trap_code() -> i32;\n"
            + "\n".join(extern_decls)
            + "\n}\n"
        )
    atomic(wrap / "src" / "main.rs", (main_text + "\n" + extra + tf_main_wrapper(info["edition"])).encode("utf-8"))
    return wrap


def run_docker_sh(
    mounts: list[tuple[Path, str, bool]],
    script: str,
    *,
    image: str,
    timeout: int = 300,
    stdin_data: bytes | None = None,
) -> subprocess.CompletedProcess[Any]:
    cmd = ["docker", "run", "--rm"]
    if stdin_data is not None:
        cmd.append("-i")
    cmd.extend(["--network=none", "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}"])
    for host, container, ro in mounts:
        mode = ":ro" if ro else ""
        cmd.extend(["-v", f"{docker_path(host)}:{container}{mode}"])
    cmd.extend([image, "sh", "-c", script])
    if stdin_data is not None:
        return subprocess.run(cmd, input=stdin_data, capture_output=True, timeout=timeout)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
