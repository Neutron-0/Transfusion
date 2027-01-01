"""Tests for std-only scope checker and `transfusion convert` CLI wiring."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.rust_cli_check import check_cli_crate_scope, enrich_blocker
from transfusion.rust_ir_shared import (
    clone_if_borrowed_view,
    is_non_copy_borrowed_view,
    normalize_std_cli_type,
)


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

    def test_external_dependency_blocked_with_rewrite(self) -> None:
        with TemporaryDirectory() as tmp:
            c = _make_crate(
                Path(tmp),
                '[package]\nname = "ext"\nversion = "0.1.0"\n[dependencies]\nserde = "1"\n',
                'fn main() {}\n',
            )
            blockers = check_cli_crate_scope(c)
            hit = [b for b in blockers if b["kind"] == "external_crate" and "serde" in b["reason"]]
            self.assertTrue(hit)
            self.assertEqual(hit[0]["file"], "Cargo.toml")
            self.assertGreater(hit[0]["line"], 0)
            self.assertTrue(hit[0].get("rewrite"))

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
            blockers = check_cli_crate_scope(c)
            kinds = {b["kind"] for b in blockers}
            self.assertTrue({"async_not_supported", "unsafe_not_supported", "threads_not_supported", "raw_pointer_not_supported", "extern_ffi_not_supported"}.issubset(kinds))
            for b in blockers:
                self.assertTrue(b.get("file"))
                self.assertGreater(b.get("line", 0), 0)
                self.assertTrue(b.get("reason"))
                self.assertTrue(b.get("rewrite"))

    def test_enrich_blocker_locates_symbol_and_suggests_rewrite(self) -> None:
        with TemporaryDirectory() as tmp:
            c = _make_crate(
                Path(tmp),
                '[package]\nname = "sym"\nversion = "0.1.0"\n',
                'fn ok() {}\n\nfn target_fn() {}\n',
            )
            enriched = enrich_blocker(c, {"kind": "fn", "name": "target_fn", "reason": "unsupported Rust type u128"})
            self.assertEqual(enriched["file"], "src/main.rs")
            self.assertEqual(enriched["line"], 3)
            self.assertIn("u128", enriched["reason"])
            self.assertTrue(enriched["rewrite"])

    def test_shared_borrowed_view_and_cli_type_helpers(self) -> None:
        idx_str = {"kind": "index", "base": {"kind": "local", "name": "args"}, "idx": {"kind": "lit", "ty": "usize", "value": 0}, "ty": "std::string::String"}
        as_str_call = {"kind": "method_call", "method": "as_str", "recv": idx_str, "args": [], "ty": "&str"}
        idx_u8 = {"kind": "index", "base": {"kind": "local", "name": "buf"}, "idx": {"kind": "lit", "ty": "usize", "value": 0}, "ty": "u8"}
        self.assertTrue(is_non_copy_borrowed_view(idx_str))
        self.assertTrue(is_non_copy_borrowed_view(as_str_call))
        self.assertFalse(is_non_copy_borrowed_view(idx_u8))
        self.assertEqual(clone_if_borrowed_view(as_str_call, "args[0u64]"), "args[0u64].clone()")
        self.assertEqual(clone_if_borrowed_view(idx_u8, "buf[0u64]"), "buf[0u64]")
        self.assertEqual(normalize_std_cli_type("std::process::ExitCode"), "u8")
        self.assertEqual(normalize_std_cli_type("std::path::PathBuf"), "str")
        self.assertEqual(normalize_std_cli_type("std::iter::Skip<std::env::Args>"), "std::vec::Vec<str>")


if __name__ == "__main__":
    unittest.main()
