"""Differential tests for plain-projection &str returns and &mut/pointer blocking."""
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


class RustRefReturnTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_plain_str_field_projection_verified_against_rust_oracle(self):
        with TemporaryDirectory(prefix="tf-ref-ok-") as tmp:
            root = Path(tmp)
            src = root / "tool.rs"
            src.write_text(
                "pub struct Tool {\n"
                "    pub id: String,\n"
                "    pub name: String,\n"
                "}\n"
                "impl Tool {\n"
                "    pub fn id(&self) -> &str { &self.id }\n"
                "    pub fn name(&self) -> &str { &self.name }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("Tool.id", low["methods"], low)
            self.assertIn("Tool.name", low["methods"], low)

            odir = root / "oracle"
            odir.mkdir()
            (odir / "oracle.rs").write_text(
                src.read_text(encoding="utf-8")
                + '\nfn main() {\n'
                + '    let t1 = Tool { id: "".into(), name: "h\\u{00e9}llo\\u{4e16}\\u{754c}".into() };\n'
                + '    let t2 = Tool { id: "e\\u{0301}".into(), name: "\\u{1f680}\\u{1f389}".into() };\n'
                + '    println!("{}|{}|{}|{}", t1.id(), t1.name(), t2.id(), t2.name());\n'
                + '}\n',
                encoding="utf-8",
            )
            op = _run_in_sandbox(odir, "rustc oracle.rs -o oracle && ./oracle")
            self.assertEqual(op.returncode, 0, op.stderr)
            parts = op.stdout.strip().split("|")
            self.assertEqual(len(parts), 4)

            bdir = root / "blood"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "tool_refs" {\n'
                + f'    let t1 = Tool {{ id: {json.dumps(parts[0], ensure_ascii=False)}, name: {json.dumps(parts[1], ensure_ascii=False)} }}\n'
                + f'    let t2 = Tool {{ id: {json.dumps(parts[2], ensure_ascii=False)}, name: {json.dumps(parts[3], ensure_ascii=False)} }}\n'
                + f'    assert t1.id() == {json.dumps(parts[0], ensure_ascii=False)}\n'
                + f'    assert t1.name() == {json.dumps(parts[1], ensure_ascii=False)}\n'
                + f'    assert t2.id() == {json.dumps(parts[2], ensure_ascii=False)}\n'
                + f'    assert t2.name() == {json.dumps(parts[3], ensure_ascii=False)}\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_mut_ref_return_and_ptr_eq_are_blocked(self):
        with TemporaryDirectory(prefix="tf-ref-block-") as tmp:
            root = Path(tmp)
            src = root / "bad_ref.rs"
            src.write_text(
                "pub struct Holder { pub a: String, pub b: String, pub n: i32 }\n"
                "impl Holder {\n"
                "    pub fn mut_n(&mut self) -> &mut i32 { &mut self.n }\n"
                "    pub fn same_ptr(&self) -> bool { std::ptr::eq(&self.a, &self.b) }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertNotIn("Holder.mut_n", low["methods"])
            self.assertNotIn("Holder.same_ptr", low["methods"])
            reasons = {b["name"]: b["reason"] for b in low["blocked"]}
            self.assertIn("&mut", reasons["Holder.mut_n"])
            self.assertIn("ptr", reasons["Holder.same_ptr"])
