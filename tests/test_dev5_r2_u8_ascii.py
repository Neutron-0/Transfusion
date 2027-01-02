from __future__ import annotations

import unittest

from transfusion.rust_cli_convert import _CHECKED_UINT_OPS, _rewrite_node
from transfusion.rust_cli_helpers import STD_VALUE_HELPERS
from transfusion.rust_ir import _collect_moved_locals, lower_rust_ir_to_blood


def _make_u8_fn(method: str, ret: str) -> dict:
    return {
        "types": [],
        "enums": [],
        "methods": [],
        "functions": [
            {
                "name": f"f_{method}",
                "params": [{"name": "b", "ty": "u8", "orig_ty": "u8", "is_ref": False}],
                "result": ret,
                "body": {
                    "kind": "method_call",
                    "method": method,
                    "recv": {"kind": "local", "name": "b", "ty": "u8"},
                    "args": [],
                    "ty": ret,
                },
            }
        ],
    }


class TestU8AsciiMethods(unittest.TestCase):
    def test_u8_is_ascii_predicates(self) -> None:
        cases = {
            "is_ascii": "(b <= 127u8)",
            "is_ascii_digit": "(b >= 48u8 && b <= 57u8)",
            "is_ascii_alphabetic": "((b >= 65u8 && b <= 90u8) || (b >= 97u8 && b <= 122u8))",
            "is_ascii_alphanumeric": "((b >= 48u8 && b <= 57u8) || (b >= 65u8 && b <= 90u8) || (b >= 97u8 && b <= 122u8))",
            "is_ascii_hexdigit": "((b >= 48u8 && b <= 57u8) || (b >= 65u8 && b <= 70u8) || (b >= 97u8 && b <= 102u8))",
            "is_ascii_uppercase": "(b >= 65u8 && b <= 90u8)",
            "is_ascii_lowercase": "(b >= 97u8 && b <= 122u8)",
        }
        for method, expected in cases.items():
            with self.subTest(method=method):
                out = lower_rust_ir_to_blood(_make_u8_fn(method, "bool"))
                self.assertIn(expected, out["blood_code"])

    def test_u8_to_ascii_case(self) -> None:
        low = lower_rust_ir_to_blood(_make_u8_fn("to_ascii_lowercase", "u8"))["blood_code"]
        self.assertIn("let _b: u8 = b", low)
        self.assertIn("if _b >= 65u8 && _b <= 90u8 { _b + 32u8 } else { _b }", low)

        up = lower_rust_ir_to_blood(_make_u8_fn("to_ascii_uppercase", "u8"))["blood_code"]
        self.assertIn("let _b: u8 = b", up)
        self.assertIn("if _b >= 97u8 && _b <= 122u8 { _b - 32u8 } else { _b }", up)

    def test_u8_ascii_predicates_match_python_ascii(self) -> None:
        checks = {
            "is_ascii": lambda b: b <= 127,
            "is_ascii_digit": lambda b: 48 <= b <= 57,
            "is_ascii_alphabetic": lambda b: (65 <= b <= 90) or (97 <= b <= 122),
            "is_ascii_alphanumeric": lambda b: (48 <= b <= 57) or (65 <= b <= 90) or (97 <= b <= 122),
            "is_ascii_hexdigit": lambda b: (48 <= b <= 57) or (65 <= b <= 70) or (97 <= b <= 102),
            "is_ascii_uppercase": lambda b: 65 <= b <= 90,
            "is_ascii_lowercase": lambda b: 97 <= b <= 122,
        }
        for b in range(256):
            ch = chr(b)
            self.assertEqual(checks["is_ascii"](b), b < 128)
            self.assertEqual(checks["is_ascii_digit"](b), ch in "0123456789")
            self.assertEqual(checks["is_ascii_alphabetic"](b), ch.isascii() and ch.isalpha())
            self.assertEqual(checks["is_ascii_alphanumeric"](b), ch.isascii() and ch.isalnum())
            self.assertEqual(checks["is_ascii_hexdigit"](b), ch in "0123456789abcdefABCDEF")
            self.assertEqual(checks["is_ascii_uppercase"](b), ch.isascii() and ch.isupper())
            self.assertEqual(checks["is_ascii_lowercase"](b), ch.isascii() and ch.islower())


class TestIterTakeAndHelpers(unittest.TestCase):
    def test_chars_take_collect_string(self) -> None:
        ir = {
            "types": [],
            "enums": [],
            "methods": [],
            "functions": [
                {
                    "name": "take_chars",
                    "params": [{"name": "s", "ty": "&str", "orig_ty": "&str", "is_ref": True}],
                    "result": "std::string::String",
                    "body": {
                        "kind": "method_call",
                        "method": "collect",
                        "args": [],
                        "ty": "std::string::String",
                        "recv": {
                            "kind": "method_call",
                            "method": "take",
                            "args": [{"kind": "lit", "ty": "usize", "value": 12}],
                            "ty": "Take<Chars>",
                            "recv": {
                                "kind": "method_call",
                                "method": "chars",
                                "args": [],
                                "ty": "Chars",
                                "recv": {"kind": "local", "name": "s", "ty": "&str"},
                            },
                        },
                    },
                }
            ],
        }
        out = lower_rust_ir_to_blood(ir)["blood_code"]
        self.assertIn("let _take_lim_0: u64 = 12u64", out)
        self.assertIn("let _take_cnt_0: u64 = 0u64", out)
        self.assertIn("if _take_cnt_0 >= _take_lim_0 { break }", out)
        self.assertIn("_tf_push_char(mut _res, _cur_el)", out)

    def test_str_to_string_clones_as_str_borrows(self) -> None:
        def _ir(meth: str) -> dict:
            return {
                "types": [],
                "enums": [],
                "methods": [],
                "functions": [
                    {
                        "name": f"f_{meth}",
                        "params": [{"name": "s", "ty": "&str", "orig_ty": "&str", "is_ref": True}],
                        "result": "std::string::String",
                        "body": {
                            "kind": "method_call",
                            "method": meth,
                            "args": [],
                            "ty": "std::string::String",
                            "recv": {"kind": "local", "name": "s", "ty": "&str"},
                        },
                    }
                ],
            }

        self.assertIn("s.clone()", lower_rust_ir_to_blood(_ir("to_string"))["blood_code"])
        self.assertNotIn("s.clone()", lower_rust_ir_to_blood(_ir("as_str"))["blood_code"])

    def test_readonly_helper_does_not_mark_param_moved(self) -> None:
        node = {
            "kind": "call",
            "callee": {"kind": "path", "path": "_tf_str_to_ascii_lowercase"},
            "args": [{"kind": "local", "name": "raw", "ty": "str"}],
            "ty": "str",
        }
        self.assertEqual(_collect_moved_locals(node, in_move_pos=True), set())

    def test_checked_u64_ops_exist_and_dispatch(self) -> None:
        for meth, helper in _CHECKED_UINT_OPS.items():
            self.assertIn(helper, STD_VALUE_HELPERS, f"missing helper {helper} for {meth}")
        used: set[str] = set()
        node = {
            "kind": "method_call",
            "method": "checked_mul",
            "recv": {"kind": "local", "name": "a", "ty": "u64"},
            "args": [{"kind": "local", "name": "b", "ty": "u64"}],
            "ty": "std::option::Option<u64>",
        }
        lowered = _rewrite_node(node, {}, used)
        self.assertEqual(lowered["callee"]["path"], "_tf_checked_mul_u64")
        self.assertIn("_tf_checked_mul_u64", used)


if __name__ == "__main__":
    unittest.main()
