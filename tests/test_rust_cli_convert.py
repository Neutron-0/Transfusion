"""Tests for std-only scope checker and `transfusion convert` CLI wiring."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.rust_cli_check import check_cli_crate_scope


def _make_crate(tmp: Path, cargo_toml: str, main_rs: str) -> Path:
    src = tmp / "src"
    src.mkdir(parents=True, exist_ok=True)
    (tmp / "Cargo.toml").write_text(cargo_toml, encoding="utf-8")
    (src / "main.rs").write_text(main_rs, encoding="utf-8")
    return tmp


class TestRustCliScopeCheck(unittest.TestCase):
    def test_std_only_crate_in_scope(self) -> None:
        with TemporaryDirectory() as tmp:
            c = _make_crate(
                Path(tmp),
                '[package]\nname = "ok"\nversion = "0.1.0"\nedition = "2021"\n',
                'fn main() { println!("async unsafe std::thread"); }\n',
            )
            self.assertEqual(check_cli_crate_scope(c), [])

    def test_external_dependency_blocked(self) -> None:
        with TemporaryDirectory() as tmp:
            c = _make_crate(
                Path(tmp),
                '[package]\nname = "ext"\nversion = "0.1.0"\n[dependencies]\nserde = "1"\n',
                'fn main() {}\n',
            )
            blockers = check_cli_crate_scope(c)
            self.assertTrue(any(b["kind"] == "external_crate" and "serde" in b["reason"] for b in blockers))

    def test_async_unsafe_threads_raw_ptr_ffi_blocked(self) -> None:
        with TemporaryDirectory() as tmp:
            c = _make_crate(
                Path(tmp),
                '[package]\nname = "bad"\nversion = "0.1.0"\n',
                (
                    'async fn a() {}\n'
                    'unsafe fn b(p: *const u8) {}\n'
                    'fn c() { std::thread::spawn(|| {}); }\n'
                    'extern "C" { fn ext(); }\n'
                ),
            )
            kinds = {b["kind"] for b in check_cli_crate_scope(c)}
            self.assertTrue({"async_not_supported", "unsafe_not_supported", "threads_not_supported", "raw_pointer_not_supported", "extern_ffi_not_supported"}.issubset(kinds))


if __name__ == "__main__":
    unittest.main()
