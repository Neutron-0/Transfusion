from __future__ import annotations

import unittest

from transfusion.core import Problem
from transfusion.port import _blood_literal, _escape_rust_char, _rust_literal
from transfusion.rust_ir import lower_rust_ir_to_blood


def _base_ir(
    *,
    functions: list[dict] | None = None,
    structs: list[dict] | None = None,
    enums: list[dict] | None = None,
) -> dict:
    return {
        "crate": "demo",
        "structs": structs or [],
        "enums": enums or [],
        "functions": functions or [],
        "methods": [],
    }


class TestCharLiterals(unittest.TestCase):
    def test_rust_char_literal_ascii_and_escapes(self) -> None:
        self.assertEqual(_rust_literal("a", "char"), "'a'")
        self.assertEqual(_rust_literal(ord("Z"), "char"), "'Z'")
        self.assertEqual(_rust_literal("\\", "char"), "'\\\\'")
        self.assertEqual(_rust_literal("'", "char"), "'\\''")
        self.assertEqual(_rust_literal("\n", "char"), "'\\n'")
        self.assertEqual(_rust_literal("\r", "char"), "'\\r'")
        self.assertEqual(_rust_literal("\t", "char"), "'\\t'")
        self.assertEqual(_rust_literal("\0", "char"), "'\\0'")
        self.assertEqual(_rust_literal(0x01, "char"), "'\\u{1}'")
        self.assertEqual(_rust_literal(0x7F, "char"), "'\\u{7f}'")
        self.assertEqual(_rust_literal("🦀", "char"), "'\\u{1f980}'")
        self.assertEqual(_escape_rust_char(0x2500), "'\\u{2500}'")

    def test_rust_char_literal_rejects_invalid(self) -> None:
        for bad in ("", "ab", True, False, -1, 0xD800, 0xDFFF, 0x110000):
            with self.subTest(bad=bad):
                with self.assertRaises(Problem):
                    _rust_literal(bad, "char")

    def test_blood_char_literal_emits_u32(self) -> None:
        self.assertEqual(_blood_literal("a", "char"), "97u32")
        self.assertEqual(_blood_literal(0x1F980, "char"), "129408u32")
        with self.assertRaises(Problem):
            _blood_literal(0xD800, "char")
        with self.assertRaises(Problem):
            _blood_literal("ab", "char")


