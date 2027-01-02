"""Tests for DefId resolution, dependency-ordered type lowering, and DefId-keyed std table."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from transfusion.def_id_resolve import (
    build_def_id_tables,
    merge_crate_irs,
    resolve_ir_node_by_def_id,
)
from transfusion.rust_ir import lower_rust_ir_to_blood
from transfusion.std_table import lookup_std, select_used_std_blocks


def _has_docker() -> bool:
    try:
        r = subprocess.run(
            ["docker", "image", "inspect", "tf-sandbox-clean:latest"],
            capture_output=True, timeout=10,
        )
        return r.returncode == 0
    except Exception:
        return False


class DefIdResolveTests(unittest.TestCase):
    def test_duplicate_names_and_lib_bin_merge_by_def_id(self) -> None:
        lib_ir = {
            "crate": "mylib",
            "crate_type": "lib",
            "structs": [
                {"name": "Item", "def_id": "mylib:1111aaaa", "def_path": "mylib::a::Item", "fields": []},
                {"name": "Item", "def_id": "mylib:2222bbbb", "def_path": "mylib::b::Item", "fields": []},
            ],
            "enums": [],
            "functions": [
                {"name": "run", "def_id": "mylib:3333cccc", "def_path": "mylib::inner::run", "params": [], "result": "()", "body": {"kind": "unit", "ty": "()"}},
            ],
            "methods": [],
            "consts": [
                {"name": "VER", "def_id": "mylib:4444dddd", "def_path": "mylib::VER", "ty": "u64", "expr": {"kind": "lit", "ty": "u64", "value": "7"}},
            ],
        }
        bin_ir = {
            "crate": "mybin",
            "crate_type": "bin",
            "structs": [
                {"name": "Item", "def_id": "mylib:1111aaaa", "def_path": "mylib::a::Item", "fields": []},
            ],
            "enums": [],
            "functions": [
                {"name": "main", "def_id": "mybin:5555eeee", "def_path": "mybin::main", "params": [], "result": "()", "body": {"kind": "unit", "ty": "()"}},
            ],
            "methods": [],
            "consts": [],
        }
        merged = merge_crate_irs([lib_ir, bin_ir])
        self.assertEqual(len(merged["structs"]), 2)
        did_to_name, const_defs = build_def_id_tables(merged)
        self.assertNotEqual(did_to_name["mylib:1111aaaa"], did_to_name["mylib:2222bbbb"])
        self.assertEqual(did_to_name["mybin:5555eeee"], "main")
        # Re-export/alias path text is ignored when def_id matches.
        call_node = {"kind": "path", "path": "aliased_run", "def_id": "mylib:3333cccc", "ty": "()"}
        resolved = resolve_ir_node_by_def_id(call_node, did_to_name, const_defs)
        self.assertEqual(resolved["path"], did_to_name["mylib:3333cccc"])
        # Cross-crate const resolved by DefId.
        const_node = {"kind": "path", "path": "reexport::VER", "def_id": "mylib:4444dddd", "ty": "u64"}
        resolved_c = resolve_ir_node_by_def_id(const_node, did_to_name, const_defs)
        self.assertEqual(resolved_c["kind"], "const_ref")
        self.assertEqual(resolved_c["expr"]["value"], "7")


class DependencyOrderedTypesTests(unittest.TestCase):
    def test_struct_depends_on_enum_and_struct_in_any_order(self) -> None:
        ir = {
            "structs": [
                {"name": "Report", "public": True, "fields": [{"name": "items", "ty": "Vec<Finding>", "public": True}]},
                {"name": "Finding", "public": True, "fields": [{"name": "sev", "ty": "Severity", "public": True}, {"name": "msg", "ty": "&'static str", "public": True}]},
            ],
            "enums": [
                {"name": "Severity", "public": True, "variants": [{"name": "Low", "kind": "unit", "fields": []}, {"name": "High", "kind": "unit", "fields": []}]},
            ],
            "functions": [],
            "methods": [],
        }
        res = lower_rust_ir_to_blood(ir)
        self.assertEqual(res["blocked"], [])
        self.assertIn("Severity", res["enums"])
        self.assertIn("Finding", res["structs"])
        self.assertIn("Report", res["structs"])

    def test_ordering_box_recursive_and_char_array(self) -> None:
        ir = {
            "structs": [
                {"name": "Pair", "public": True, "fields": [{"name": "ord", "ty": "std::cmp::Ordering", "public": True}, {"name": "cs", "ty": "[char; 2]", "public": True}]},
            ],
            "enums": [
                {
                    "name": "Expr",
                    "public": True,
                    "variants": [
                        {"name": "Num", "kind": "tuple", "fields": [{"name": "0", "ty": "i64"}]},
                        {"name": "Neg", "kind": "tuple", "fields": [{"name": "0", "ty": "Box<Expr>"}]},
                    ],
                },
            ],
            "functions": [],
            "methods": [],
        }
        res = lower_rust_ir_to_blood(ir)
        self.assertEqual(res["blocked"], [])
        self.assertIn("Pair", res["structs"])
        self.assertIn("Expr", res["enums"])

    def test_root_blocker_reported_with_blocked_by(self) -> None:
        ir = {
            "structs": [
                {"name": "Outer", "public": True, "fields": [{"name": "inner", "ty": "Inner", "public": True}]},
                {"name": "Inner", "public": True, "fields": [{"name": "bad", "ty": "NonExistentForeignType", "public": True}]},
            ],
            "enums": [],
            "functions": [],
            "methods": [],
        }
        res = lower_rust_ir_to_blood(ir)
        by_name = {b["name"]: b for b in res["blocked"]}
        self.assertIn("Inner", by_name)
        self.assertIn("Outer", by_name)
        self.assertEqual(by_name["Outer"].get("blocked_by"), "Inner")


class StdTableTests(unittest.TestCase):
    def test_std_table_lookup_and_minimal_emit(self) -> None:
        m_is_file = lookup_std("std::path::Path::is_file")
        self.assertIsNotNone(m_is_file)
        assert m_is_file is not None
        self.assertEqual(m_is_file.helper, "_tf_path_is_file")
        self.assertEqual(m_is_file.needs_effect, "std.sys.Fs")

        m_alpha = lookup_std("core::num::<impl u8>::is_ascii_alphabetic")
        self.assertIsNotNone(m_alpha)
        assert m_alpha is not None
        self.assertEqual(m_alpha.helper, "_tf_is_ascii_alphabetic_u8")

        blocks = select_used_std_blocks({"_tf_u128_cmp"})
        # Transitive dependency Ordering and _tf_cmp_u64 and U128 are included; unrelated helpers are not.
        self.assertIn("_tf_u128_cmp", blocks)
        self.assertIn("_tf_cmp_u64", blocks)
        self.assertIn("Ordering", blocks)
        self.assertIn("U128", blocks)
        self.assertNotIn("_tf_str_chars", blocks)
        self.assertNotIn("_tf_path_is_file", blocks)

    @unittest.skipUnless(_has_docker(), "Docker sandbox unavailable")
    def test_rust_std_blood_helpers_build_and_match_behavior(self) -> None:
        blocks = select_used_std_blocks({
            "_tf_is_ascii_hexdigit_u8",
            "_tf_is_ascii_alphabetic_u8",
            "_tf_u8_to_ascii_lowercase",
            "_tf_u8_to_ascii_uppercase",
            "_tf_str_to_ascii_uppercase",
            "_tf_str_split_once",
            "_tf_str_chars",
            "_tf_path_is_file",
            "_tf_path_join",
        })
        main_src = (
            "\n\n".join(blocks.values())
            + "\n\npub fn main() -> u8 {\n"
            + "    provide { std.sys.Host } {\n"
            + "        assert(_tf_is_ascii_hexdigit_u8(48u8))\n"
            + "        assert(_tf_is_ascii_hexdigit_u8(102u8))\n"
            + "        assert(!_tf_is_ascii_hexdigit_u8(103u8))\n"
            + "        assert(_tf_is_ascii_alphabetic_u8(65u8))\n"
            + "        assert(!_tf_is_ascii_alphabetic_u8(48u8))\n"
            + "        assert(_tf_u8_to_ascii_lowercase(65u8) == 97u8)\n"
            + "        assert(_tf_u8_to_ascii_uppercase(97u8) == 65u8)\n"
            + '        assert(_tf_str_to_ascii_uppercase("abZ!") == "ABZ!")\n'
            + '        let cs = _tf_str_chars("aé🦀")\n'
            + "        assert(cs.len() == 3u64)\n"
            + "        assert(cs[0u64] == 97u32)\n"
            + "        assert(cs[1u64] == 233u32)\n"
            + "        assert(cs[2u64] == 129408u32)\n"
            + '        assert(!_tf_path_is_file("/tmp"))\n'
            + '        assert(_tf_path_is_file("/pkg/main.blood"))\n'
            + "        0u8\n"
            + "    }\n"
            + "}\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "package.blood").write_text('Package {\n    name: "t"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (p / "main.blood").write_text(main_src, encoding="utf-8")
            r = subprocess.run(
                ["docker", "run", "--rm", "--network=none", "-v", f"{p}:/pkg", "-w", "/pkg",
                 "tf-sandbox-clean:latest", "blood", "run", "main"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, f"blood run failed:\n{r.stdout}\n{r.stderr}")


if __name__ == "__main__":
    unittest.main()
