"""Stage 2 blocker-fix regression tests (Round 28): exact str methods, integer/byte ops, etc."""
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


class Round28BlockerFixTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_exact_str_replace_trim_matches_and_lines(self) -> None:
        with TemporaryDirectory(prefix="tf-r28-str-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "pub fn norm_path(s: &str) -> String {\n"
                "    s.replace('\\\\', \"/\")\n"
                "}\n"
                "pub fn rep_str(s: &str, a: &str, b: &str) -> String {\n"
                "    s.replace(a, b)\n"
                "}\n"
                "pub fn strip_slashes(s: &str) -> String {\n"
                "    s.trim_end_matches('/').trim_start_matches('/').to_string()\n"
                "}\n"
                "pub fn count_lines(s: &str) -> usize {\n"
                "    let mut n: usize = 0;\n"
                "    for (_i, _ln) in s.lines().enumerate() {\n"
                "        n += 1;\n"
                "    }\n"
                "    n\n"
                "}\n"
                "pub fn dyn_char_rep(s: &str, c: char) -> String {\n"
                "    s.replace(c, \"?\")\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            for name in ("norm_path", "rep_str", "strip_slashes", "count_lines"):
                self.assertIn(name, low["functions"], low)
            # Negative: dynamic char variable pattern stays blocked (not silently mislowered)
            self.assertNotIn("dyn_char_rep", low["functions"])

            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "r28_str" {\n'
                + '    assert port_norm_path("a\\\\b\\\\c") == "a/b/c"\n'
                + '    assert port_rep_str("hi", "", "-") == "-h-i-"\n'
                + '    assert port_rep_str("aaa", "aa", "b") == "ba"\n'
                + '    assert port_rep_str("hé🦀", "", "-") == "-h-é-🦀-"\n'
                + '    assert port_strip_slashes("///a/b///") == "a/b"\n'
                + '    assert port_strip_slashes("///") == ""\n'
                + '    assert port_strip_slashes("🦀") == "🦀"\n'
                + '    assert port_strip_slashes("/hé/") == "hé"\n'
                + '    assert port_count_lines("") == 0u64\n'
                + '    assert port_count_lines("\\n") == 1u64\n'
                + '    assert port_count_lines("a\\nb\\r\\nc\\n") == 3u64\n'
                + '    assert port_count_lines("a\\n\\nb") == 3u64\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_concrete_owned_non_copy_params_marked_move(self) -> None:
        with TemporaryDirectory(prefix="tf-r28-move-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "#[derive(Debug, Clone, PartialEq, Eq)]\n"
                "pub struct Boxed {\n"
                "    pub tag: Option<String>,\n"
                "    pub buf: Vec<u8>,\n"
                "}\n"
                "impl Boxed {\n"
                "    pub fn new(tag: Option<String>, buf: Vec<u8>) -> Self {\n"
                "        Self { tag, buf }\n"
                "    }\n"
                "    pub fn into_buf(self) -> Vec<u8> {\n"
                "        self.buf\n"
                "    }\n"
                "    pub fn buf_len(&self) -> usize {\n"
                "        self.buf.len()\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            self.assertIn("Boxed.new", low["methods"])
            self.assertEqual(low["methods"]["Boxed.new"]["moved_params"], [True, True])
            self.assertEqual(low["methods"]["Boxed.into_buf"]["moved_params"], [True])
            # Borrowed &self method must NOT be marked move
            self.assertEqual(low["methods"]["Boxed.buf_len"]["moved_params"], [False])
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "move_concrete" {\n'
                + '    let v = Vec.new<u8>()\n'
                + '    v.push(42u8)\n'
                + '    let b = Boxed.new(move .Some("ok"), move v)\n'
                + '    assert b.buf_len() == 1u64\n'
                + '    let out = Boxed.into_buf(move b)\n'
                + '    assert out.len() == 1u64\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_int_endian_and_rotate_methods(self) -> None:
        with TemporaryDirectory(prefix="tf-r28-bits-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "pub fn le64(x: u64) -> u64 { x.to_le() }\n"
                "pub fn be64(x: u64) -> u64 { x.to_be() }\n"
                "pub fn sw32(x: u32) -> u32 { x.swap_bytes() }\n"
                "pub fn rotl64(x: u64, n: u32) -> u64 { x.rotate_left(n) }\n"
                "pub fn rotr8(x: u8, n: u32) -> u8 { x.rotate_right(n) }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            for name in ("le64", "be64", "sw32", "rotl64", "rotr8"):
                self.assertIn(name, low["functions"], low)
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "bits" {\n'
                + '    assert port_le64(0x0102030405060708u64) == 0x0102030405060708u64\n'
                + '    assert port_be64(0x0102030405060708u64) == 0x0807060504030201u64\n'
                + '    assert port_sw32(0x11223344u32) == 0x44332211u32\n'
                + '    assert port_rotl64(1u64, 68u32) == 16u64\n'
                + '    assert port_rotr8(0x81u8, 9u32) == 0xc0u8\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_char_strip_signed_sat_sub_and_vec_retain(self) -> None:
        with TemporaryDirectory(prefix="tf-r28-f7-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "pub fn strip_star(s: &str) -> bool { s.strip_suffix('*').is_some() }\n"
                "pub fn ssub_i64(a: i64, b: i64) -> i64 { a.saturating_sub(b) }\n"
                "pub fn drop_val(v: &mut Vec<i32>, target: i32) -> usize {\n"
                "    v.retain(|x| *x != target);\n"
                "    v.len()\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            for name in ("strip_star", "ssub_i64", "drop_val"):
                self.assertIn(name, low["functions"], low)
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "f7" {\n'
                + '    assert port_strip_star("feat/*")\n'
                + '    assert !port_strip_star("main")\n'
                + '    assert port_ssub_i64(-9223372036854775807i64 - 1i64, 1i64) == (-9223372036854775807i64 - 1i64)\n'
                + '    assert port_ssub_i64(9223372036854775807i64, -1i64) == 9223372036854775807i64\n'
                + '    assert port_ssub_i64(10i64, 3i64) == 7i64\n'
                + '    let v = Vec.new<i32>()\n'
                + '    v.push(1i32); v.push(2i32); v.push(1i32); v.push(3i32)\n'
                + '    assert port_drop_val(mut v, 1i32) == 2u64\n'
                + '    assert v.len() == 2u64\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_char_is_control_str_find_and_vec_extend(self) -> None:
        with TemporaryDirectory(prefix="tf-r28-f8-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "pub fn has_ctl(s: &str) -> bool { s.chars().any(|c| c.is_control()) }\n"
                "pub fn find_lt(s: &str) -> Option<usize> { s.find('<') }\n"
                "pub fn find_str(s: &str, p: &str) -> Option<usize> { s.find(p) }\n"
                "pub fn concat_vecs(mut a: Vec<u8>, b: Vec<u8>) -> Vec<u8> {\n"
                "    a.extend(b);\n"
                "    a\n"
                "}\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            for name in ("has_ctl", "find_lt", "find_str", "concat_vecs"):
                self.assertIn(name, low["functions"], low)
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                low["blood_code"]
                + '\ntest "f8" {\n'
                + '    assert port_has_ctl("a\\nb")\n'
                + '    assert port_has_ctl("\\u{007f}")\n'
                + '    assert port_has_ctl("\\u{009f}")\n'
                + '    assert !port_has_ctl("\\u{00a0}hello")\n'
                + '    assert !port_has_ctl(" ~")\n'
                + '    assert match port_find_lt("a < b") { .Some(i) => i == 2u64, .None => false, }\n'
                + '    assert match port_find_lt("🦀") { .Some(_) => false, .None => true, }\n'
                + '    assert match port_find_str("hi", "") { .Some(i) => i == 0u64, .None => false, }\n'
                + '    assert match port_find_str("héllo", "é") { .Some(i) => i == 1u64, .None => false, }\n'
                + '    assert match port_find_str("🦀x", "x") { .Some(i) => i == 4u64, .None => false, }\n'
                + '    let v1 = Vec.new<u8>(); v1.push(1u8)\n'
                + '    let v2 = Vec.new<u8>(); v2.push(2u8); v2.push(3u8)\n'
                + '    let v3 = port_concat_vecs(move v1, move v2)\n'
                + '    assert v3.len() == 3u64\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_constant_in_range_shift_folds_while_dynamic_stays_checked(self) -> None:
        with TemporaryDirectory(prefix="tf-r28-shfold-") as tmp:
            root = Path(tmp)
            src = root / "lib.rs"
            src.write_text(
                "pub fn shr_const(x: u32) -> u32 { x >> 16i32 }\n"
                "pub fn shl_dyn(x: u32, n: u8) -> u32 { x << n }\n",
                encoding="utf-8",
            )
            ir = extract_rust_ir(src)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)
            code = low["blood_code"]
            # Constant in-range shift omits the dead guard
            self.assertIn("(x >> 16u32)", code)
            # Dynamic mixed-width shift keeps the bounds-checked trap guard
            self.assertIn("_sh >= 32u8", code)
            bdir = root / "b"
            bdir.mkdir()
            (bdir / "package.blood").write_text('Package {\n    name: "p"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (bdir / "p.blood").write_text(
                code
                + '\ntest "shfold" {\n'
                + '    assert port_shr_const(0x12345678u32) == 0x1234u32\n'
                + '    assert port_shl_dyn(1u32, 4u8) == 16u32\n'
                + '}\n',
                encoding="utf-8",
            )
            bp = _run_in_sandbox(bdir, "blood check && blood test")
            self.assertEqual(bp.returncode, 0, bp.stdout + bp.stderr)


if __name__ == "__main__":
    unittest.main()
