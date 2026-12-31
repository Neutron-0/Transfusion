"""Tests for loops, mutation, early return, and overflow behavior in rustc_driver -> Blood."""
from __future__ import annotations

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.port import DEFAULT_SANDBOX_IMAGE, _run_in_sandbox, port_single_function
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


class RustLoopsOverflowTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_while_loop_mutation_and_return_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-loop-ok-") as tmp:
            root = Path(tmp)
            src = root / "gcd.rs"
            src.write_text(
                "pub fn gcd(mut a: i64, mut b: i64) -> i64 {\n"
                "    if a < 0 { a = -a; }\n"
                "    if b < 0 { b = -b; }\n"
                "    while b != 0 {\n"
                "        let t = a % b;\n"
                "        a = b;\n"
                "        b = t;\n"
                "    }\n"
                "    a\n"
                "}\n",
                encoding="utf-8",
            )
            res = port_single_function(src, root / "out", "gcd", count=64, seed=11, low=-5000, high=5000)
            self.assertEqual(res["status"], "verified", res)
            self.assertEqual(res["cases_passed"], 64)

            # Also verify the rustc_driver IR path directly on while + mut + AssignOp.
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("gcd", low["functions"], low)
            bdir = root / "ir_check"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"] + '\ntest "gcd" {\n    assert port_gcd(48i64, 18i64) == 6i64\n    assert port_gcd(-21i64, 14i64) == 7i64\n}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_overflow_traps_in_both_rust_release_and_blood_release(self):
        with TemporaryDirectory(prefix="tf-ovf-") as tmp:
            root = Path(tmp)
            src = root / "ovf.rs"
            src.write_text(
                "pub fn add_i32(a: i32, b: i32) -> i32 { a + b }\n",
                encoding="utf-8",
            )
            # 1. Verify normal inputs match.
            res = port_single_function(src, root / "out", "add_i32", inputs=[[10, 20], [-5, 5]])
            self.assertEqual(res["status"], "verified", res)

            # 2. Verify overflow traps in Rust release (-C overflow-checks=yes) and Blood release.
            odir = root / "ro"
            odir.mkdir()
            (odir / "main.rs").write_text(
                "pub fn add_i32(a: i32, b: i32) -> i32 { a + b }\n"
                "fn main() { println!(\"{}\", add_i32(std::hint::black_box(i32::MAX), std::hint::black_box(1))); }\n",
                encoding="utf-8",
            )
            rp = _run_in_sandbox(odir, "rustc -C opt-level=3 -C overflow-checks=yes main.rs -o r && ./r")
            self.assertNotEqual(rp.returncode, 0)

            bdir = root / "bo"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "ovf"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "main.blood").write_text(
                "pub fn add_i32(a: i32, b: i32) -> i32 { a + b }\n"
                "pub fn main() -> u8 {\n"
                "    let x = add_i32(2147483647i32, 1i32)\n"
                "    if x == 0i32 { 0u8 } else { 1u8 }\n"
                "}\n",
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood build main --release --opt 3 -o b && ./b")
            self.assertNotEqual(bp.returncode, 0)
