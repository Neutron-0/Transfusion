#!/usr/bin/env python3
"""Extract compiler IR for all dev-set crates and record ALL blockers per public function.

Ranks blockers by:
  1. single_blocker_unlocks: functions whose ONLY blocker is this item
  2. total_functions: total public functions containing this blocker
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import atomic, mkdir
from transfusion.crate_port import (
    PINNED_TOOLCHAIN,
    _copy_crate_disposable,
    _find_stage_root,
    _vendor_cache_key,
    default_vendor_cache_dir,
    vendor_cargo_deps,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE
from transfusion.rust_ir import (
    RUSTC_IR_RS,
    _INT_TYPES,
    _SCALARS,
    _is_fixed_array,
    parse_map_type,
    parse_option_type,
    parse_result_type,
    parse_set_type,
    parse_slice_type,
    parse_tuple_type,
    parse_vec_type,
)

def _extract_crate_irs(manifest_dir: Path, vendor_cache_dir: Path) -> list[dict[str, Any]]:
    manifest_dir = manifest_dir.resolve()
    with TemporaryDirectory(prefix="tf-blk-") as tmp:
        work = Path(tmp)
        vendor_dir = work / "vendor"
        ok, vendor_out = vendor_cargo_deps(manifest_dir, vendor_dir, image=DEFAULT_SANDBOX_IMAGE, vendor_cache_dir=vendor_cache_dir)
        if not ok:
            return []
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
        cargo_cfg = vendor_out.replace("/out/vendor", "/vendor") if "[source." in vendor_out else ""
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
                "RUSTC_BIN=\"$1\"\nshift\n"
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
        cmd = (
            "cp /tools/rustc_wrapper.sh /tmp/rustc_wrapper.sh && "
            "chmod +x /tmp/rustc_wrapper.sh && "
            "rustc /tools/rustc_ir.rs -o /tmp/rustc_ir && "
            "CARGO_TARGET_DIR=/tmp/ir_target RUSTC_WRAPPER=/tmp/rustc_wrapper.sh cargo check --offline --workspace --lib --bins"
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
                DEFAULT_SANDBOX_IMAGE, "sh", "-c", cmd,
            ],
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode != 0:
            return []
        irs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(ir_out_dir.glob("*.json"))]
        return [ir for ir in irs if ir.get("crate_type", "lib") == "lib"]


def _check_ty_blockers(ty: str, known_types: set[str], tparams: set[str], out: set[str]) -> None:
    if not ty or ty in ("()", "char", "usize", "isize") or ty in _SCALARS or ty in tparams:
        return
    if ty in ("String", "std::string::String", "alloc::string::String", "str", "&str"):
        return
    if ty in known_types:
        return
    if "::" in ty and ty.split("::")[-1] in known_types:
        return
    fa = _is_fixed_array(ty)
    if fa is not None:
        _check_ty_blockers(fa[0], known_types, tparams, out)
        return
    tp = parse_tuple_type(ty)
    if tp is not None:
        for e in tp:
            _check_ty_blockers(e, known_types, tparams, out)
        return
    for parser in (parse_option_type, parse_vec_type, parse_slice_type, parse_set_type):
        inner = parser(ty)
        if inner is not None:
            _check_ty_blockers(inner, known_types, tparams, out)
            return
    rp = parse_result_type(ty) or parse_map_type(ty)
    if rp is not None:
        _check_ty_blockers(rp[0], known_types, tparams, out)
        _check_ty_blockers(rp[1], known_types, tparams, out)
        return
    if ty.startswith("&mut "):
        _check_ty_blockers(ty[5:].strip(), known_types, tparams, out)
        return
    if ty.startswith("&"):
        _check_ty_blockers(ty[1:].strip(), known_types, tparams, out)
        return
    out.add(f"type:{ty}")


_KNOWN_METHODS = {
    "len", "is_empty", "starts_with", "ends_with", "contains", "strip_prefix", "strip_suffix",
    "trim_ascii", "as_str", "to_string", "to_owned", "push_str", "clear", "as_bytes", "is_ascii",
    "eq_ignore_ascii_case", "is_whitespace", "is_ascii_digit", "is_ascii_alphabetic",
    "is_ascii_alphanumeric", "is_ascii_whitespace", "contains_key", "get", "insert", "remove",
    "first", "last", "pop", "extend_from_slice", "as_ref", "to_le_bytes", "to_be_bytes",
    "into", "clone", "push", "as_slice", "copied", "cloned", "min", "max", "saturating_sub",
    "wrapping_mul", "wrapping_add", "wrapping_sub", "split_at", "count", "chars", "iter",
    "enumerate", "map", "filter", "fold", "any", "all", "find", "sum", "collect",
    "is_some", "is_none", "unwrap_or", "unwrap_or_else", "and_then", "or", "or_else",
    "ok_or", "ok_or_else", "is_ok", "is_err", "ok", "err", "map_err",
}

def _walk_body_blockers(node: Any, known_types: set[str], fn_map: set[str], tparams: set[str], out: set[str]) -> None:
    if isinstance(node, list):
        for x in node:
            _walk_body_blockers(x, known_types, fn_map, tparams, out)
        return
    if not isinstance(node, dict):
        return
    k = node.get("kind")
    if k == "unsupported":
        out.add(f"ir:{node.get('reason', 'unknown')[:60]}")
        return
    if k == "method_call":
        m = node.get("method", "")
        rty = node.get("recv", {}).get("ty", "").removeprefix("&mut ").removeprefix("&").split("<", 1)[0]
        if m not in _KNOWN_METHODS and f"{rty}.{m}" not in fn_map:
            out.add(f"method:{m}")
    if k == "call":
        callee = node.get("callee", {})
        if callee.get("kind") == "path":
            p = callee.get("path", "")
            norm = p.replace("::<T>", "").replace("::<K, V>", "")
            if (
                p not in fn_map
                and norm.replace("::", ".") not in fn_map
                and not norm.startswith(("Option::", "Result::", "std::option::", "std::result::", "core::option::", "core::result::"))
                and norm not in (
                    "std::string::String::from", "alloc::string::String::from", "String::from",
                    "std::convert::From::from", "core::convert::From::from",
                    "std::vec::Vec::new", "alloc::vec::Vec::new", "Vec::new",
                    "std::vec::Vec::with_capacity", "alloc::vec::Vec::with_capacity", "Vec::with_capacity",
                    "std::string::String::new", "alloc::string::String::new", "String::new",
                    "std::string::String::with_capacity", "alloc::string::String::with_capacity", "String::with_capacity",
                    "std::default::Default::default", "core::default::Default::default", "Default::default",
                    "std::cmp::min", "core::cmp::min", "std::cmp::max", "core::cmp::max",
                    "std::hint::must_use", "std::mem::swap", "core::mem::swap",
                    "std::vec::from_elem", "alloc::vec::from_elem", "std::vec::from_elem_global", "alloc::vec::from_elem_global",
                    "std::collections::HashMap::new", "std::collections::hash_map::HashMap::new", "HashMap::new",
                    "std::collections::HashSet::new", "std::collections::hash_set::HashSet::new", "HashSet::new",
                    "std::collections::HashMap::with_capacity", "std::collections::hash_map::HashMap::with_capacity",
                    "std::collections::HashSet::with_capacity", "std::collections::hash_set::HashSet::with_capacity",
                )
            ):
                parts = norm.split("::")
                if not (len(parts) >= 2 and f"{parts[-2]}.{parts[-1]}" in fn_map):
                    out.add(f"call:{norm}")
    if k == "cast":
        tgt = node.get("ty", "")
        if tgt not in _INT_TYPES and tgt != "f64" and tgt != "usize" and tgt != "isize":
            out.add(f"cast:{tgt}")
    if k == "break" and node.get("label"):
        out.add("labeled_break")
    if k == "continue" and node.get("label"):
        out.add("labeled_continue")
    if k == "addr_of" and node.get("mut"):
        # Note: allowed as recv of method_call, handled leniently
        pass
    if k == "repeat":
        fa = _is_fixed_array(node.get("ty", ""))
        if fa is not None and fa[1] > 256:
            out.add(f"repeat_gt_256:{fa[1]}")
    for v in node.values():
        if isinstance(v, (dict, list)):
            _walk_body_blockers(v, known_types, fn_map, tparams, out)


def analyze_ir(label: str, ir: dict[str, Any]) -> tuple[list[dict[str, Any]], Counter, Counter]:
    known_structs: set[str] = set()
    struct_blockers: dict[str, set[str]] = {}
    for st in ir.get("structs", []):
        if st.get("blocked_reason"):
            struct_blockers[st["name"]] = {f"struct_ir:{st['blocked_reason'][:70]}"}
        else:
            known_structs.add(st["name"])
    known_enums: set[str] = set()
    enum_blockers: dict[str, set[str]] = {}
    for en in ir.get("enums", []):
        if en.get("blocked_reason"):
            enum_blockers[en["name"]] = {f"enum_ir:{en['blocked_reason'][:70]}"}
        else:
            known_enums.add(en["name"])

    # Propagate field blockers on structs/enums
    for st in ir.get("structs", []):
        if st["name"] in struct_blockers:
            continue
        tps = {tp["name"] for tp in (st.get("type_params") or [])}
        fb: set[str] = set()
        for f in st.get("fields", []):
            _check_ty_blockers(f.get("ty", ""), known_structs | known_enums, tps, fb)
        if fb:
            struct_blockers[st["name"]] = fb
            known_structs.discard(st["name"])

    known_types = known_structs | known_enums
    fn_names: set[str] = set()
    for fn in ir.get("functions", []):
        fn_names.add(fn.get("path") or fn["name"])
        fn_names.add(fn["name"])
    for m in ir.get("methods", []):
        fn_names.add(f"{m['type']}.{m['name']}")

    # Map blocked_reason items
    all_fn_records: list[dict[str, Any]] = []
    single = Counter()
    total = Counter()

    def _handle(name: str, item: dict[str, Any], is_method: bool) -> None:
        if not item.get("public"):
            return
        bs: set[str] = set()
        br = item.get("blocked_reason")
        if br:
            bs.add(f"ir:{br[:80]}")
        if is_method:
            mt = item.get("type", "")
            if mt in struct_blockers:
                bs |= struct_blockers[mt]
            elif mt in enum_blockers:
                bs |= enum_blockers[mt]
            elif mt not in known_types:
                bs.add(f"type:{mt}")
        tps = {tp["name"] for tp in (item.get("type_params") or [])}
        for p in item.get("params", []):
            _check_ty_blockers(p.get("ty", ""), known_types, tps, bs)
        _check_ty_blockers(item.get("result", ""), known_types, tps, bs)
        if item.get("body"):
            _walk_body_blockers(item["body"], known_types, fn_names, tps, bs)
        if bs:
            all_fn_records.append({"crate": label, "fn": name, "blockers": sorted(bs)})
            for b in bs:
                total[b] += 1
            if len(bs) == 1:
                single[next(iter(bs))] += 1

    for fn in ir.get("functions", []):
        _handle(fn.get("path") or fn["name"], fn, False)
    for m in ir.get("methods", []):
        _handle(f"{m['type']}.{m['name']}", m, True)
    return all_fn_records, single, total


def main() -> int:
    vc = default_vendor_cache_dir()
    home = Path.home() / ".cache" / "transfusion"
    targets = [
        ("rewind", ROOT.parent / "rewind"),
        ("Spine/git-alternative", ROOT.parent.parent / "Spine" / "git-alternative"),
        ("adler2", home / "second-test-set" / "adler2-2.0.1"),
        ("fnv", home / "second-test-set" / "fnv-1.0.7"),
        ("strsim", home / "second-test-set" / "strsim-0.11.1"),
        ("hex", home / "second-test-set" / "hex-0.4.3"),
        ("semver", home / "second-test-set" / "semver-1.0.28"),
        ("crc32fast", home / "held-out-set" / "crc32fast-1.4.2"),
        ("siphasher", home / "held-out-set" / "siphasher-1.0.1"),
        ("percent-encoding", home / "held-out-set" / "percent-encoding-2.3.1"),
        ("itoa", home / "held-out-set" / "itoa-1.0.14"),
        ("fastrand", home / "held-out-set" / "fastrand-2.3.0"),
        ("seahash", home / "held-out-set-r27" / "seahash-4.1.0"),
        ("unicode-width", home / "held-out-set-r27" / "unicode-width-0.2.0"),
        ("subtle", home / "held-out-set-r27" / "subtle-2.6.1"),
        ("twox-hash", home / "held-out-set-r27" / "twox-hash-2.1.0"),
        ("byteorder", home / "held-out-set-r27" / "byteorder-1.5.0"),
    ]
    all_recs: list[dict[str, Any]] = []
    agg_single: Counter = Counter()
    agg_total: Counter = Counter()
    for label, path in targets:
        if not (path / "Cargo.toml").is_file():
            print(f"[skip] {label}: missing {path}", file=sys.stderr)
            continue
        print(f"[extract] {label}...", file=sys.stderr, flush=True)
        irs = _extract_crate_irs(path, vc)
        for ir in irs:
            recs, s, t = analyze_ir(f"{label}::{ir.get('crate', '')}", ir)
            all_recs.extend(recs)
            agg_single.update(s)
            agg_total.update(t)
    out = {
        "total_blocked_pub_fns_recorded": len(all_recs),
        "top_single_blocker_unlocks": agg_single.most_common(30),
        "top_total_blockers": agg_total.most_common(40),
        "records": all_recs,
    }
    out_path = ROOT / "docs" / "reports" / "round28_all_blockers.json"
    out_path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print("=== TOP SINGLE-BLOCKER UNLOCKS ===")
    for b, c in agg_single.most_common(20):
        print(f"  {c:4d}  {b}")
    print("=== TOP TOTAL BLOCKERS (across all pub fns) ===")
    for b, c in agg_total.most_common(25):
        print(f"  {c:4d}  {b}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
