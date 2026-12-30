"""Tests for whole-Cargo-crate analysis, cross-module imports, and oracle verification."""
from __future__ import annotations

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic, mkdir
from transfusion.crate_port import evaluate_cargo_root, group_blocked_errors
from transfusion.port import DEFAULT_SANDBOX_IMAGE, PortCase, _verify_blood_package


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


class MultiFileCrateTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_multifile_crate_with_cross_module_imports_verifies_and_rejects_wrong(self):
        with TemporaryDirectory(prefix="tf-multicrate-") as tmp:
            root = Path(tmp) / "mini_crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "mini_crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "types.rs").write_text(
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub struct Pair { pub a: i32, pub b: i32 }\n\n"
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub enum Op { Add, Sub }\n",
                encoding="utf-8",
            )
            (root / "src" / "math.rs").write_text(
                "use crate::types::{Op, Pair};\n\n"
                "pub fn helper(x: i32) -> i32 {\n"
                "    x * 2\n"
                "}\n\n"
                "pub fn eval_pair(p: Pair, op: Op) -> i32 {\n"
                "    match op {\n"
                "        Op::Add => helper(p.a) + p.b,\n"
                "        Op::Sub => p.a - p.b,\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                "pub mod math;\npub mod types;\n",
                encoding="utf-8",
            )

            res = evaluate_cargo_root("mini_crate", root)
            self.assertEqual(res["total"], 2, res)
            self.assertEqual(res["verified"], 2, res)
            verified_names = {it["name"] for it in res["items"] if it["status"] == "verified"}
            self.assertEqual(verified_names, {"math::helper", "math::eval_pair"})

            # Deliberately wrong Blood implementation must be rejected against recorded oracle cases.
            wrong_pkg = Path(tmp) / "wrong_pkg"
            mkdir(wrong_pkg)
            atomic(wrong_pkg / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
            atomic(
                wrong_pkg / "port.blood",
                b"pub fn port_math__helper(x: i32) -> i32 {\n    x * 3i32\n}\n",
            )
            ok, diag = _verify_blood_package(
                wrong_pkg,
                "port_math__helper",
                ["i32"],
                "i32",
                [PortCase(args=[5], expected=10)],
            )
            self.assertFalse(ok)
            self.assertTrue(diag)

    def test_group_blocked_errors_separates_project_loading_and_unsupported(self):
        items = [
            {"crate": "c1", "file": "a.rs", "name": "f1", "status": "blocked", "category": "project_loading", "reason": "missing lib"},
            {"crate": "c1", "file": "a.rs", "name": "f2", "status": "blocked", "category": "project_loading", "reason": "missing lib"},
            {"crate": "c2", "file": "b.rs", "name": "g1", "status": "blocked", "category": "unsupported_feature", "reason": "generic function"},
            {"crate": "c2", "file": "b.rs", "name": "g2", "status": "verified", "cases_passed": 4},
        ]
        grouped = group_blocked_errors(items)
        self.assertEqual(len(grouped["project_loading"]), 1)
        self.assertEqual(grouped["project_loading"][0]["count"], 2)
        self.assertEqual(len(grouped["unsupported_feature"]), 1)
        self.assertEqual(grouped["unsupported_feature"][0]["count"], 1)