class TestMapAndMapErrLowering(unittest.TestCase):
    def test_result_map_err_with_enum_variant_ctor(self) -> None:
        ir = _base_ir(
            enums=[
                {
                    "name": "AppError",
                    "variants": [
                        {"name": "Usage", "kind": "tuple", "fields": [{"name": "0", "ty": "String"}]},
                    ],
                }
            ],
            functions=[
                {
                    "name": "run",
                    "path": "run",
                    "params": [{"name": "r", "ty": "core::result::Result<u32, String>"}],
                    "result": "core::result::Result<u32, AppError>",
                    "body": {
                        "kind": "method_call",
                        "method": "map_err",
                        "ty": "core::result::Result<u32, AppError>",
                        "recv": {"kind": "local", "name": "r", "ty": "core::result::Result<u32, String>"},
                        "args": [{"kind": "ctor", "path": "demo::AppError::Usage", "ty": "fn(String) -> AppError"}],
                    },
                }
            ],
        )
        out = lower_rust_ir_to_blood(ir, allow_enums=True)
        self.assertEqual(out["blocked"], [])
        self.assertIn("AppError.Usage(_e)", out["blood_code"])

    def test_option_and_result_map_with_fn_path_and_builtin_ctor(self) -> None:
        ir = _base_ir(
            functions=[
                {
                    "name": "inc",
                    "path": "inc",
                    "params": [{"name": "x", "ty": "u32"}],
                    "result": "u32",
                    "body": {
                        "kind": "bin",
                        "op": "+",
                        "ty": "u32",
                        "left": {"kind": "local", "name": "x", "ty": "u32"},
                        "right": {"kind": "lit", "ty": "u32", "value": 1},
                    },
                },
                {
                    "name": "opt_inc",
                    "path": "opt_inc",
                    "params": [{"name": "o", "ty": "core::option::Option<u32>"}],
                    "result": "core::option::Option<u32>",
                    "body": {
                        "kind": "method_call",
                        "method": "map",
                        "ty": "core::option::Option<u32>",
                        "recv": {"kind": "local", "name": "o", "ty": "core::option::Option<u32>"},
                        "args": [{"kind": "path", "path": "demo::inc", "ty": "fn(u32) -> u32"}],
                    },
                },
                {
                    "name": "res_wrap",
                    "path": "res_wrap",
                    "params": [{"name": "r", "ty": "core::result::Result<u32, u32>"}],
                    "result": "core::result::Result<core::option::Option<u32>, u32>",
                    "body": {
                        "kind": "method_call",
                        "method": "map",
                        "ty": "core::result::Result<core::option::Option<u32>, u32>",
                        "recv": {"kind": "local", "name": "r", "ty": "core::result::Result<u32, u32>"},
                        "args": [{"kind": "ctor", "path": "core::option::Option::Some", "ty": "fn(u32) -> Option<u32>"}],
                    },
                },
            ],
        )
        out = lower_rust_ir_to_blood(ir, allow_enums=True)
        self.assertEqual(out["blocked"], [])
        self.assertIn(".Some(port_inc(_v))", out["blood_code"])
        self.assertIn(".Ok(.Some(_v))", out["blood_code"])

    def test_fixed_array_map_with_tuple_struct_ctor(self) -> None:
        ir = _base_ir(
            structs=[
                {
                    "name": "Color",
                    "is_tuple": True,
                    "fields": [{"name": "f0", "ty": "u8", "public": True}],
                }
            ],
            functions=[
                {
                    "name": "palette",
                    "path": "palette",
                    "params": [],
                    "result": "[Color; 3]",
                    "body": {
                        "kind": "method_call",
                        "method": "map",
                        "ty": "[Color; 3]",
                        "recv": {
                            "kind": "array",
                            "ty": "[u8; 3]",
                            "elems": [
                                {"kind": "lit", "ty": "u8", "value": 31},
                                {"kind": "lit", "ty": "u8", "value": 32},
                                {"kind": "lit", "ty": "u8", "value": 33},
                            ],
                        },
                        "args": [{"kind": "ctor", "path": "demo::Color", "ty": "fn(u8) -> Color"}],
                    },
                }
            ],
        )
        out = lower_rust_ir_to_blood(ir, allow_enums=True)
        self.assertEqual(out["blocked"], [])
        self.assertIn("Color { f0: _arr[0u64] }", out["blood_code"])
        self.assertIn("Color { f0: _arr[2u64] }", out["blood_code"])

    def test_lines_map_collect_pipeline(self) -> None:
        ir = _base_ir(
            functions=[
                {
                    "name": "norm_lines",
                    "path": "norm_lines",
                    "params": [{"name": "s", "ty": "&str"}],
                    "result": "alloc::vec::Vec<alloc::string::String>",
                    "body": {
                        "kind": "method_call",
                        "method": "collect",
                        "ty": "alloc::vec::Vec<alloc::string::String>",
                        "args": [],
                        "recv": {
                            "kind": "method_call",
                            "method": "map",
                            "ty": "core::iter::Map<Lines, _>",
                            "recv": {
                                "kind": "method_call",
                                "method": "lines",
                                "ty": "core::str::Lines",
                                "recv": {"kind": "local", "name": "s", "ty": "&str"},
                                "args": [],
                            },
                            "args": [
                                {
                                    "kind": "closure",
                                    "params": ["l"],
                                    "body": {
                                        "kind": "method_call",
                                        "method": "to_string",
                                        "ty": "alloc::string::String",
                                        "recv": {"kind": "local", "name": "l", "ty": "&str"},
                                        "args": [],
                                    },
                                }
                            ],
                        },
                    },
                }
            ],
        )
        out = lower_rust_ir_to_blood(ir, allow_enums=True)
        self.assertEqual(out["blocked"], [])
        self.assertIn("_str_lines(s)", out["blood_code"])


if __name__ == "__main__":
    unittest.main()
