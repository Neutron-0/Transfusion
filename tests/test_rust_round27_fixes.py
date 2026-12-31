"""Tests for Round 27 generic fixes (multiple impl Trait params, local use items, etc.)."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.port import DEFAULT_SANDBOX_IMAGE, _run_in_sandbox
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood


def _has_sandbox() -> bool:
    import subprocess
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _has_sandbox()


class Round27GenericFixTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_multiple_impl_into_string_params(self) -> None:
        with TemporaryDirectory(prefix="tf-r27-impl-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "pub struct Msg { pub a: String, pub b: String }\n"
                "impl Msg {\n"
                "    pub fn new(a: impl Into<String>, b: impl Into<String>) -> Self {\n"
                "        Self { a: a.into(), b: b.into() }\n"
                "    }\n"
                "}\n"
                "pub fn bad_impl(x: impl Clone) -> bool { let _ = x; true }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("Msg.new", low["methods"], low)
            # Negative: unrelated impl Trait (Clone) stays blocked.
            self.assertNotIn("bad_impl", low["functions"])
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "multi_into" {\n'
                + '    let m = Msg.new("hi", "there")\n'
                + '    assert m.a == "hi" && m.b == "there"\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_local_use_item_allowed_local_static_blocked(self) -> None:
        with TemporaryDirectory(prefix="tf-r27-use-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub enum State { A, B, C }\n"
                "impl State {\n"
                "    pub fn can_go(&self, next: State) -> bool {\n"
                "        use State::*;\n"
                "        match self {\n"
                "            A => matches!(next, B),\n"
                "            B => matches!(next, C),\n"
                "            C => false,\n"
                "        }\n"
                "    }\n"
                "}\n"
                "pub fn uses_local_static(i: usize) -> u8 {\n"
                "    static T: [u8; 3] = [1, 2, 3];\n"
                "    T[i]\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("State.can_go", low["methods"], low)
            # Negative: local static item stays honestly blocked.
            self.assertNotIn("uses_local_static", low["functions"])
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "local_use" {\n'
                + '    assert State.can_go(.A, .B)\n'
                + '    assert !State.can_go(.A, .C)\n'
                + '    assert State.can_go(.B, .C)\n'
                + '    assert !State.can_go(.C, .A)\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)


if __name__ == "__main__":
    unittest.main()
