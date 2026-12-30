"""Whole-Cargo-crate vendoring, compiler analysis (RUSTC_WRAPPER), and sandboxed oracle verification."""
from __future__ import annotations

from collections import defaultdict
import json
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
    count_crate_functions,
    detect_rust_edition,
    lower_rust_ir_to_blood,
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


def vendor_cargo_deps(
    manifest_dir: Path,
    vendor_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> tuple[bool, str]:
    """Vendor dependencies in a separate container step without running build scripts."""
    manifest_dir = manifest_dir.resolve()
    mkdir(vendor_dir)
    with TemporaryDirectory(prefix="tf-vendor-stage-") as tmp:
        stage = Path(tmp) / "src"
        _copy_crate_disposable(manifest_dir, stage)
        has_lock = (stage / "Cargo.lock").is_file()
        lock_flag = "--locked " if has_lock else ""
        try:
            proc = subprocess.run(
                [
                    "docker", "run", "--rm",
                    "-v", f"{stage.resolve()}:/src",
                    "-v", f"{vendor_dir.parent.resolve()}:/out",
                    "-w", "/src",
                    image, "sh", "-c",
                    f"cargo vendor {lock_flag}/out/vendor",
                ],
                capture_output=True, text=True, timeout=300,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"Docker vendor failed: {exc}"
        if proc.returncode != 0:
            return False, _first_error_line(proc.stderr + "\n" + proc.stdout)
        return True, proc.stdout


def _crate_rust_literal(
    value: Any,
    kind: str,
    crate_name: str,
    ir_structs: dict[str, Any],
    ir_enums: dict[str, Any],
) -> str:
    if isinstance(value, dict) and "__enum__" in value:
        en = ir_enums.get(value["__enum__"], {})
        epath = en.get("path") or value["__enum__"]
        return f"{crate_name}::{epath}::{value['variant']}"
    if isinstance(value, dict) and "__struct__" in value:
        st = ir_structs.get(value["__struct__"], {})
        spath = st.get("path") or value["__struct__"]
        fields = ", ".join(
            f"{k}: {_crate_rust_literal(v, t, crate_name, ir_structs, ir_enums)}"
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
    crate_name: str,
    fn_path: str,
    param_types: list[str],
    result_type: str,
    inputs: list[list[Any]],
    ir_structs: dict[str, Any],
    ir_enums: dict[str, Any],
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> list[PortCase]:
    """Compile and run a temporary bin oracle inside the disposable crate copy under --network=none."""
    lines = [
        "#![allow(dead_code)]",
        "fn main() {",
    ]
    fmt = "{:?}" if result_type in ("bool", "str", "String", "()") else "{}"
    for row in inputs:
        lits = [_crate_rust_literal(v, t, crate_name, ir_structs, ir_enums) for v, t in zip(row, param_types)]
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
        lines.append(f'    println!("{fmt}", {call});')
    lines.append("}")

    pkg_dir = _find_pkg_dir(crate_copy, crate_name)
    bin_dir = pkg_dir / "src" / "bin"
    mkdir(bin_dir)
    oracle_rs = bin_dir / "_tf_oracle.rs"
    oracle_rs.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rel_manifest = (pkg_dir / "Cargo.toml").relative_to(crate_copy).as_posix()
    try:
        cmd = f"cargo run --offline --quiet --manifest-path /crate/{rel_manifest} --bin _tf_oracle"
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{crate_copy.resolve()}:/crate",
                "-v", f"{(crate_copy.parent / 'vendor').resolve()}:/vendor:ro",
                "-w", "/crate",
                image, "sh", "-c", cmd,
            ],
            capture_output=True, text=True, timeout=120,
        )
    finally:
        if oracle_rs.exists():
            oracle_rs.unlink()
    if proc.returncode != 0:
        raise Problem(f"crate oracle failed: {_first_error_line(proc.stderr + proc.stdout)}")
    raw_lines = [ln.rstrip("\r\n") for ln in proc.stdout.splitlines() if ln.strip() != ""]
    if len(raw_lines) != len(inputs):
        raise Problem(f"expected {len(inputs)} oracle lines, got {len(raw_lines)}")
    recorded: list[PortCase] = []
    for row, out in zip(inputs, raw_lines):
        if result_type == "bool":
            val: Any = out.strip() == "true"
        elif result_type == "f64":
            val = float(out.strip())
        elif result_type in ("str", "String"):
            val = json.loads(out.strip())
        elif result_type == "()":
            val = None
        else:
            val = int(out.strip())
        recorded.append(PortCase(args=list(row), expected=val))
    return recorded


def evaluate_cargo_root(
    crate_label: str,
    manifest_dir: Path,
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> dict[str, Any]:
    """Vendor, analyze with RUSTC_WRAPPER, build lib, and port+verify functions on a disposable copy."""
    manifest_dir = manifest_dir.resolve()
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
        return {
            "crate": crate_label,
            "verified": 0,
            "total": total,
            "test_fns": counts["test_fns"],
            "items": items,
        }

    with TemporaryDirectory(prefix="tf-cargo-work-") as tmp:
        work = Path(tmp)
        vendor_dir = work / "vendor"
        ok, vendor_out = vendor_cargo_deps(manifest_dir, vendor_dir, image=image)
        if not ok:
            return _fail_all(f"cargo vendor failed: {vendor_out}")

        crate_copy = work / "crate"
        _copy_crate_disposable(manifest_dir, crate_copy)
        cargo_cfg_dir = crate_copy / ".cargo"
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
                "      LD_LIBRARY_PATH=\"$SYSROOT/lib\" TRANSFUSION_IR_OUT_DIR=/ir_out /tmp/rustc_ir \"$@\" >/dev/null 2>&1 || true\n"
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
            "cargo build --offline --workspace --lib"
        )
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{crate_copy.resolve()}:/crate",
                "-v", f"{vendor_dir.resolve()}:/vendor:ro",
                "-v", f"{ir_out_dir.resolve()}:/ir_out",
                "-v", f"{tools_dir.resolve()}:/tools",
                "-w", "/crate",
                image, "sh", "-c", cmd,
            ],
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode != 0:
            return _fail_all(proc.stderr + "\n" + proc.stdout)

        ir_files = sorted(ir_out_dir.glob("*.json"))
        if not ir_files:
            return _fail_all("RUSTC_WRAPPER produced no IR JSON files")

        edition = detect_rust_edition(crate_copy / "Cargo.toml")
        items: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        for ir_file in ir_files:
            ir = json.loads(ir_file.read_text(encoding="utf-8"))
            cname = ir.get("crate", "")
            rlib_candidates = (
                sorted((crate_copy / "target" / "debug").glob(f"lib{cname}.rlib"))
                or sorted((crate_copy / "target").rglob(f"lib{cname}-*.rlib"))
                or sorted((crate_copy / "target").rglob(f"lib{cname}.rlib"))
            )
            rlib_path = rlib_candidates[0] if rlib_candidates else None
            lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
            ir_structs = {s["name"]: s for s in ir.get("structs", [])}
            ir_enums = {e["name"]: e for e in ir.get("enums", [])}
            blocked_map = {b["name"]: b["reason"] for b in lowered.get("blocked", [])}

            # Evaluate free functions and inherent methods
            all_targets: list[tuple[str, dict[str, Any] | None, str]] = []
            for fn in ir.get("functions", []):
                fpath = fn.get("path") or fn["name"]
                seen_names.add(fn["name"])
                entry = lowered["functions"].get(fpath) or lowered["functions"].get(fn["name"])
                all_targets.append((fpath, entry, blocked_map.get(fpath, blocked_map.get(fn["name"], ""))))
            for m in ir.get("methods", []):
                full = f"{m['type']}.{m['name']}"
                seen_names.add(m["name"])
                entry = lowered["methods"].get(full)
                all_targets.append((full, entry, blocked_map.get(full, "")))

            for idx, (tkey, entry, breason) in enumerate(all_targets):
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
                if rlib_path is None:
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

                pkg_dir = work / "blood_pkgs" / f"{cname}_{idx}"
                mkdir(pkg_dir)
                atomic(pkg_dir / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
                atomic(pkg_dir / "port.blood", lowered["blood_code"].encode("utf-8"))
                try:
                    inputs = _generate_inputs_for_ir(
                        entry["params"], ir_structs, ir_enums, 16, 42, -100, 100,
                    )
                    fn_oracle_path = tkey if "." in tkey else entry.get("path", tkey)
                    recorded = _record_crate_oracle_cases(
                        crate_copy, cname, fn_oracle_path,
                        entry["params"], entry["result"], inputs, ir_structs, ir_enums, image=image,
                    )
                    ok_blood, diag = _verify_blood_package(
                        pkg_dir, entry["symbol"], entry["params"], entry["result"], recorded, image=image,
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

        # Account for AST-discovered functions not compiled in Linux --lib (e.g. bin-only or #[cfg(windows)])
        if len(items) < total:
            for fn in prod_fns:
                if fn["name"] not in seen_names and len(items) < total:
                    items.append({
                        "crate": crate_label,
                        "file": fn["file"],
                        "name": f"{fn['impl_type']}.{fn['name']}" if fn["impl_type"] else fn["name"],
                        "status": "blocked",
                        "category": "unsupported_feature",
                        "reason": "not compiled in Linux --lib target (bin-only or target-cfg)",
                    })

        verified = sum(1 for it in items if it["status"] == "verified")
        return {
            "crate": crate_label,
            "verified": verified,
            "total": total,
            "test_fns": counts["test_fns"],
            "items": items,
        }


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
