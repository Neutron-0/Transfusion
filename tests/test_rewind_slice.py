"""Differential tests for Rust impl methods, &self borrows, and rewind slices."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.port import DEFAULT_SANDBOX_IMAGE, _run_in_sandbox
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood


def _has_sandbox() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _has_sandbox()


class RewindSliceTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_impl_method_with_shared_self_borrow_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-impl-ok-") as tmp:
            root = Path(tmp)
            src = root / "status.rs"
            src.write_text(
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub enum HealthStatus {\n"
                "    Healthy,\n"
                "    Warning,\n"
                "    Error,\n"
                "    Unknown,\n"
                "}\n"
                "impl HealthStatus {\n"
                "    pub fn badge(&self) -> &'static str {\n"
                "        match self {\n"
                "            HealthStatus::Healthy => \"[OK]\",\n"
                "            HealthStatus::Warning => \"[WARN]\",\n"
                "            HealthStatus::Error => \"[ERROR]\",\n"
                "            HealthStatus::Unknown => \"[?]\",\n"
                "        }\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("HealthStatus.badge", lowered["methods"], lowered)

            # Record original Rust outputs in --network=none sandbox.
            oracle_rs = (
                src.read_text(encoding="utf-8")
                + "\nfn main() {\n"
                + "    for v in [HealthStatus::Healthy, HealthStatus::Warning, HealthStatus::Error, HealthStatus::Unknown] {\n"
                + "        println!(\"{}\", v.badge());\n"
                + "    }\n"
                + "}\n"
            )
            odir = root / "oracle"
            odir.mkdir()
            (odir / "oracle.rs").write_text(oracle_rs, encoding="utf-8")
            oproc = _run_in_sandbox(odir, "rustc oracle.rs -o oracle && ./oracle")
            self.assertEqual(oproc.returncode, 0, oproc.stderr)
            expected = [ln.strip() for ln in oproc.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(expected), 4)

            # Verify Blood package against recorded Rust outputs in --network=none sandbox.
            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            variants = ["HealthStatus.Healthy", "HealthStatus.Warning", "HealthStatus.Error", "HealthStatus.Unknown"]
            asserts = "\n".join(
                f"    assert {v}.badge() == {json.dumps(exp)}"
                for v, exp in zip(variants, expected)
            )
            (bdir / "src" / "lib.blood").write_text(
                lowered["blood_code"] + '\ntest "oracle_badge" {\n' + asserts + "\n}\n",
                encoding="utf-8",
            )
            bproc = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bproc.returncode, 0, bproc.stdout + bproc.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_os_path_function_is_blocked_with_reason(self):
        with TemporaryDirectory(prefix="tf-path-block-") as tmp:
            root = Path(tmp)
            src = root / "subpath.rs"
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
            lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertNotIn("is_subpath", lowered["functions"])
            self.assertTrue(any(b["name"] == "is_subpath" for b in lowered["blocked"]))
