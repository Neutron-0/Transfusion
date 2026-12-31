from __future__ import annotations

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic, mkdir
from transfusion.port import (
    DEFAULT_SANDBOX_IMAGE,
    PortCase,
    _blood_literal,
    _rust_literal,
    _verify_blood_package,
    port_single_function,
)
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood


def _has_sandbox() -> bool:
    import subprocess
    try:
        return subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _has_sandbox()


class Stage1AuditTests(unittest.TestCase):
    def test_f64_literals_handle_nan_inf_neg_zero(self) -> None:
        self.assertEqual(_blood_literal(float("nan"), "f64"), "(0.0f64 / 0.0f64)")
        self.assertEqual(_blood_literal(float("inf"), "f64"), "(1.0f64 / 0.0f64)")
        self.assertEqual(_blood_literal(float("-inf"), "f64"), "(-1.0f64 / 0.0f64)")
        self.assertEqual(_blood_literal(-0.0, "f64"), "(-0.0f64)")
        self.assertEqual(_rust_literal(float("nan"), "f64"), "f64::NAN")
        self.assertEqual(_rust_literal(float("inf"), "f64"), "f64::INFINITY")
        self.assertEqual(_rust_literal(float("-inf"), "f64"), "f64::NEG_INFINITY")
        self.assertEqual(_rust_literal(-0.0, "f64"), "-0.0_f64")

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_f64_oracle_distinguishes_nan_and_neg_zero(self) -> None:
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "f64chk"\n    version: "0.1.0"\n}\n')
            atomic(
                pkg / "f64chk.blood",
                b"pub fn port_id(x: f64) -> f64 { x }\n",
            )
            ok_pos, diag_pos = _verify_blood_package(
                pkg, "port_id", ["f64"], "f64",
                [
                    PortCase(args=[float("nan")], expected=float("nan")),
                    PortCase(args=[-0.0], expected=-0.0),
                    PortCase(args=[0.0], expected=0.0),
                ],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok_pos, diag_pos)
            # Negative: +0.0 must NOT match -0.0
            ok_neg_z, _ = _verify_blood_package(
                pkg, "port_id", ["f64"], "f64",
                [PortCase(args=[0.0], expected=-0.0)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertFalse(ok_neg_z, "oracle must reject +0.0 when -0.0 is expected")
            # Negative: 0.0 must NOT match NaN
            ok_neg_nan, _ = _verify_blood_package(
                pkg, "port_id", ["f64"], "f64",
                [PortCase(args=[0.0], expected=float("nan"))],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertFalse(ok_neg_nan, "oracle must reject 0.0 when NaN is expected")

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_mixed_shift_and_bitwise_not(self) -> None:
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "m.rs"
            rs.write_text(
                "pub fn shl_mix(a: u8, b: u64) -> u8 { a << b }\n"
                "pub fn bnot_u32(x: u32) -> u32 { !x }\n"
                "pub fn lnot_bool(x: bool) -> bool { !x }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            code = low["blood_code"]
            self.assertIn("~x", code)
            self.assertIn("!x", code)
            self.assertIn("_sh >= 8u64", code)

            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "m"\n    version: "0.1.0"\n}\n')
            atomic(pkg / "m.blood", code.encode("utf-8"))
            ok, diag = _verify_blood_package(
                pkg, "port_shl_mix", ["u8", "u64"], "u8",
                [PortCase(args=[1, 3], expected=8), PortCase(args=[3, 7], expected=128)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok, diag)
            # Negative: shift by 256 must trap shift_out_of_bounds (not truncate to 0!)
            ok_ovf, diag_ovf = _verify_blood_package(
                pkg, "port_shl_mix", ["u8", "u64"], "u8",
                [PortCase(args=[3, 256], expected=3)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertFalse(ok_ovf)
            self.assertIn("shift_out_of_bounds", diag_ovf)

            ok_bnot, diag_bnot = _verify_blood_package(
                pkg, "port_bnot_u32", ["u32"], "u32",
                [PortCase(args=[11], expected=4294967284), PortCase(args=[0], expected=4294967295)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok_bnot, diag_bnot)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_custom_default_impl_not_zero_initialized(self) -> None:
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "d.rs"
            rs.write_text(
                "pub struct NonZeroDef { pub a: u16 }\n"
                "impl Default for NonZeroDef { fn default() -> Self { NonZeroDef { a: 1 } } }\n"
                "pub fn make_def() -> NonZeroDef { Default::default() }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            # Must call NonZeroDef.default() (returning a: 1u16), NEVER zero-init a: 0u16!
            self.assertIn("make_def", low["functions"])
            self.assertIn("NonZeroDef.default()", low["blood_code"])
            self.assertIn("1u16", low["blood_code"])
            self.assertNotIn("NonZeroDef { a: 0u16 }", low["blood_code"])

            # Positive: #[derive(Default)] IS allowed and lowers to default field values
            rs2 = Path(tmp) / "d2.rs"
            rs2.write_text(
                "#[derive(Default)]\n"
                "pub struct DerivedDef { pub a: u16, pub b: Option<u64> }\n"
                "pub fn make_derived() -> DerivedDef { DerivedDef::default() }\n",
                encoding="utf-8",
            )
            ir2 = extract_rust_ir(rs2, image=DEFAULT_SANDBOX_IMAGE)
            low2 = lower_rust_ir_to_blood(ir2)
            self.assertIn("make_derived", low2["functions"], low2["blocked"])

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_byte_slice_large_const_boundary_kills_mutant(self) -> None:
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "bin.rs"
            rs.write_text(
                "pub fn has_nul_prefix(data: &[u8]) -> bool {\n"
                "    let n = data.len().min(8000);\n"
                "    data[..n].contains(&0)\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            from transfusion.port import extract_ir_constants, generate_inputs_with_meta, record_rust_cases
            inputs, _ = generate_inputs_with_meta(["&[u8]"], {}, {}, 64, 42, -100, 100, constants=extract_ir_constants(ir))
            cases = record_rust_cases(rs, "has_nul_prefix", ["&[u8]"], "bool", inputs, image=DEFAULT_SANDBOX_IMAGE)
            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "bin"\n    version: "0.1.0"\n}\n')
            atomic(pkg / "bin.blood", low["blood_code"].encode("utf-8"))
            ok_base, diag_base = _verify_blood_package(
                pkg, low["functions"]["has_nul_prefix"]["symbol"], ["&[u8]"], "bool", cases,
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok_base, diag_base)
            # Now mutate 8000 -> 7999 and confirm the harness rejects the mutant!
            mut_code = low["blood_code"].replace("8000u64", "7999u64")
            self.assertNotEqual(mut_code, low["blood_code"])
            atomic(pkg / "bin.blood", mut_code.encode("utf-8"))
            ok_mut, _ = _verify_blood_package(
                pkg, low["functions"]["has_nul_prefix"]["symbol"], ["&[u8]"], "bool", cases,
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertFalse(ok_mut, "mutated 8000 -> 7999 must be rejected by oracle")

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_identity_int_and_usize_casts_lower_cleanly(self) -> None:
        # Regression from Stage 1 differential fuzz seeds 3067, 3089, 3102:
        # `u64 as u64` and `usize as u64` previously emitted `.to_u64()` which Blood rejects.
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "idcast.rs"
            rs.write_text(
                "pub fn id_u64(a: u64) -> u64 { a + (a as u64) }\n"
                "pub fn usize_to_u64(xs: &[u8]) -> u64 { xs.len() as u64 }\n"
                "pub fn isize_to_i64(x: isize) -> i64 { x as i64 }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            code = low["blood_code"]
            self.assertNotIn(".to_u64()", code)
            self.assertNotIn(".to_i64()", code)
            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "idcast"\n    version: "0.1.0"\n}\n')
            atomic(pkg / "idcast.blood", code.encode("utf-8"))
            ok1, d1 = _verify_blood_package(
                pkg, "port_id_u64", ["u64"], "u64",
                [PortCase(args=[0], expected=0), PortCase(args=[7], expected=14)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok1, d1)
            ok2, d2 = _verify_blood_package(
                pkg, "port_usize_to_u64", ["&[u8]"], "u64",
                [PortCase(args=[[]], expected=0), PortCase(args=[[1, 2, 3]], expected=3)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok2, d2)
            ok3, d3 = _verify_blood_package(
                pkg, "port_isize_to_i64", ["isize"], "i64",
                [PortCase(args=[-5], expected=-5), PortCase(args=[42], expected=42)],
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok3, d3)

    def test_shift_width_boundaries_generated_beyond_default_range(self) -> None:
        # Regression from Stage 1 mutation audit on Adler32.{from_checksum,checksum}:
        # With low=-100, high=100, `sum >> 16` never saw values >= 65536, so `16 -> 15` survived.
        from transfusion.port import extract_ir_shift_widths, generate_inputs_with_meta
        fake_ir = {
            "kind": "bin",
            "op": ">>",
            "left": {"kind": "var", "name": "sum", "ty": "u32"},
            "right": {"kind": "lit", "ty": "i32", "value": 16},
            "ty": "u32",
        }
        sw = extract_ir_shift_widths(fake_ir)
        self.assertEqual(sw, [16])
        rows, _ = generate_inputs_with_meta(
            ["u32"], {}, {}, 64, 42, -100, 100, shift_widths=sw,
        )
        vals = {r[0] for r in rows}
        self.assertIn(65535, vals)
        self.assertIn(65536, vals)
        self.assertIn(65537, vals)


if __name__ == "__main__":
    unittest.main()
