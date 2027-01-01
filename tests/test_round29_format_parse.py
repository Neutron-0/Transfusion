"""Round 29 tests: exact-parity format! and str::parse::<integer>() (positive + negative)."""
from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.crate_port import evaluate_cargo_root
from transfusion.port import DEFAULT_SANDBOX_IMAGE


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


@unittest.skipUnless(_has_sandbox(), f"Docker sandbox {DEFAULT_SANDBOX_IMAGE!r} unavailable")
class FormatAndParseTests(unittest.TestCase):
    def _eval(self, name: str, lib_rs: str) -> dict:
        with TemporaryDirectory(prefix=f"tf-r29-{name}-") as tmp:
            root = Path(tmp) / name
            (root / "src").mkdir(parents=True)
            (root / "Cargo.toml").write_text(
                f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(lib_rs, encoding="utf-8")
            return evaluate_cargo_root(name, root, use_cache=False)

    def test_format_plain_display_positive_and_negative(self) -> None:
        lib_rs = r'''
pub fn fmt_const() -> String {
    format!("hello")
}

pub fn fmt_int_str(x: i32, s: &str) -> String {
    format!("a={} b={}", x, s)
}

pub fn fmt_captured_bool(x: u64, flag: bool) -> String {
    format!("{x}:{flag}")
}

pub fn fmt_min_max() -> String {
    format!("{}|{}|{}", -2147483648i32, -9223372036854775808i64, 18446744073709551615u64)
}

pub fn neg_fmt_width(x: i32) -> String {
    format!("{:04}", x)
}

pub fn neg_fmt_debug(x: i32) -> String {
    format!("{:?}", x)
}

pub fn neg_fmt_positional(a: i32, b: i32) -> String {
    format!("{1}-{0}", a, b)
}

pub fn neg_fmt_float(x: f64) -> String {
    format!("{}", x)
}
'''
        res = self._eval("fmt_test", lib_rs)
        by_name = {it["name"]: it for it in res["items"]}
        for fn in ("fmt_const", "fmt_int_str", "fmt_captured_bool", "fmt_min_max"):
            self.assertEqual(by_name[fn]["status"], "verified", f"{fn}: {by_name[fn]}")
        for fn in ("neg_fmt_width", "neg_fmt_debug", "neg_fmt_positional", "neg_fmt_float"):
            self.assertEqual(by_name[fn]["status"], "blocked", f"{fn} should stay blocked: {by_name[fn]}")

    def test_parse_int_positive_and_negative(self) -> None:
        lib_rs = r'''
pub fn parse_i32_ok(s: &str) -> Option<i32> {
    s.parse::<i32>().ok()
}

pub fn parse_i8_or(s: &str) -> i8 {
    s.parse::<i8>().unwrap_or(-99)
}

pub fn parse_u8_ok(s: &str) -> Option<u8> {
    s.parse::<u8>().ok()
}

pub fn parse_u64_is_ok(s: &str) -> bool {
    s.parse::<u64>().is_ok()
}

pub fn parse_i64_ok(s: &str) -> Option<i64> {
    s.parse::<i64>().ok()
}

pub fn from_str_u32_ok(s: &str) -> Option<u32> {
    std::str::FromStr::from_str(s).ok()
}

pub fn neg_parse_raw_result(s: &str) -> Result<i32, std::num::ParseIntError> {
    s.parse::<i32>()
}

pub fn neg_parse_float(s: &str) -> Option<f64> {
    s.parse::<f64>().ok()
}
'''
        res = self._eval("parse_test", lib_rs)
        by_name = {it["name"]: it for it in res["items"]}
        for fn in ("parse_i32_ok", "parse_i8_or", "parse_u8_ok", "parse_u64_is_ok", "parse_i64_ok", "from_str_u32_ok"):
            self.assertEqual(by_name[fn]["status"], "verified", f"{fn}: {by_name[fn]}")
        for fn in ("neg_parse_raw_result", "neg_parse_float"):
            self.assertEqual(by_name[fn]["status"], "blocked", f"{fn} should stay blocked: {by_name[fn]}")


if __name__ == "__main__":
    unittest.main()
