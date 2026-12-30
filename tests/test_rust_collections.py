"""End-to-end tests for Rust Vec<T> and slice &[T] lowering against the Rust oracle in Docker."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.port import (
    DEFAULT_SANDBOX_IMAGE,
    PortCase,
    _blood_literal,
    _check_docker,
    _verify_blood_package,
    record_rust_cases,
)
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood

IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or DEFAULT_SANDBOX_IMAGE


def _docker_ok() -> bool:
    try:
        _check_docker(IMAGE)
        return True
    except Exception:
        return False


class RustVecSliceLoweringTests(unittest.TestCase):
    def test_type_helpers_parse_vec_and_slice(self) -> None:
        from transfusion.rust_ir import parse_slice_type, parse_vec_type
        self.assertEqual(parse_vec_type("Vec<u64>"), "u64")
        self.assertEqual(parse_vec_type("std::vec::Vec<std::string::String>"), "std::string::String")
        self.assertIsNone(parse_vec_type("Option<u64>"))
        self.assertEqual(parse_slice_type("&[u64]"), "u64")
        self.assertEqual(parse_slice_type("[i64]"), "i64")
        self.assertIsNone(parse_slice_type("[u8; 32]"))

    def test_ordered_maps_and_sets_blocked_for_unordered(self) -> None:
        from transfusion.rust_ir import _check_ty
        from transfusion.core import Problem
        with self.assertRaises(Problem):
            _check_ty("std::collections::HashMap<String, i64>", set())
        with self.assertRaises(Problem):
            _check_ty("std::collections::HashSet<i64>", set())

    @unittest.skipUnless(_docker_ok(), "Docker sandbox unavailable")
    def test_vec_and_slice_end_to_end_edge_cases(self) -> None:
        rs_code = """
pub struct CommitLike {
    pub parents: Vec<u64>,
}

impl CommitLike {
    pub fn is_root(&self) -> bool {
        self.parents.is_empty()
    }

    pub fn is_merge(&self) -> bool {
        self.parents.len() > 1
    }

    pub fn primary_parent(&self) -> Option<u64> {
        self.parents.get(0).copied()
    }
}

pub enum PktLike {
    Data(Vec<u8>),
    Flush,
}

impl PktLike {
    pub fn is_flush(&self) -> bool {
        matches!(self, PktLike::Flush)
    }
}

pub fn slice_len(xs: &[i64]) -> usize {
    xs.len()
}

pub fn slice_is_empty(xs: &[i64]) -> bool {
    xs.is_empty()
}

pub fn slice_get_or_none(xs: &[i64], idx: usize) -> Option<i64> {
    xs.get(idx).copied()
}

pub fn vec_len_i64(xs: Vec<i64>) -> usize {
    xs.len()
}

pub fn vec_get_i64(xs: Vec<i64>, idx: usize) -> Option<i64> {
    xs.get(idx).copied()
}
"""
        with TemporaryDirectory(prefix="tf-vec-slice-") as tmp:
            work = Path(tmp)
            src = work / "lib.rs"
            src.write_text(rs_code, encoding="utf-8")
            ir = extract_rust_ir(src, image=IMAGE)
            low = lower_rust_ir_to_blood(ir, allow_enums=True)

            for key in (
                "CommitLike.is_root",
                "CommitLike.is_merge",
                "CommitLike.primary_parent",
                "PktLike.is_flush",
            ):
                self.assertIn(key, low["methods"], f"expected {key} lowered; blocked={low['blocked']}")
            for key in ("slice_len", "slice_is_empty", "vec_len_i64"):
                self.assertIn(key, low["functions"], f"expected {key} lowered; blocked={low['blocked']}")

            pkg = work / "pkg"
            pkg.mkdir()
            (pkg / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (pkg / "port.blood").write_text(low["blood_code"], encoding="utf-8")

            # Empty, duplicate, large (256), and out-of-bounds cases
            big_vec = list(range(256))
            commit_cases = [
                [{"__struct__": "CommitLike", "fields": {"parents": ([], "std::vec::Vec<u64>")}}],
                [{"__struct__": "CommitLike", "fields": {"parents": ([7], "std::vec::Vec<u64>")}}],
                [{"__struct__": "CommitLike", "fields": {"parents": ([7, 7], "std::vec::Vec<u64>")}}],
                [{"__struct__": "CommitLike", "fields": {"parents": (big_vec, "std::vec::Vec<u64>")}}],
            ]
            for meth, ret_ty in (
                ("CommitLike.is_root", "bool"),
                ("CommitLike.is_merge", "bool"),
            ):
                entry = low["methods"][meth]
                rec = record_rust_cases(
                    src, meth, entry["orig_params"], ret_ty, commit_cases, image=IMAGE,
                )
                ok, diag = _verify_blood_package(
                    pkg, entry["symbol"], entry["params"], ret_ty, rec, image=IMAGE,
                )
                self.assertTrue(ok, f"{meth} failed: {diag}")

            slice_cases = [[[]], [[5, 5, 5]], [big_vec]]
            for fname, ret_ty in (("slice_len", "u64"), ("slice_is_empty", "bool")):
                entry = low["functions"][fname]
                rec = record_rust_cases(
                    src, fname, entry["orig_params"], ret_ty, slice_cases, image=IMAGE,
                )
                ok, diag = _verify_blood_package(
                    pkg, entry["symbol"], entry["params"], ret_ty, rec, image=IMAGE,
                )
                self.assertTrue(ok, f"{fname} failed: {diag}")

            # Verify empty / duplicate / large / OOB literal roundtrip for Vec<i64>
            vec_cases = [
                [[], 0],        # empty + OOB
                [[42], 0],      # single in-bounds
                [[42], 1],      # single OOB
                [[9, 9, 9], 2], # duplicate in-bounds
                [big_vec, 255], # large in-bounds
                [big_vec, 256], # large OOB
            ]
            if "vec_get_i64" in low["functions"]:
                entry = low["functions"]["vec_get_i64"]
                rec = record_rust_cases(
                    src, "vec_get_i64", entry["orig_params"], "Option<i64>", vec_cases, image=IMAGE,
                )
                ok, diag = _verify_blood_package(
                    pkg, entry["symbol"], entry["params"], "Option<i64>", rec, image=IMAGE,
                )
                self.assertTrue(ok, f"vec_get_i64 failed: {diag}")


if __name__ == "__main__":
    unittest.main()
