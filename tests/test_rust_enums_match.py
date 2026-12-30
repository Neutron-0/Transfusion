"""Differential tests for Rust enums and match lowered via rustc_driver IR -> Blood."""
from __future__ import annotations

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.port import DEFAULT_SANDBOX_IMAGE, port_single_function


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


class RustEnumMatchTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_enum_variants_and_match_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-enum-ok-") as tmp:
            root = Path(tmp)
            src = root / "shapes.rs"
            src.write_text(
                "#[derive(Copy, Clone, PartialEq, Eq)]\n"
                "pub enum Shape {\n"
                "    Circle(i32),\n"
                "    Rect { w: i32, h: i32 },\n"
                "    Empty,\n"
                "}\n"
                "pub fn area_approx(s: Shape) -> i32 {\n"
                "    match s {\n"
                "        Shape::Circle(r) => r * r * 3,\n"
                "        Shape::Rect { w, h } => w * h,\n"
                "        Shape::Empty => 0,\n"
                "    }\n"
                "}\n"
                "pub fn shape_score(kind: i32, a: i32, b: i32) -> i32 {\n"
                "    let s = if kind == 0 {\n"
                "        Shape::Circle(a)\n"
                "    } else if kind == 1 {\n"
                "        Shape::Rect { w: a, h: b }\n"
                "    } else {\n"
                "        Shape::Empty\n"
                "    };\n"
                "    area_approx(s)\n"
                "}\n",
                encoding="utf-8",
            )
            res = port_single_function(
                src, root / "out", "shape_score",
                count=64, seed=99, low=-50, high=50,
            )
            self.assertEqual(res["status"], "verified", res)
            self.assertEqual(res["method"], "rustc_ir")
            self.assertEqual(res["cases_passed"], 64)
            self.assertIn("Shape", res["enums"])

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_match_guard_verifies_against_rust(self):
        with TemporaryDirectory(prefix="tf-enum-guard-") as tmp:
            root = Path(tmp)
            src = root / "guard.rs"
            src.write_text(
                "pub enum E { A(i32), B }\n"
                "pub fn check_guard(x: i32) -> i32 {\n"
                "    let e = E::A(x);\n"
                "    match e {\n"
                "        E::A(v) if v > 0 => v,\n"
                "        _ => 0,\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            res = port_single_function(src, root / "out", "check_guard", count=64)
            self.assertEqual(res["status"], "verified", res)
            self.assertEqual(res["cases_passed"], 64)
