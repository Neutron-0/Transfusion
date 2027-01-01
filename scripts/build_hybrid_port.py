#!/usr/bin/env python3
"""Build a hybrid Blood+Rust CLI port for examples/hybrid_cli_app.

- Verified functions come verbatim from Transfusion's converter into native_core.blood.
- Safe-ABI blocked functions stay in Rust behind extern "C" + catch_unwind (NEVER labeled converted).
- Unsafe-ABI signatures are blocked and recorded in hybrid_report.json.
- Blood holds the entry point (main.blood).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import atomic, mkdir
from transfusion.crate_port import _split_top_level_blood_blocks, evaluate_cargo_root
from transfusion.hybrid_port import (
    _parse_pub_fns_in_file,
    check_c_abi_signature,
    emit_blood_extern_service,
    emit_rust_bridge_cdylib,
)


def _find_blood() -> Path:
    win = ROOT.parent / "tools" / "blood" / "bin" / "blood.exe"
    if win.is_file():
        return win
    found = shutil.which("blood")
    if found:
        return Path(found)
    raise RuntimeError("blood compiler not found")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--crate", type=Path, default=ROOT / "examples" / "hybrid_cli_app")
    parser.add_argument("--out", type=Path, default=ROOT / "examples" / "hybrid_cli_out")
    args = parser.parse_args()

    crate_dir = args.crate.resolve()
    out_dir = args.out.resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    mkdir(out_dir)

    # 1. Copy original crate snapshot so source is never mutated
    orig_copy = out_dir / "orig_crate"
    shutil.copytree(crate_dir, orig_copy, ignore=shutil.ignore_patterns("target"))

    # 2. Run the REAL Transfusion converter
    ev = evaluate_cargo_root("textstat", crate_dir, include_blood_code=True, use_cache=True)

    # 3. Parse source file signatures & line counts for honest accounting
    parsed_by_key: dict[tuple[str, str], dict] = {}
    for rs_file in sorted((crate_dir / "src").glob("*.rs")):
        mod = rs_file.stem
        for fn in _parse_pub_fns_in_file(rs_file):
            if mod == "main":
                parsed_by_key[("main", fn["name"])] = {**fn, "mod": mod, "file": rs_file.name}
            else:
                parsed_by_key[(mod, fn["name"])] = {**fn, "mod": mod, "file": rs_file.name}

    native_blood: list[dict] = []
    bridged_rust: list[dict] = []
    blocked_unsafe_abi: list[dict] = []
    entry_point_blood: list[dict] = []

    seen_blocks: set[str] = set()
    ordered_blocks: list[str] = []

    for it in ev["items"]:
        full_name = it["name"]  # e.g. "scoring::is_valid_limit" or "main" or "generic_tag"
        if "::" in full_name:
            mod, fname = full_name.rsplit("::", 1)
        elif full_name in ("main", "run"):
            mod, fname = "main", full_name
        else:
            # Find in parsed_by_key
            matched = [k for k in parsed_by_key if k[1] == full_name]
            mod, fname = matched[0] if matched else ("lib", full_name)

        meta = parsed_by_key.get((mod, fname), {"lines": 0, "params": [], "ret_type": "()", "is_unsafe": False, "is_async": False, "has_generics": False, "file": f"{mod}.rs"})

        if it["status"] == "verified" and it.get("blood_code"):
            native_blood.append({
                "name": full_name,
                "file": meta["file"],
                "lines": meta["lines"],
                "converted": True,
                "coverage_kind": it.get("coverage_kind", "sampled"),
                "cases_passed": it.get("cases_passed", 0),
            })
            for blk in _split_top_level_blood_blocks(it["blood_code"]):
                if blk not in seen_blocks:
                    seen_blocks.add(blk)
                    ordered_blocks.append(blk)
        elif mod == "main":
            entry_point_blood.append({
                "name": full_name,
                "file": meta["file"],
                "lines": meta["lines"],
                "note": "Replaced by Blood entry point in main.blood",
            })
        else:
            abi = check_c_abi_signature(
                meta["params"],
                meta["ret_type"],
                is_unsafe=meta.get("is_unsafe", False),
                is_async=meta.get("is_async", False),
                has_generics=meta.get("has_generics", False),
            )
            if abi["safe"]:
                sym = f"__tf_bridge_{mod}_{fname}"
                bridged_rust.append({
                    "name": fname,
                    "full_name": full_name,
                    "rust_path": f"textstat::{mod}::{fname}",
                    "c_symbol": sym,
                    "file": meta["file"],
                    "lines": meta["lines"],
                    "converted": False,
                    "converter_blocker": it.get("reason", ""),
                    "abi": abi,
                })
            else:
                blocked_unsafe_abi.append({
                    "name": full_name,
                    "file": meta["file"],
                    "lines": meta["lines"],
                    "converted": False,
                    "bridged": False,
                    "converter_blocker": it.get("reason", ""),
                    "abi_block_reason": abi["reason"],
                })

    # 4. Generate Rust cdylib bridge for safe-ABI unconverted functions
    bridge_dir = emit_rust_bridge_cdylib("textstat", bridged_rust, out_dir)
    lib_dir_rel = "rust_bridge/target/release"

    # 5. Emit native_core.blood (VERBATIM converter output, zero manual edits!)
    native_src = "// Auto-generated by Transfusion converter (VERIFIED native Blood code).\n\n" + "\n\n".join(ordered_blocks) + "\n"
    atomic(out_dir / "native_core.blood", native_src.encode("utf-8"))

    # 6. Emit rust_bridge.blood
    atomic(out_dir / "rust_bridge.blood", emit_blood_extern_service(bridged_rust).encode("utf-8"))

    # 7. Emit main.blood (Blood holds the entry point)
    main_blood = '''// Blood holds the entry point. Pure logic runs in native_core.blood (converted & verified).
// I/O calls cross the C ABI to unconverted Rust functions via RustBridge.

priv fn parse_i64_strict(s: str) -> Option<i64> {
    let n = s.len()
    if n == 0u64 { return .None }
    let i = 0u64
    let neg = false
    if s.byte(0u64) == 45u8 {
        neg = true
        i = 1u64
    } else if s.byte(0u64) == 43u8 {
        i = 1u64
    }
    if i >= n { return .None }
    let acc: u64 = 0u64
    let limit: u64 = if neg { 9223372036854775808u64 } else { 9223372036854775807u64 }
    while i < n {
        let b = s.byte(i)
        if b < 48u8 || b > 57u8 { return .None }
        let d = (b - 48u8).to_u64()
        if acc > (limit - d) / 10u64 { return .None }
        acc = acc * 10u64 + d
        i = i + 1u64
    }
    if neg {
        if acc == 9223372036854775808u64 {
            .Some(-9223372036854775808i64)
        } else {
            .Some(0i64 - acc.to_i64())
        }
    } else {
        .Some(acc.to_i64())
    }
}

priv fn make_zero_buf(n: u64) -> Vec<u8> {
    let buf: Vec<u8> = Vec.with_capacity(n)
    let i = 0u64
    while i < n {
        buf.push(0u8)
        i = i + 1u64
    }
    buf
}

priv fn fold_checksum(data: [u8]) -> u64 {
    let h: u64 = 14695981039346656037u64
    let i = 0u64
    let n = data.len()
    while i < n {
        h = port_scoring__checksum_step(h, data[i])
        i = i + 1u64
    }
    h
}

priv fn run_cli(args: [str]) -> i32 needs { RustBridge } {
    if args.len() == 0u64 {
        let _ = RustBridge.print_err(std.bytes.of_str("usage: textstat <score|scan|report> ..."))
        return 2i32
    }
    let cmd = args[0u64]
    if cmd == "score" {
        if args.len() != 3u64 {
            let _ = RustBridge.print_err(std.bytes.of_str("usage: textstat score <n> <limit>"))
            return 2i32
        }
        let n = match parse_i64_strict(args[1u64]) {
            .Some(v) => v
            .None => {
                let _ = RustBridge.print_err(std.bytes.of_str("error: invalid score"))
                return 2i32
            }
        }
        let limit = match parse_i64_strict(args[2u64]) {
            .Some(v) => v
            .None => {
                let _ = RustBridge.print_err(std.bytes.of_str("error: invalid limit"))
                return 2i32
            }
        }
        if !port_scoring__is_valid_limit(limit) {
            let _ = RustBridge.print_err(std.bytes.of_str("error: limit out of range (1..=10000)"))
            return 2i32
        }
        let clamped = port_scoring__clamp_score(n, limit)
        let tier = port_scoring__classify_score(clamped)
        let line: str = ""
        line.push("clamped=")
        line.push(std.text.show(clamped))
        line.push(" tier=")
        line.push(std.text.show(tier))
        let _ = RustBridge.print_line(std.bytes.of_str(line))
        return 0i32
    }
    if cmd == "scan" {
        if args.len() != 2u64 {
            let _ = RustBridge.print_err(std.bytes.of_str("usage: textstat scan <file>"))
            return 2i32
        }
        let buf = make_zero_buf(65536u64)
        let n = RustBridge.read_file_into(std.bytes.of_str(args[1u64]), mut buf[0u64..65536u64])
        if n < 0i64 {
            if n == -2i64 {
                let _ = RustBridge.print_err(std.bytes.of_str("error: file too large"))
            } else {
                let _ = RustBridge.print_err(std.bytes.of_str("error: failed to read file"))
            }
            return 1i32
        }
        let data = buf[0u64..n.to_u64()]
        let h = fold_checksum(data)
        let digits = port_scoring__count_ascii_digits(data)
        let is_bin = port_scoring__is_binary_header(data)
        let tier = port_scoring__classify_score(digits.to_i64())
        let line: str = ""
        line.push("tier=")
        line.push(std.text.show(tier))
        line.push(" checksum=")
        line.push(std.text.show(h))
        line.push(" digits=")
        line.push(std.text.show(digits))
        line.push(" binary=")
        line.push(if is_bin { "true" } else { "false" })
        let _ = RustBridge.print_line(std.bytes.of_str(line))
        return 0i32
    }
    if cmd == "report" {
        if args.len() != 3u64 {
            let _ = RustBridge.print_err(std.bytes.of_str("usage: textstat report <in_file> <out_file>"))
            return 2i32
        }
        let buf = make_zero_buf(65536u64)
        let n = RustBridge.read_file_into(std.bytes.of_str(args[1u64]), mut buf[0u64..65536u64])
        if n < 0i64 {
            if n == -2i64 {
                let _ = RustBridge.print_err(std.bytes.of_str("error: file too large"))
            } else {
                let _ = RustBridge.print_err(std.bytes.of_str("error: failed to read file"))
            }
            return 1i32
        }
        let data = buf[0u64..n.to_u64()]
        let h = fold_checksum(data)
        let digits = port_scoring__count_ascii_digits(data)
        let is_bin = port_scoring__is_binary_header(data)
        let tier = port_scoring__classify_score(digits.to_i64())
        let rc = RustBridge.emit_report_file(std.bytes.of_str(args[2u64]), tier, h, digits, is_bin)
        if rc != 0i32 {
            let _ = RustBridge.print_err(std.bytes.of_str("error: failed to write report"))
            return 1i32
        }
        let _ = RustBridge.print_line(std.bytes.of_str("report written"))
        return 0i32
    }
    let _ = RustBridge.print_err(std.bytes.of_str("error: unknown command"))
    2i32
}

pub fn main() -> u8 {
    provide { std.sys.Host, RustBridge } {
        let cli_args = std.os.args()
        run_cli(cli_args).to_u8()
    }
}
'''
    atomic(out_dir / "main.blood", main_blood.encode("utf-8"))

    # 8. Emit package.blood with FFI manifest
    syms = ", ".join(f'"{fn["c_symbol"]}"' for fn in bridged_rust)
    pkg_blood = f'''Package {{
    name: "textstat_hybrid"
    version: "0.1.0"
    ffi: Ffi {{
        symbols: [{syms}]
        windows: Link {{
            lib_dirs: ["{lib_dir_rel}"]
            libs: ["textstat_bridge.dll"]
        }}
        linux: Link {{
            lib_dirs: ["{lib_dir_rel}"]
            libs: ["textstat_bridge"]
        }}
        macos: Link {{
            lib_dirs: ["{lib_dir_rel}"]
            libs: ["textstat_bridge"]
        }}
    }}
}}
'''
    atomic(out_dir / "package.blood", pkg_blood.encode("utf-8"))

    # 9. Build rust_bridge cdylib, original Rust binary, and hybrid Blood binary inside --network=none Docker
    image = "tf-sandbox-clean:latest"
    hybrid_exe = out_dir / "textstat_hybrid"
    orig_exe = orig_copy / "target" / "release" / "textstat"
    build_sh = (
        "set -euo pipefail; "
        "export CARGO_TARGET_DIR=/work/rust_bridge/target; "
        "cargo build --release --manifest-path /work/rust_bridge/Cargo.toml; "
        "export CARGO_TARGET_DIR=/work/orig_crate/target; "
        "cargo build --release --manifest-path /work/orig_crate/Cargo.toml; "
        "cd /work && blood build main --release -o /work/textstat_hybrid"
    )
    proc_docker = subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{out_dir}:/work",
            image,
            "bash", "-lc", build_sh,
        ],
        capture_output=True,
        text=True,
    )
    if proc_docker.returncode != 0:
        print("ERROR: Docker hybrid build failed:", proc_docker.stdout + proc_docker.stderr, file=sys.stderr)
        return 1

    # 11. Emit honest report
    report = {
        "crate": "textstat",
        "sandbox_image": image,
        "native_blood": {
            "converted": True,
            "functions": len(native_blood),
            "lines": sum(f["lines"] for f in native_blood),
            "items": native_blood,
        },
        "bridged_rust": {
            "converted": False,
            "note": "Stays in Rust behind C ABI (extern \"C\" + catch_unwind). NOT converted to Blood.",
            "functions": len(bridged_rust),
            "lines": sum(f["lines"] for f in bridged_rust),
            "items": [
                {k: v for k, v in f.items() if k != "abi"}
                for f in bridged_rust
            ],
        },
        "blocked_unsafe_abi": {
            "converted": False,
            "bridged": False,
            "functions": len(blocked_unsafe_abi),
            "lines": sum(f["lines"] for f in blocked_unsafe_abi),
            "items": blocked_unsafe_abi,
        },
        "entry_point_blood": {
            "functions_replaced": len(entry_point_blood),
            "orig_rust_lines": sum(f["lines"] for f in entry_point_blood),
            "blood_main_lines": sum(1 for ln in main_blood.splitlines() if ln.strip() and not ln.strip().startswith("//")),
            "items": entry_point_blood,
        },
        "hybrid_binary": "/work/textstat_hybrid",
        "orig_binary": "/work/orig_crate/target/release/textstat",
        "ld_library_path": "/work/rust_bridge/target/release",
    }
    atomic(out_dir / "hybrid_report.json", (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    print(f"HYBRID BUILD OK: native_blood={report['native_blood']['functions']} fns ({report['native_blood']['lines']} lines), "
          f"bridged_rust={report['bridged_rust']['functions']} fns ({report['bridged_rust']['lines']} lines, NOT converted), "
          f"blocked_unsafe_abi={report['blocked_unsafe_abi']['functions']} fns ({report['blocked_unsafe_abi']['lines']} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
