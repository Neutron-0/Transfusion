"""Tests for deterministic Rust -> Blood single-function port slice."""
from __future__ import annotations

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from transfusion.core import Problem
from transfusion.port import DEFAULT_SANDBOX_IMAGE, port_single_function
from transfusion.rust_ir import count_crate_functions
from transfusion.translate_cases import cases as generate_cases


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


class PortSliceTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_correct_pure_rust_function_verified_in_sandbox_never_runs_on_host(self):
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
            # Prove host rustc is never used: even with shutil.which returning None,
            # both the Rust oracle and Blood verification run inside --network=none Docker.
            with mock.patch("shutil.which", return_value=None):
                res = port_single_function(
                    src, root / "out", "clamp_sum",
                    count=64, seed=123, low=-500, high=500,
                )
            self.assertEqual(res["status"], "verified", res)
            self.assertEqual(res["method"], "translator")
            self.assertEqual(res["oracle"], "rustc")
            self.assertEqual(res["cases_passed"], 64)
            self.assertTrue(res["not_covered"])

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_last_of_64_cases_wrong_is_rejected(self):
        with TemporaryDirectory(prefix="tf-slice-last-") as tmp:
            root = Path(tmp)
            src = root / "math.rs"
            src.write_text(
                "pub fn clamp_sum(a: i32, b: i32) -> i32 {\n"
                "    let s = a + b;\n"
                "    if s < 0 { 0 } else if s > 100 { 100 } else { s }\n"
                "}\n",
                encoding="utf-8",
            )
            batch, = generate_cases({"clamp_sum": {"params": ["i32", "i32"]}}, 64, 123, -500, 500)
            last_a, last_b = batch["inputs"][-1]
            # Exact for the first 63 cases; wrong ONLY on the 64th case.
            only_last_wrong = (
                "pub fn port_clamp_sum(a: i32, b: i32) -> i32 {\n"
                "    let s: i32 = a + b\n"
                "    let ans: i32 = if s < 0i32 { 0i32 } else if s > 100i32 { 100i32 } else { s }\n"
                f"    if a == {last_a}i32 && b == {last_b}i32 {{ ans + 1i32 }} else {{ ans }}\n"
                "}\n"
            )
            res = port_single_function(
                src, root / "out", "clamp_sum",
                count=64, seed=123, low=-500, high=500,
                candidate_override=only_last_wrong,
            )
            self.assertEqual(res["status"], "blocked", res)
            self.assertIn("failed sandbox verification against Rust oracle", res["reason"])

    def test_blocks_when_docker_unavailable(self):
        with TemporaryDirectory(prefix="tf-slice-nodocker-") as tmp:
            root = Path(tmp)
            src = root / "math.rs"
            src.write_text("pub fn inc(x: i32) -> i32 { x + 1 }\n", encoding="utf-8")
            with mock.patch("transfusion.port.subprocess.run", side_effect=OSError("no docker")):
                with self.assertRaisesRegex(Problem, "Docker sandbox unavailable"):
                    port_single_function(src, root / "out", "inc", count=4)

    def test_unsupported_function_is_blocked_with_reason(self):
        with TemporaryDirectory(prefix="tf-slice-unsup-") as tmp:
            root = Path(tmp)
            src = root / "async_fn.rs"
            src.write_text("pub async fn fetch(x: i32) -> i32 { x + 1 }\n", encoding="utf-8")
            res = port_single_function(src, root / "out", "fetch")
            self.assertEqual(res["status"], "blocked")
            self.assertIn("async", res["reason"])

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_source_mutation_changes_result_and_invalidates_old_port(self):
        with TemporaryDirectory(prefix="tf-slice-mut-") as tmp:
            root = Path(tmp)
            src = root / "calc.rs"
            src.write_text("pub fn add_scaled(a: i32, b: i32) -> i32 { a + b * 2 }\n", encoding="utf-8")
            orig = port_single_function(src, root / "out1", "add_scaled", count=16, seed=7, low=-50, high=50)
            self.assertEqual(orig["status"], "verified", orig)
            old_blood = (Path(orig["package"]) / "port.blood").read_text(encoding="utf-8")

            # Mutate the source function and prove:
            # 1) old Blood port is now rejected against the mutated Rust oracle
            # 2) re-porting the mutated source produces a different Blood implementation that verifies.
            src.write_text("pub fn add_scaled(a: i32, b: i32) -> i32 { a + b * 3 }\n", encoding="utf-8")
            stale = port_single_function(
                src, root / "out2", "add_scaled", count=16, seed=7, low=-50, high=50,
                candidate_override=old_blood,
            )
            self.assertEqual(stale["status"], "blocked", stale)
            self.assertIn("failed sandbox verification against Rust oracle", stale["reason"])

            updated = port_single_function(src, root / "out3", "add_scaled", count=16, seed=7, low=-50, high=50)
            self.assertEqual(updated["status"], "verified", updated)
            new_blood = (Path(updated["package"]) / "port.blood").read_text(encoding="utf-8")
            self.assertNotEqual(old_blood, new_blood)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_count_crate_functions_uses_compiler_ast(self):
        with TemporaryDirectory(prefix="tf-ast-cnt-") as tmp:
            root = Path(tmp)
            (root / "lib.rs").write_text(
                '// fn commented_out() {}\n'
                'pub fn real_free() -> &' + 'static str { "fn not_a_fn() {}" }\n'
                'pub struct S;\n'
                'impl S {\n'
                '    pub fn real_method(&self) -> i32 { 1 }\n'
                '}\n'
                '#[cfg(test)]\n'
                'mod tests {\n'
                '    fn helper() {}\n'
                '    #[test]\n'
                '    fn it_works() {}\n'
                '}\n',
                encoding="utf-8",
            )
            counts = count_crate_functions(root)
            self.assertEqual(counts["parse_errors"], [])
            self.assertEqual(counts["prod_fns"], 2, counts)
            self.assertEqual(counts["test_fns"], 2, counts)
