#!/usr/bin/env python3
"""Reproduce the verified Rust-to-Blood count on Neutron-0/rewind."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.port import DEFAULT_SANDBOX_IMAGE, _run_in_sandbox, port_single_function
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood


def count_rewind_functions(rewind_root: Path) -> tuple[int, int]:
    """Return (prod_fns, test_fns) across all .rs files in rewind."""
    prod_fns, test_fns = 0, 0
    for p in sorted(rewind_root.rglob("*.rs")):
        lines = p.read_text(encoding="utf-8").splitlines()
        in_cfg_test = False
        cfg_depth = 0
        is_test_attr = False
        i = 0
        while i < len(lines):
            ln = lines[i].strip()
            if ln.startswith("#["):
                if "cfg(test)" in ln:
                    in_cfg_test = True
                    cfg_depth = 0
                elif ln.startswith("#[test]") or "::test]" in ln:
                    is_test_attr = True
                i += 1
                continue
            if in_cfg_test:
                cfg_depth += ln.count("{") - ln.count("}")
                if cfg_depth <= 0 and "}" in ln:
                    in_cfg_test = False
                if re.match(r"^(pub(\([^)]*\))?\s+)?(async\s+)?(unsafe\s+)?fn\s+", ln):
                    test_fns += 1
                    is_test_attr = False
                i += 1
                continue
            if re.match(r"^(pub(\([^)]*\))?\s+)?(async\s+)?(unsafe\s+)?fn\s+", ln):
                if is_test_attr:
                    test_fns += 1
                    is_test_attr = False
                else:
                    prod_fns += 1
            i += 1
    return prod_fns, test_fns


def _extract_enum_and_method(path: Path, enum_name: str, method_name: str) -> str:
    text = path.read_text(encoding="utf-8")
    em = re.search(rf"(pub enum {enum_name}\s*\{{.*?\n\}})", text, re.DOTALL)
    im = re.search(rf"(impl {enum_name}\s*\{{.*?\n\}})", text, re.DOTALL)
    assert em and im, f"missing {enum_name} in {path}"
    mm = re.search(
        rf"((?:pub\s+)?fn\s+{re.escape(method_name)}\s*\([^)]*\)[^{{]*\{{.*?\n    \}})",
        im.group(1), re.DOTALL,
    )
    impl_src = f"impl {enum_name} {{\n    {mm.group(1)}\n}}" if mm else im.group(1)
    return f"#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n{em.group(1)}\n\n{impl_src}\n"


def _verify_enum_method(
    name: str,
    rel_file: str,
    enum_name: str,
    method_name: str,
    variants: list[str],
    rewind_root: Path,
) -> dict[str, str]:
    slice_src = _extract_enum_and_method(rewind_root / rel_file, enum_name, method_name)
    with TemporaryDirectory(prefix=f"tf-rw-{enum_name}-") as tmp:
        root = Path(tmp)
        src = root / "slice.rs"
        src.write_text(slice_src, encoding="utf-8")
        ir = extract_rust_ir(src)
        lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
        key = f"{enum_name}.{method_name}"
        if key not in lowered["methods"]:
            reason = next((b["reason"] for b in lowered["blocked"] if b["name"] == key), "blocked")
            return {"name": name, "status": "blocked", "reason": reason}

        # Run original Rust in --network=none sandbox.
        odir = root / "oracle"
        odir.mkdir()
        calls = "\n".join(f'    println!("{{}}", {enum_name}::{v}.{method_name}());' for v in variants)
        (odir / "oracle.rs").write_text(slice_src + f"\nfn main() {{\n{calls}\n}}\n", encoding="utf-8")
        oproc = _run_in_sandbox(odir, "rustc oracle.rs -o oracle && ./oracle", image=DEFAULT_SANDBOX_IMAGE)
        if oproc.returncode != 0:
            return {"name": name, "status": "blocked", "reason": f"oracle failed: {oproc.stderr}"}
        expected = [ln.strip() for ln in oproc.stdout.splitlines() if ln.strip()]

        bdir = root / "blood"
        (bdir / "src").mkdir(parents=True)
        (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
        asserts = "\n".join(
            f"    assert {enum_name}.{v}.{method_name}() == {json.dumps(exp)}"
            for v, exp in zip(variants, expected)
        )
        (bdir / "src" / "lib.blood").write_text(
            lowered["blood_code"] + f'\ntest "verify_{enum_name}" {{\n{asserts}\n}}\n',
            encoding="utf-8",
        )
        bproc = _run_in_sandbox(bdir, "blood check && blood test", image=DEFAULT_SANDBOX_IMAGE)
        if bproc.returncode != 0:
            return {"name": name, "status": "blocked", "reason": f"blood failed: {bproc.stdout + bproc.stderr}"}
        return {"name": name, "status": "verified", "cases": str(len(variants))}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rewind", type=Path, default=ROOT.parent / "rewind")
    args = parser.parse_args()
    rewind_root = args.rewind.resolve()
    prod_fns, test_fns = count_rewind_functions(rewind_root)

    results = []
    # 1. Pure function: default_true
    with TemporaryDirectory(prefix="tf-rw-default_true-") as tmp:
        src = Path(tmp) / "default_true.rs"
        src.write_text("pub fn default_true() -> bool { true }\n", encoding="utf-8")
        r = port_single_function(src, Path(tmp) / "out", "default_true", inputs=[[]])
        results.append({"name": "workspace/validation.rs::default_true", "status": r["status"], "reason": r.get("reason", "")})

    # 2..8: Unit-enum &self impl methods
    enum_targets = [
        ("doctor.rs::HealthStatus::badge", "src/doctor.rs", "HealthStatus", "badge",
         ["Healthy", "Warning", "Error", "Unknown"]),
        ("integrations/model.rs::AgentKind::as_str", "src/integrations/model.rs", "AgentKind", "as_str",
         ["Codex", "ClaudeCode"]),
        ("task/model.rs::TaskStatus::as_str", "src/task/model.rs", "TaskStatus", "as_str",
         ["Running", "Completed", "Failed", "Interrupted"]),
        ("workspace/model.rs::WorkspaceHealthStatus::as_str", "src/workspace/model.rs", "WorkspaceHealthStatus", "as_str",
         ["Clean", "UnpromotedChanges", "UncommittedChanges", "LastTaskFailed", "PromotionConflict",
          "Promoted", "RecoveryRequired", "BrokenWorktree", "Removed"]),
        ("workspace/model.rs::WorkspaceState::as_str", "src/workspace/model.rs", "WorkspaceState", "as_str",
         ["Creating", "Ready", "Running", "Completed", "PromotionPending", "Promoted", "Failed", "Removed"]),
        ("workspace/validation.rs::ValidationStatus::as_str", "src/workspace/validation.rs", "ValidationStatus", "as_str",
         ["Running", "Passed", "Failed", "TimedOut", "Interrupted", "Stale", "Error"]),
        ("timeline/model.rs::TimelineEventType::as_str", "src/timeline/model.rs", "TimelineEventType", "as_str",
         ["TaskStarted", "TaskCompleted", "TaskFailed", "TaskInterrupted", "CheckpointCreated",
          "WorkspaceCreated", "WorkspacePromoted", "WorkspaceRemoved", "PromotionConflict",
          "PromotionFailed", "PromotionAborted", "RollbackApplied", "RollbackFailed",
          "RollbackAborted", "StoreVerification", "OperationInProgress", "ValidationPassed",
          "ValidationFailed", "ValidationStale"]),
    ]
    for label, rel, en, meth, vars_ in enum_targets:
        results.append(_verify_enum_method(label, rel, en, meth, vars_, rewind_root))

    # 9. snapshot/diff.rs::is_binary_content (&[u8] slice + RangeTo + contains(&0))
    with TemporaryDirectory(prefix="tf-rw-bin-") as tmp:
        root = Path(tmp)
        src = root / "diff.rs"
        src.write_text(
            "pub fn is_binary_content(data: &[u8]) -> bool {\n"
            "    let check_len = data.len().min(8000);\n"
            "    data[..check_len].contains(&0)\n"
            "}\n",
            encoding="utf-8",
        )
        ir = extract_rust_ir(src)
        low = lower_rust_ir_to_blood(ir, allow_enums=True)
        if "is_binary_content" not in low["functions"]:
            reason = next((b["reason"] for b in low["blocked"] if b["name"] == "is_binary_content"), "blocked")
            results.append({"name": "snapshot/diff.rs::is_binary_content", "status": "blocked", "reason": reason})
        else:
            odir = root / "oracle"
            odir.mkdir()
            (odir / "oracle.rs").write_text(
                src.read_text(encoding="utf-8")
                + '\nfn main() {\n'
                + '    println!("{:?}", is_binary_content(&[]));\n'
                + '    println!("{:?}", is_binary_content(&[65, 66, 67]));\n'
                + '    println!("{:?}", is_binary_content(&[65, 0, 67]));\n'
                + '}\n',
                encoding="utf-8",
            )
            oproc = _run_in_sandbox(odir, "rustc oracle.rs -o oracle && ./oracle", image=DEFAULT_SANDBOX_IMAGE)
            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "verify_bin" {\n'
                + '    assert !port_is_binary_content([])\n'
                + '    assert !port_is_binary_content([65u8, 66u8, 67u8])\n'
                + '    assert port_is_binary_content([65u8, 0u8, 67u8])\n'
                + '}\n',
                encoding="utf-8",
            )
            bproc = _run_in_sandbox(bdir, "blood check && blood test", image=DEFAULT_SANDBOX_IMAGE)
            if oproc.returncode == 0 and bproc.returncode == 0:
                results.append({"name": "snapshot/diff.rs::is_binary_content", "status": "verified", "cases": "3"})
            else:
                results.append({"name": "snapshot/diff.rs::is_binary_content", "status": "blocked",
                                "reason": f"verify failed: {bproc.stdout + bproc.stderr}"})

    # 10. Blocked: workspace/mod.rs::is_subpath (std::path::Path OS canonicalize unsupported)
    with TemporaryDirectory(prefix="tf-rw-subpath-") as tmp:
        src = Path(tmp) / "subpath.rs"
        src.write_text(
            "use std::path::Path;\n"
            "pub fn is_subpath(path: &Path, parent: &Path) -> bool {\n"
            "    if let (Ok(p), Ok(par)) = (path.canonicalize(), parent.canonicalize()) {\n"
            "        p.starts_with(par)\n"
            "    } else {\n"
            "        path.starts_with(parent)\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        ir = extract_rust_ir(src)
        low = lower_rust_ir_to_blood(ir, allow_enums=True)
        reason = next((b["reason"] for b in low["blocked"] if b["name"] == "is_subpath"), "blocked")
        results.append({"name": "workspace/mod.rs::is_subpath", "status": "blocked", "reason": reason})

    verified = sum(1 for r in results if r["status"] == "verified")
    for r in results:
        extra = f" ({r.get('reason') or r.get('cases', '') + ' variants'})"
        print(f"[{r['status'].upper():8s}] {r['name']}{extra}")
    print(f"\nVerified rewind functions: {verified}/{prod_fns} (test_fns={test_fns} excluded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
