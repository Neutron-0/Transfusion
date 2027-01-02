"""Regression tests for generic `&mut` preservation and real blocker reporting."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from transfusion.crate_port import group_blocked_errors
from transfusion.monomorphize import monomorphize_hir


class MutRefPreservationTests(unittest.TestCase):
    def test_monomorphize_preserves_mut_ref_on_vec_option_result_and_generic_struct(self) -> None:
        ir = {
            "structs": [
                {
                    "name": "Boxed",
                    "path": "Boxed",
                    "type_params": [{"name": "T", "bounds": []}],
                    "fields": [{"name": "val", "ty": "T", "orig_ty": "T"}],
                }
            ],
            "enums": [],
            "functions": [
                {
                    "name": "touch_all",
                    "path": "touch_all",
                    "type_params": [],
                    "params": [
                        {"name": "v", "ty": "&mut std::vec::Vec<i64>", "orig_ty": "&mut std::vec::Vec<i64>", "is_ref": True},
                        {"name": "o", "ty": "&mut std::option::Option<i64>", "orig_ty": "&mut std::option::Option<i64>", "is_ref": True},
                        {"name": "r", "ty": "&mut std::result::Result<i64, str>", "orig_ty": "&mut std::result::Result<i64, str>", "is_ref": True},
                        {"name": "b", "ty": "&mut Boxed<i64>", "orig_ty": "&mut Boxed<i64>", "is_ref": True},
                    ],
                    "result": "()",
                    "body": {"kind": "unit", "ty": "()"},
                }
            ],
            "methods": [],
        }
        out = monomorphize_hir(ir)
        params = {p["name"]: p["ty"] for p in out["functions"][0]["params"]}
        self.assertTrue(params["v"].startswith("&mut "), f"lost &mut on Vec: {params['v']}")
        self.assertTrue(params["o"].startswith("&mut "), f"lost &mut on Option: {params['o']}")
        self.assertTrue(params["r"].startswith("&mut "), f"lost &mut on Result: {params['r']}")
        self.assertTrue(params["b"].startswith("&mut "), f"lost &mut on generic struct: {params['b']}")


class BlockerReportingTests(unittest.TestCase):
    def test_group_blocked_errors_never_emits_none_string(self) -> None:
        items = [
            {"crate": "c", "file": "src/main.rs", "name": "f1", "status": "blocked", "category": "unsupported_feature", "reason": None},
            {"crate": "c", "file": "src/main.rs", "name": "f2", "status": "blocked", "category": "unsupported_feature", "reason": "None"},
            {"crate": "c", "file": "src/main.rs", "name": "f3", "status": "blocked", "category": "unsupported_feature", "reason": "real error"},
        ]
        grouped = group_blocked_errors(items)
        for cat, entries in grouped.items():
            for entry in entries:
                self.assertTrue(entry["error"])
                self.assertNotEqual(str(entry["error"]).strip(), "None", f"got literal None in {cat}")

    def test_top_blocker_reads_real_error_and_whole_program_blockers(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from migrate_eval_10 import _top_blocker

        rep_whole = {
            "pure_blood": False,
            "whole_program_blockers": [
                {"file": "main.blood", "line": 42, "kind": "blood_build", "reason": "rejected cannot_mutate_immutable_borrow"}
            ],
            "grouped_errors": {"unsupported_feature": [{"error": "fallback", "count": 3, "examples": ["x"]}]},
        }
        top = _top_blocker(rep_whole)
        self.assertIn("main.blood:42", top)
        self.assertIn("cannot_mutate_immutable_borrow", top)
        self.assertNotIn("None", top)

        rep_grouped = {
            "pure_blood": False,
            "whole_program_blockers": [],
            "grouped_errors": {
                "unsupported_feature": [
                    {"error": "unsupported method call: split_whitespace", "count": 5, "examples": ["c::src/main.rs::parse"]},
                    {"error": "other", "count": 1, "examples": ["c::src/main.rs::other"]},
                ]
            },
        }
        top2 = _top_blocker(rep_grouped)
        self.assertIn("split_whitespace", top2)
        self.assertIn("x5", top2)
        self.assertNotIn("None", top2)


if __name__ == "__main__":
    unittest.main()
