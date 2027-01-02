"""Focused unit tests for u8/char is_ascii_whitespace, Option::is_some_and, String/Vec::split_off, and str::trim_end."""
from __future__ import annotations

import unittest

from transfusion.rust_ir import lower_rust_ir_to_blood


def _lower_fn(name: str, params: list[dict], ret: str, body: dict) -> dict:
    ir = {
        "structs": [],
        "enums": [],
        "functions": [
            {
                "name": name,
                "params": params,
                "result": ret,
                "ret": ret,
                "body": body,
            }
        ],
    }
    return lower_rust_ir_to_blood(ir)


class TestDev5StringsOptFixes(unittest.TestCase):
    def test_u8_is_ascii_whitespace_exact_five_bytes(self):
        res = _lower_fn(
            "is_ws_u8",
            [{"name": "b", "ty": "u8"}],
            "bool",
            {
                "kind": "method_call",
                "method": "is_ascii_whitespace",
                "recv": {"kind": "local", "name": "b", "ty": "u8"},
                "args": [],
                "ty": "bool",
            },
        )
        self.assertEqual(res["blocked"], [])
        code = res["blood_code"]
        for byte_val in (32, 9, 10, 12, 13):
            self.assertIn(f"b == {byte_val}u8", code)

    def test_char_is_ascii_whitespace_exact_five_codepoints(self):
        res = _lower_fn(
            "is_ws_char",
            [{"name": "c", "ty": "char"}],
            "bool",
            {
                "kind": "method_call",
                "method": "is_ascii_whitespace",
                "recv": {"kind": "local", "name": "c", "ty": "char"},
                "args": [],
                "ty": "bool",
            },
        )
        self.assertEqual(res["blocked"], [])
        code = res["blood_code"]
        for cp in (32, 9, 10, 12, 13):
            self.assertIn(f"c == {cp}u32", code)

    def test_option_is_some_and_lowers_with_closure(self):
        res = _lower_fn(
            "opt_pos",
            [{"name": "o", "ty": "Option<i64>"}],
            "bool",
            {
                "kind": "method_call",
                "method": "is_some_and",
                "recv": {"kind": "local", "name": "o", "ty": "Option<i64>"},
                "args": [
                    {
                        "kind": "closure",
                        "params": ["x"],
                        "body": {
                            "kind": "bin",
                            "op": ">",
                            "left": {"kind": "local", "name": "x", "ty": "i64"},
                            "right": {"kind": "lit", "ty": "i64", "value": "0"},
                            "ty": "bool",
                        },
                        "ty": "bool",
                    }
                ],
                "ty": "bool",
            },
        )
        self.assertEqual(res["blocked"], [])
        code = res["blood_code"]
        self.assertIn("match o", code)
        self.assertIn(".Some(_v) =>", code)
        self.assertIn(".None => false", code)

    def test_string_split_off_lowers_and_mutates_receiver(self):
        res = _lower_fn(
            "str_split",
            [{"name": "s", "ty": "String", "mut": True}, {"name": "at", "ty": "usize"}],
            "String",
            {
                "kind": "method_call",
                "method": "split_off",
                "recv": {"kind": "local", "name": "s", "ty": "String"},
                "args": [{"kind": "local", "name": "at", "ty": "usize"}],
                "ty": "String",
            },
        )
        self.assertEqual(res["blocked"], [])
        code = res["blood_code"]
        self.assertIn("s[_at..s.len()].clone()", code)
        self.assertIn("s = s[0u64.._at].clone()", code)

    def test_vec_split_off_lowers_with_bounds_check(self):
        res = _lower_fn(
            "vec_split",
            [{"name": "v", "ty": "Vec<char>", "mut": True}, {"name": "at", "ty": "usize"}],
            "Vec<char>",
            {
                "kind": "method_call",
                "method": "split_off",
                "recv": {"kind": "local", "name": "v", "ty": "Vec<char>"},
                "args": [{"kind": "local", "name": "at", "ty": "usize"}],
                "ty": "Vec<char>",
            },
        )
        self.assertEqual(res["blocked"], [])
        code = res["blood_code"]
        self.assertIn("if _at > _sn { assert(false) }", code)
        self.assertIn("v = _keep", code)
        self.assertIn("_tail", code)

    def test_str_trim_end_uses_unicode_whitespace_table(self):
        res = _lower_fn(
            "trim_e",
            [{"name": "s", "ty": "&str"}],
            "&str",
            {
                "kind": "method_call",
                "method": "trim_end",
                "recv": {"kind": "local", "name": "s", "ty": "&str"},
                "args": [],
                "ty": "&str",
            },
        )
        self.assertEqual(res["blocked"], [])
        code = res["blood_code"]
        self.assertIn("_str_trim_end(s)", code)
        self.assertIn("priv fn _str_trim_end(s: str) -> str", code)
        self.assertIn("priv fn _char_is_whitespace(c: u32) -> bool", code)
        # Verify key Unicode White_Space codepoints match Rust's 25-codepoint table
        for marker in ("c >= 9u32 && c <= 13u32", "c == 32u32", "c == 133u32", "c == 160u32",
                       "c == 5760u32", "c >= 8192u32 && c <= 8202u32", "c == 8232u32",
                       "c == 8233u32", "c == 8239u32", "c == 8287u32", "c == 12288u32"):
            self.assertIn(marker, code)


if __name__ == "__main__":
    unittest.main()
