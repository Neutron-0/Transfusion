"""Differential tests for Rust structs lowered via rustc_driver IR -> Blood."""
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


class RustStructTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_struct_construction_field_access_and_helper_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-struct-ok-") as tmp:
            root = Path(tmp)
            src = root / "geom.rs"
            src.write_text(
                "#[derive(Copy, Clone, PartialEq, Eq)]\n"
                "pub struct Point {\n"
                "    pub x: i32,\n"
                "    pub y: i32,\n"
                "}\n"
                "pub fn make_point(x: i32, y: i32) -> Point {\n"
                "    Point { x, y }\n"
                "}\n"
                "pub fn manhattan_sum(ax: i32, ay: i32, bx: i32, by: i32) -> i32 {\n"
                "    let a = make_point(ax, ay);\n"
                "    let b = Point { x: bx, y: by };\n"
                "    let dx = if a.x > b.x { a.x - b.x } else { b.x - a.x };\n"
                "    let dy = if a.y > b.y { a.y - b.y } else { b.y - a.y };\n"
                "    dx + dy\n"
                "}\n",
                encoding="utf-8",
            )
            res = port_single_function(
                src, root / "out", "manhattan_sum",
                count=64, seed=77, low=-200, high=200,
            )
            self.assertEqual(res["status"], "verified", res)
            self.assertEqual(res["method"], "rustc_ir")
            self.assertEqual(res["cases_passed"], 64)
            self.assertIn("Point", res["structs"])

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_unsupported_struct_field_is_blocked_with_reason(self):
        with TemporaryDirectory(prefix="tf-struct-bad-") as tmp:
            root = Path(tmp)
            src = root / "bad_struct.rs"
            src.write_text(
                "pub struct Named { pub p: std::path::PathBuf, pub val: i32 }\n"
                "pub fn get_val(v: i32) -> i32 {\n"
                "    let n = Named { p: std::path::PathBuf::new(), val: v };\n"
                "    n.val\n"
                "}\n",
                encoding="utf-8",
            )
            res = port_single_function(src, root / "out", "get_val", count=8)
            self.assertEqual(res["status"], "blocked", res)
            self.assertIn("Named", res["reason"])
