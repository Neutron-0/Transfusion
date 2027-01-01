"""Ensure every HIR kind from the pinned rustc has either a handler or a clear blocker."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT / "docs" / "reports" / "hir_coverage_matrix.json"


class HirCoverageMatrixTests(unittest.TestCase):
    def test_matrix_covers_all_hir_kinds_with_handler_or_blocker(self) -> None:
        self.assertTrue(MATRIX_PATH.is_file(), f"missing {MATRIX_PATH}; run scripts/generate_hir_matrix.py")
        data = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data.get("missing"), [], f"uncovered HIR kinds: {data.get('missing')}")
        totals = data["totals"]
        self.assertGreater(totals["total"], 80)
        self.assertEqual(totals["handled"] + totals["blocked"], totals["total"])
        self.assertEqual(totals["missing"], 0)

        for cat in ("ItemKind", "ExprKind", "PatKind", "StmtKind", "TyKind"):
            self.assertIn(cat, data["categories"])
            info = data["categories"][cat]
            for entry in info["variants"]:
                status = entry.get("status")
                self.assertIn(status, ("handled", "blocked"), f"{cat}::{entry.get('variant')} invalid status {status}")
                if status == "handled":
                    self.assertTrue(str(entry.get("handler") or "").strip(), f"{cat}::{entry['variant']} missing handler")
                else:
                    self.assertTrue(str(entry.get("blocker") or "").strip(), f"{cat}::{entry['variant']} missing blocker")


if __name__ == "__main__":
    unittest.main()
