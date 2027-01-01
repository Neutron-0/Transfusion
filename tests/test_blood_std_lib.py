"""Compile and execute the Blood std support library inside Docker against expected Rust semantics."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
STD_LIB = ROOT / "src" / "transfusion" / "runtime" / "rust_std.blood"
IMAGE = "tf-sandbox-clean:latest"


def _has_sandbox() -> bool:
    if not shutil.which("docker"):
        return False
    p = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, text=True)
    return p.returncode == 0


DRIVER_MAIN = """
pub fn main() -> u8 {
    // 1. RangeInclusive
    let r = _tf_range_inclusive_new(3u64, 5u64);
    if !_tf_range_inclusive_contains(r, 3u64) { return 1u8; }
    if !_tf_range_inclusive_contains(r, 5u64) { return 2u8; }
    if _tf_range_inclusive_contains(r, 6u64) { return 3u8; }

    // 2. Ordering
    match _tf_cmp_i64(-1i64, 2i64) { Ordering.Less => {}, _ => { return 4u8; } }
    match _tf_cmp_u64(9u64, 9u64) { Ordering.Equal => {}, _ => { return 5u8; } }
    match _tf_cmp_i64(5i64, 1i64) { Ordering.Greater => {}, _ => { return 6u8; } }

    // 3. split_once / strip_prefix / strip_suffix
    match _tf_str_split_once("a=b=c", "=") {
        .Some { value } => {
            if value.0 != "a" || value.1 != "b=c" { return 7u8; }
        }
        .None => { return 8u8; }
    }
    match _tf_str_split_once("abc", "=") {
        .None => {},
        .Some { .. } => { return 9u8; }
    }
    match _tf_str_strip_prefix("0xdead", "0x") {
        .Some { value } => { if value != "dead" { return 10u8; } }
        .None => { return 11u8; }
    }
    match _tf_str_strip_suffix("file.rs", ".rs") {
        .Some { value } => { if value != "file" { return 12u8; } }
        .None => { return 13u8; }
    }

    // 4. join
    let parts: Vec<str> = Vec.new();
    parts.push("one");
    parts.push("two");
    parts.push("three");
    if _tf_vec_str_join(parts, ",") != "one,two,three" { return 14u8; }

    // 5. ascii lowercase & hexdigit
    if _tf_str_to_ascii_lowercase("AbC_09!") != "abc_09!" { return 15u8; }
    if !_tf_is_ascii_hexdigit(48u32) || !_tf_is_ascii_hexdigit(70u32) || !_tf_is_ascii_hexdigit(102u32) { return 16u8; }
    if _tf_is_ascii_hexdigit(71u32) { return 17u8; }

    // 6. chars UTF-8 decode (ASCII + 2-byte é U+00E9 + 3-byte € U+20AC)
    let cs = _tf_str_chars("aé€");
    if cs.len() != 3u64 { return 18u8; }
    if cs[0u64] != 97u32 || cs[1u64] != 233u32 || cs[2u64] != 8364u32 { return 19u8; }

    // 7. copy_from_slice
    let dst: Vec<u8> = Vec.new();
    dst.push(0u8); dst.push(0u8);
    let src: Vec<u8> = Vec.new();
    src.push(7u8); src.push(9u8);
    _tf_copy_from_slice_u8(mut dst, src);
    if dst[0u64] != 7u8 || dst[1u64] != 9u8 { return 20u8; }

    // 8. path extension
    match _tf_path_extension("src/main.rs") {
        .Some { value } => { if value != "rs" { return 21u8; } }
        .None => { return 22u8; }
    }

    // 9. U128 compare
    let u1 = _tf_u128_from_u64(10u64);
    let u2 = _tf_u128_from_u64(20u64);
    match _tf_u128_cmp(u1, u2) { Ordering.Less => {}, _ => { return 23u8; } }
    if _tf_u128_eq(u1, u2) { return 24u8; }

    0u8
}
"""


@unittest.skipUnless(_has_sandbox(), "Docker sandbox required")
class BloodStdLibraryTests(unittest.TestCase):
    def test_blood_std_library_builds_and_passes(self) -> None:
        self.assertTrue(STD_LIB.is_file())
        with TemporaryDirectory(prefix="tf-blood-std-") as tmp:
            pkg = Path(tmp)
            (pkg / "package.blood").write_text('Package {\n    name: "tfstd"\n    version: "0.1.0"\n}\n', encoding="utf-8", newline="\n")
            src = STD_LIB.read_text(encoding="utf-8") + "\n" + DRIVER_MAIN
            (pkg / "main.blood").write_text(src, encoding="utf-8", newline="\n")
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{pkg.resolve()}:/pkg",
                    "-w", "/pkg",
                    IMAGE, "sh", "-c", "blood build main -o /tmp/tfstd && /tmp/tfstd",
                ],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")


if __name__ == "__main__":
    unittest.main()
