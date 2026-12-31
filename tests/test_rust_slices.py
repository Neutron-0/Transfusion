"""Differential tests for &[u8] slices via rustc_driver IR -> Blood."""
from __future__ import annotations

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


class RustSliceTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_is_binary_content_byte_slice_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-u8-slice-") as tmp:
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
            self.assertIn("is_binary_content", low["functions"], low)

            # Record original Rust outputs in --network=none sandbox.
            odir = root / "oracle"
            odir.mkdir()
            (odir / "oracle.rs").write_text(
                src.read_text(encoding="utf-8")
                + '\nfn main() {\n'
                + '    println!("{:?}", is_binary_content(&[]));\n'
                + '    println!("{:?}", is_binary_content(&[65, 66, 67]));\n'
                + '    println!("{:?}", is_binary_content(&[65, 0, 67]));\n'
                + '    let long_text = vec![b\'a\'; 9000];\n'
                + '    println!("{:?}", is_binary_content(&long_text));\n'
                + '    let mut late_nul = vec![b\'a\'; 9000];\n'
                + '    late_nul[8500] = 0;\n'
                + '    println!("{:?}", is_binary_content(&late_nul));\n'
                + '}\n',
                encoding="utf-8",
            )
            oproc = _run_in_sandbox(odir, "rustc oracle.rs -o oracle && ./oracle")
            self.assertEqual(oproc.returncode, 0, oproc.stderr)
            expected = [ln.strip() for ln in oproc.stdout.splitlines() if ln.strip()]
            self.assertEqual(expected, ["false", "false", "true", "false", "false"])

            # Verify Blood package against recorded Rust outputs in --network=none sandbox.
            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "u8_slices" {\n'
                + '    assert !port_is_binary_content([])\n'
                + '    assert !port_is_binary_content([65u8, 66u8, 67u8])\n'
                + '    assert port_is_binary_content([65u8, 0u8, 67u8])\n'
                + '    let long_text = std.Vec.new<u8>()\n'
                + '    let i: u64 = 0u64\n'
                + '    while i < 9000u64 { long_text.push(97u8); i = i + 1u64 }\n'
                + '    assert !port_is_binary_content(long_text.view_of())\n'
                + '    long_text[8500u64] = 0u8\n'
                + '    assert !port_is_binary_content(long_text.view_of())\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_slice_starts_with_ends_with_uses_slice_equality(self):
        with TemporaryDirectory(prefix="tf-u8-pfx-") as tmp:
            root = Path(tmp)
            src = root / "pfx.rs"
            src.write_text(
                "pub fn sw(xs: &[u8], pre: &[u8]) -> bool { xs.starts_with(pre) }\n"
                "pub fn ew(xs: &[u8], suf: &[u8]) -> bool { xs.ends_with(suf) }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("sw", low["functions"], low)
            self.assertIn("ew", low["functions"], low)
            self.assertIn("==", low["blood_code"])
            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "pfx_sfx" {\n'
                + '    assert port_sw([], [])\n'
                + '    assert port_sw([1u8, 2u8, 3u8], [])\n'
                + '    assert !port_sw([], [1u8])\n'
                + '    assert port_sw([1u8, 2u8, 3u8], [1u8, 2u8])\n'
                + '    assert !port_sw([1u8, 2u8, 3u8], [1u8, 9u8])\n'
                + '    assert !port_sw([1u8, 2u8], [1u8, 2u8, 3u8])\n'
                + '    assert port_ew([], [])\n'
                + '    assert port_ew([1u8, 2u8, 3u8], [])\n'
                + '    assert !port_ew([], [3u8])\n'
                + '    assert port_ew([1u8, 2u8, 3u8], [2u8, 3u8])\n'
                + '    assert !port_ew([1u8, 2u8, 3u8], [2u8, 9u8])\n'
                + '    assert !port_ew([2u8, 3u8], [1u8, 2u8, 3u8])\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)
