"""Tests for C-ABI signature safety checking and hybrid port accounting."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.hybrid_port import check_c_abi_signature, emit_blood_extern_service


class HybridAbiSafetyTests(unittest.TestCase):
    def test_safe_signatures_allowed(self) -> None:
        r = check_c_abi_signature([("path", "&str"), ("out", "&mut [u8]")], "i64")
        self.assertTrue(r["safe"], r["reason"])
        self.assertEqual(r["rust_params"], ["path_ptr: *const u8, path_len: usize", "out_ptr: *mut u8, out_len: usize"])
        self.assertEqual(r["blood_params"], ["path: [u8]", "mut out: [u8]"])
        self.assertEqual(r["blood_ret"], "i64")

        r2 = check_c_abi_signature(
            [("path", "&str"), ("tier", "i64"), ("checksum", "u64"), ("digits", "u64"), ("is_bin", "bool")],
            "i32",
        )
        self.assertTrue(r2["safe"], r2["reason"])
        self.assertEqual(r2["rust_ret"], "i32")

        r3 = check_c_abi_signature([("data", "&[u8]")], "()")
        self.assertTrue(r3["safe"], r3["reason"])
        self.assertEqual(r3["blood_ret"], "()")

    def test_unsafe_signatures_blocked(self) -> None:
        cases = [
            ("unsafe fn", [("p", "u8")], "u8", {"is_unsafe": True}),
            ("async fn", [("x", "i64")], "i64", {"is_async": True}),
            ("generic fn", [("x", "i64")], "i64", {"has_generics": True}),
            ("raw const ptr", [("p", "*const u8")], "u8", {}),
            ("raw mut ptr", [("p", "*mut u8")], "()", {}),
            ("lifetime param", [("s", "&'a str")], "i32", {}),
            ("dyn trait", [("x", "&dyn Display")], "i32", {}),
            ("impl trait", [("x", "impl Display")], "i32", {}),
            ("String param", [("s", "String")], "i32", {}),
            ("Vec param", [("v", "Vec<u8>")], "i32", {}),
            ("Option param", [("o", "Option<i64>")], "i32", {}),
            ("Result return", [("path", "&str")], "Result<String, std::io::Error>", {}),
            ("String return", [("x", "i64")], "String", {}),
            ("slice return", [("x", "i64")], "&[u8]", {}),
            ("Option return", [("x", "i64")], "Option<i64>", {}),
        ]
        for label, params, ret, kw in cases:
            with self.subTest(label=label):
                res = check_c_abi_signature(params, ret, **kw)
                self.assertFalse(res["safe"], f"expected {label} to be blocked")
                self.assertTrue(res["reason"], f"expected non-empty reason for {label}")

    def test_extern_service_marks_unconverted(self) -> None:
        abi = check_c_abi_signature([("msg", "&str")], "i32")
        src = emit_blood_extern_service([{
            "name": "print_line",
            "c_symbol": "__tf_bridge_io_ops_print_line",
            "abi": abi,
        }])
        self.assertIn("UNCONVERTED Rust functions", src)
        self.assertIn('fn print_line(msg: [u8]) -> i32 = "__tf_bridge_io_ops_print_line";', src)


if __name__ == "__main__":
    unittest.main()
