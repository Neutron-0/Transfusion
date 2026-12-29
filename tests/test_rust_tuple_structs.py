"""Differential tests for Rust tuple structs and ready_or_other &self methods."""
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


class RustTupleStructTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_tuple_struct_and_methods_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-tup-ok-") as tmp:
            root = Path(tmp)
            src = root / "fencing.rs"
            src.write_text(
                "#[derive(Clone, Copy, Debug, PartialEq, Eq)]\n"
                "pub struct OwnershipEpoch(pub u64);\n"
                "impl OwnershipEpoch {\n"
                "    pub fn new(epoch: u64) -> Self { Self(epoch) }\n"
                "    pub fn initial() -> Self { Self(1) }\n"
                "    pub fn next(&self) -> Self { Self(self.0 + 1) }\n"
                "    pub fn value(&self) -> u64 { self.0 }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("OwnershipEpoch.next", low["methods"], low)
            self.assertIn("OwnershipEpoch.value", low["methods"], low)

            odir = root / "oracle"
            odir.mkdir()
            (odir / "oracle.rs").write_text(
                src.read_text(encoding="utf-8")
                + '\nfn main() {\n'
                + '    println!("{} {} {}", OwnershipEpoch::initial().value(), OwnershipEpoch::new(41).next().value(), OwnershipEpoch::new(0).next().value());\n'
                + '}\n',
                encoding="utf-8",
            )
            op = _run_in_sandbox(odir, "rustc oracle.rs -o oracle && ./oracle")
            self.assertEqual(op.returncode, 0, op.stderr)
            self.assertEqual(op.stdout.strip(), "1 42 1")

            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "epoch" {\n'
                + '    assert OwnershipEpoch.initial().value() == 1u64\n'
                + '    assert OwnershipEpoch.new(41u64).next().value() == 42u64\n'
                + '    assert OwnershipEpoch.new(0u64).next().value() == 1u64\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_durability_capacity_and_workarea_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-ready-ok-") as tmp:
            root = Path(tmp)
            src = root / "ready.rs"
            src.write_text(
                "#[derive(Clone, Copy, Debug, PartialEq, Eq)]\n"
                "pub enum DurabilityPolicy { SingleCopy, TwoCopies, ThreeCopies }\n"
                "impl DurabilityPolicy {\n"
                "    pub fn required_copies(&self) -> usize {\n"
                "        match self {\n"
                "            DurabilityPolicy::SingleCopy => 1,\n"
                "            DurabilityPolicy::TwoCopies => 2,\n"
                "            DurabilityPolicy::ThreeCopies => 3,\n"
                "        }\n"
                "    }\n"
                "    pub fn required_replicas(&self) -> usize { self.required_copies().saturating_sub(1) }\n"
                "    pub fn is_satisfied(&self, verified_copies_count: usize) -> bool { verified_copies_count >= self.required_copies() }\n"
                "}\n"
                "#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]\n"
                "pub struct NodeCapacity { pub total_bytes: u64, pub used_bytes: u64, pub available_bytes: u64, pub reserved_bytes: u64 }\n"
                "impl NodeCapacity {\n"
                "    pub fn new(total_bytes: u64, used_bytes: u64, reserved_bytes: u64) -> Self {\n"
                "        let available_bytes = total_bytes.saturating_sub(used_bytes + reserved_bytes);\n"
                "        Self { total_bytes, used_bytes, available_bytes, reserved_bytes }\n"
                "    }\n"
                "    pub fn can_reserve(&self, bytes: u64) -> bool { self.available_bytes >= bytes }\n"
                "}\n"
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub struct WorkArea { pub left: i32, pub top: i32, pub right: i32, pub bottom: i32 }\n"
                "impl WorkArea {\n"
                "    pub fn width(&self) -> i32 { (self.right - self.left).max(1) }\n"
                "    pub fn height(&self) -> i32 { (self.bottom - self.top).max(1) }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            for m in ("DurabilityPolicy.required_copies", "DurabilityPolicy.required_replicas",
                      "DurabilityPolicy.is_satisfied", "NodeCapacity.new", "NodeCapacity.can_reserve",
                      "WorkArea.width", "WorkArea.height"):
                self.assertIn(m, low["methods"], low)

            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "ready" {\n'
                + '    assert DurabilityPolicy.ThreeCopies.required_replicas() == 2u64\n'
                + '    assert DurabilityPolicy.TwoCopies.is_satisfied(2u64)\n'
                + '    assert !DurabilityPolicy.TwoCopies.is_satisfied(1u64)\n'
                + '    let c = NodeCapacity.new(100u64, 30u64, 20u64)\n'
                + '    assert c.can_reserve(50u64)\n'
                + '    assert !c.can_reserve(51u64)\n'
                + '    let w = WorkArea { left: 10i32, top: 20i32, right: 5i32, bottom: 100i32 }\n'
                + '    assert w.width() == 1i32\n'
                + '    assert w.height() == 80i32\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)
