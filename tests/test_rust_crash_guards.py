"""Regression tests for _collect_moved_locals/_mentions_any_type_param NameErrors and crash guards."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from transfusion import rust_ir


class CrashGuardTests(unittest.TestCase):
    def test_collect_moved_locals_try_closure_method_no_nameerror(self) -> None:
        # Regression test for NameError: name 'known_types' is not defined in _collect_moved_locals
        # (previously triggered by fastrand 2.3.0).
        body = {
            "kind": "block",
            "stmts": [
                {
                    "kind": "let",
                    "name": "y",
                    "init": {
                        "kind": "try_op",
                        "expr": {"kind": "local", "name": "opt", "ty": "Option<T>"},
                        "ty": "T",
                    },
                },
                {
                    "kind": "let",
                    "name": "c",
                    "init": {
                        "kind": "closure",
                        "params": ["p"],
                        "body": {"kind": "local", "name": "captured", "ty": "T"},
                        "ty": "closure",
                    },
                },
            ],
            "tail": {
                "kind": "method_call",
                "method": "map",
                "recv": {"kind": "local", "name": "items", "ty": "Vec<T>"},
                "args": [
                    {
                        "kind": "closure",
                        "params": ["z"],
                        "body": {"kind": "local", "name": "z", "ty": "T"},
                        "ty": "closure",
                    }
                ],
                "ty": "Vec<T>",
            },
        }
        moved = rust_ir._collect_moved_locals(body, in_move_pos=True)
        self.assertIn("captured", moved)
        self.assertIn("items", moved)
        self.assertNotIn("p", moved)
        self.assertNotIn("z", moved)

    def test_mentions_any_type_param_tuple_no_nameerror(self) -> None:
        # Regression test for NameError: name 'known_types' is not defined in _mentions_any_type_param.
        self.assertTrue(rust_ir._mentions_any_type_param("(T, u32)", {"T"}))
        self.assertFalse(rust_ir._mentions_any_type_param("(i32, u32)", {"T"}))

    def test_lower_rust_ir_generic_try_closure_method_does_not_crash(self) -> None:
        ir = {
            "crate": "repro",
            "structs": [],
            "enums": [],
            "methods": [],
            "functions": [
                {
                    "name": "generic_with_method_and_tuple",
                    "path": "generic_with_method_and_tuple",
                    "public": True,
                    "type_params": [{"name": "T", "bounds": []}],
                    "params": [
                        {"name": "x", "ty": "(T, u64)"},
                        {"name": "opt", "ty": "Option<T>"},
                    ],
                    "result": "T",
                    "body": {
                        "kind": "method_call",
                        "method": "unwrap_or",
                        "recv": {"kind": "local", "name": "opt", "ty": "Option<T>"},
                        "args": [{"kind": "field", "name": "0", "base": {"kind": "local", "name": "x", "ty": "(T, u64)"}, "ty": "T"}],
                        "ty": "T",
                    },
                },
                {
                    "name": "generic_with_try_and_closure",
                    "path": "generic_with_try_and_closure",
                    "public": True,
                    "type_params": [{"name": "T", "bounds": []}],
                    "params": [{"name": "opt", "ty": "Option<T>"}],
                    "result": "Option<T>",
                    "body": {
                        "kind": "block",
                        "stmts": [
                            {
                                "kind": "let",
                                "name": "v",
                                "ty": "T",
                                "init": {
                                    "kind": "try_op",
                                    "expr": {"kind": "local", "name": "opt", "ty": "Option<T>"},
                                    "ty": "T",
                                },
                            },
                            {
                                "kind": "let",
                                "name": "_f",
                                "ty": "closure",
                                "init": {
                                    "kind": "closure",
                                    "params": ["a"],
                                    "body": {"kind": "local", "name": "v", "ty": "T"},
                                    "ty": "closure",
                                },
                            },
                        ],
                        "tail": {
                            "kind": "call",
                            "callee": {"kind": "path", "path": "Option::Some"},
                            "args": [{"kind": "local", "name": "v", "ty": "T"}],
                            "ty": "Option<T>",
                        },
                    },
                },
                {
                    "name": "generic_with_try_only",
                    "path": "generic_with_try_only",
                    "public": True,
                    "type_params": [{"name": "T", "bounds": []}],
                    "params": [{"name": "opt", "ty": "Option<T>"}],
                    "result": "Option<T>",
                    "body": {
                        "kind": "block",
                        "stmts": [
                            {
                                "kind": "let",
                                "name": "v",
                                "ty": "T",
                                "init": {
                                    "kind": "try_op",
                                    "expr": {"kind": "local", "name": "opt", "ty": "Option<T>"},
                                    "ty": "T",
                                },
                            },
                        ],
                        "tail": {
                            "kind": "call",
                            "callee": {"kind": "path", "path": "Option::Some"},
                            "args": [{"kind": "local", "name": "v", "ty": "T"}],
                            "ty": "Option<T>",
                        },
                    },
                },
            ],
        }
        out = rust_ir.lower_rust_ir_to_blood(ir, allow_enums=True)
        # Must not crash with NameError; generic_with_try_only lowers cleanly.
        self.assertIsInstance(out["blocked"], list)
        self.assertIn("generic_with_try_only", out["functions"])
        self.assertNotIn("NameError", str(out["blocked"]))

    def test_unexpected_error_blocks_single_function_and_continues(self) -> None:
        ir = {
            "crate": "guard",
            "structs": [],
            "enums": [],
            "methods": [],
            "functions": [
                {
                    "name": "boom",
                    "path": "boom",
                    "public": True,
                    "params": [{"name": "x", "ty": "u32"}],
                    "result": "u32",
                    "body": {"kind": "local", "name": "x", "ty": "u32"},
                },
                {
                    "name": "ok_fn",
                    "path": "ok_fn",
                    "public": True,
                    "params": [{"name": "x", "ty": "u32"}],
                    "result": "u32",
                    "body": {"kind": "local", "name": "x", "ty": "u32"},
                },
            ],
        }
        orig_lower = rust_ir._lower_expr

        def flaky_lower(node, *args, **kwargs):
            if isinstance(node, dict) and node.get("name") == "x":
                if getattr(flaky_lower, "first", True):
                    flaky_lower.first = False
                    raise RuntimeError("simulated internal bug")
            return orig_lower(node, *args, **kwargs)

        flaky_lower.first = True
        with patch.object(rust_ir, "_lower_expr", side_effect=flaky_lower):
            out = rust_ir.lower_rust_ir_to_blood(ir, allow_enums=True)

        self.assertIn("ok_fn", out["functions"])
        self.assertNotIn("boom", out["functions"])
        blocked_map = {b["name"]: b["reason"] for b in out["blocked"]}
        self.assertIn("boom", blocked_map)
        self.assertIn("RuntimeError", blocked_map["boom"])
        self.assertIn("simulated internal bug", blocked_map["boom"])


if __name__ == "__main__":
    unittest.main()
