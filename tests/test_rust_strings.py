"""Differential tests for Blood str parity and structs with String fields."""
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


class RustStringFieldTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_blood_str_matches_rust_on_empty_emoji_combining_nonascii_and_long(self):
        with TemporaryDirectory(prefix="tf-str-par-") as tmp:
            root = Path(tmp)
            (root / "parity.rs").write_text(
                'fn main() {\n'
                '    let long = "a".repeat(10000);\n'
                '    let cases = ["", "hello", "h\\u{00e9}llo\\u{4e16}\\u{754c}", "e\\u{0301}", "\\u{1f680}\\u{1f389}", long.as_str()];\n'
                '    for s in cases {\n'
                '        println!("len={} eq_self={} lt_z={}", s.len(), s == s, s < "z");\n'
                '    }\n'
                '}\n',
                encoding="utf-8",
            )
            bdir = root / "bpkg"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "main.blood").write_text(
                'pub fn main() fails { std.sys.IoError } {\n'
                '    provide { std.sys.Host } {\n'
                '        let long_s = ""\n'
                '        let i: i32 = 0i32\n'
                '        while i < 10000i32 {\n'
                '            long_s = "${long_s}a"\n'
                '            i = i + 1i32\n'
                '        }\n'
                '        let cases = ["", "hello", "héllo世界", "e\u0301", "🚀🎉", long_s]\n'
                '        let j: u64 = 0u64\n'
                '        while j < cases.len() {\n'
                '            let s = cases[j].clone()\n'
                '            let l = s.len()\n'
                '            let eq = s == s\n'
                '            let lt = s < "z"\n'
                '            std.sys.Stdio.write_out(std.bytes.of_str("len=${l} eq_self=${eq} lt_z=${lt}\\n").view_of())?\n'
                '            j = j + 1u64\n'
                '        }\n'
                '    }\n'
                '}\n',
                encoding="utf-8",
            )
            proc = _run_in_sandbox(
                root,
                "rustc parity.rs -o r_par && ./r_par > r.txt && "
                "(cd bpkg && blood build main -o ../b_par) && ./b_par > b.txt && diff -u r.txt b.txt",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_struct_with_string_field_and_pure_methods_verified(self):
        with TemporaryDirectory(prefix="tf-str-field-") as tmp:
            root = Path(tmp)
            src = root / "tree.rs"
            src.write_text(
                "#[derive(Debug, Clone, PartialEq, Eq)]\n"
                "pub struct GitTreeEntry {\n"
                "    pub mode: u32,\n"
                "    pub name: String,\n"
                "}\n"
                "impl GitTreeEntry {\n"
                "    pub fn is_tree(&self) -> bool { self.mode == 0o040000 }\n"
                "    pub fn is_executable(&self) -> bool { self.mode == 0o100755 }\n"
                "    pub fn is_symlink(&self) -> bool { self.mode == 0o120000 }\n"
                "    pub fn is_submodule(&self) -> bool { self.mode == 0o160000 }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            for m in ("GitTreeEntry.is_tree", "GitTreeEntry.is_executable",
                      "GitTreeEntry.is_symlink", "GitTreeEntry.is_submodule"):
                self.assertIn(m, low["methods"], low)

            bdir = root / "bpkg"
            (bdir / "src").mkdir(parents=True)
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "src" / "lib.blood").write_text(
                low["blood_code"]
                + '\ntest "tree_entry" {\n'
                + '    let e = GitTreeEntry { mode: 33261u32, name: "run.sh" }\n'
                + '    assert e.is_executable()\n'
                + '    assert !e.is_tree()\n'
                + '    let d = GitTreeEntry { mode: 16384u32, name: "src" }\n'
                + '    assert d.is_tree()\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)
