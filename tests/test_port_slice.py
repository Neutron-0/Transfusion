"""Tests for deterministic Rust -> Blood single-function port slice."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.port import port_single_function


def _has_sandbox_and_rustc() -> bool:
    if shutil.which("rustc") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "r2b-e2e:latest"],
            capture_output=True, timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _has_sandbox_and_rustc()


class PortSliceTests(unittest.TestCase):
    @unittest.skipUnless(READY, "requires rustc and Docker r2b-e2e:latest")
    def test_correct_pure_rust_function_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-slice-ok-") as tmp:
            root = Path(tmp)
            src = root / "math.rs"
            src.write_text(
                "pub fn clamp_sum(a: i32, b: i32) -> i32 {\n"
                "    let s = a + b;\n"
                "    if s < 0 { 0 } else if s > 100 { 100 } else { s }\n"
                "}\n",
                encoding="utf-8",
            )
            res = port_single_function(
                src, root / "out", "clamp_sum",
                count=64, seed=123, low=-500, high=500,
            )
            self.assertEqual(res["status"], "verified", res)
            self.assertEqual(res["method"], "translator")
            self.assertEqual(res["oracle"], "rustc")
            self.assertEqual(res["cases_passed"], 64)
            self.assertTrue(res["not_covered"])

    @unittest.skipUnless(READY, "requires rustc and Docker r2b-e2e:latest")
    def test_deliberately_wrong_translation_is_rejected(self):
        with TemporaryDirectory(prefix="tf-slice-bad-") as tmp:
            root = Path(tmp)
            src = root / "math.rs"
            src.write_text(
                "pub fn clamp_sum(a: i32, b: i32) -> i32 {\n"
                "    let s = a + b;\n"
                "    if s < 0 { 0 } else if s > 100 { 100 } else { s }\n"
                "}\n",
                encoding="utf-8",
            )
            wrong_blood = (
                "pub fn port_clamp_sum(a: i32, b: i32) -> i32 {\n"
                "    if a == 0i32 && b == 0i32 { 0i32 } else { 42i32 }\n"
                "}\n"
            )
            res = port_single_function(
                src, root / "out", "clamp_sum",
                count=64, seed=123, low=-500, high=500,
                candidate_override=wrong_blood,
            )
            self.assertEqual(res["status"], "blocked", res)
            self.assertIn("failed sandbox verification against Rust oracle", res["reason"])

    def test_unsupported_function_is_blocked_with_reason(self):
        with TemporaryDirectory(prefix="tf-slice-unsup-") as tmp:
            root = Path(tmp)
            src = root / "async_fn.rs"
            src.write_text("pub async fn fetch(x: i32) -> i32 { x + 1 }\n", encoding="utf-8")
            res = port_single_function(src, root / "out", "fetch")
            self.assertEqual(res["status"], "blocked")
            self.assertIn("async", res["reason"])
