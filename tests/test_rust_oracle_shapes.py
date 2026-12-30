"""Tests for generic oracle harness: structs, enums, Vec, maps, sets, and negative rejection."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import Problem
from transfusion.crate_port import _crate_rust_literal
from transfusion.port import (
    DEFAULT_SANDBOX_IMAGE,
    PortCase,
    _check_docker,
    _generate_inputs_for_ir,
    _verify_blood_package,
)
from transfusion.rust_ir import _check_ty

IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or DEFAULT_SANDBOX_IMAGE


def _docker_ok() -> bool:
    try:
        _check_docker(IMAGE)
        return True
    except Exception:
        return False


class OracleHarnessUnitTests(unittest.TestCase):
    def test_check_ty_qualified_and_option_ref(self) -> None:
        self.assertEqual(
            _check_ty("std::vec::Vec<snapshot::manifest::ManifestEntry>", {"ManifestEntry"}),
            "Vec<ManifestEntry>",
        )
        self.assertEqual(
            _check_ty("Option<&ObjectId>", {"ObjectId"}),
            "Option<ObjectId>",
        )
        with self.assertRaises(Problem):
            _check_ty("Option<&mut ObjectId>", {"ObjectId"})
        with self.assertRaises(Problem):
            _check_ty("&ObjectId", {"ObjectId"})

    def test_generate_inputs_all_shapes_and_blocks(self) -> None:
        structs = {
            "Item": {"name": "Item", "fields": [{"name": "id", "ty": "u64", "public": True}]},
            "Bag": {"name": "Bag", "fields": [{"name": "items", "ty": "std::vec::Vec<mod_a::Item>", "public": True}]},
        }
        enums = {
            "Packet": {
                "name": "Packet",
                "variants": [
                    {"name": "Data", "kind": "tuple", "fields": [{"name": "f0", "ty": "std::vec::Vec<u8>"}]},
                    {"name": "Flush", "kind": "unit", "fields": []},
                    {"name": "Meta", "kind": "struct", "fields": [{"name": "code", "ty": "i64"}]},
                ],
            },
        }
        rows = _generate_inputs_for_ir(
            ["Bag", "Packet", "std::collections::HashMap<String, i64>", "std::collections::HashSet<u64>"],
            structs,
            enums,
            8, 42, -10, 10,
        )
        self.assertTrue(len(rows) >= 4)
        self.assertTrue(any(r[1]["variant"] == "Data" and r[1]["fields"] for r in rows))
        self.assertTrue(any(r[1]["variant"] == "Flush" for r in rows))
        self.assertTrue(any(r[1]["variant"] == "Meta" and "code" in r[1]["named_fields"] for r in rows))
        self.assertIn("__map__", rows[0][2])
        self.assertIn("__set__", rows[0][3])
        # Struct with Vec field must cover empty, single, duplicate, and many
        bag_lens = [len(r[0]["fields"]["items"][0]) for r in rows]
        self.assertTrue(0 in bag_lens and 1 in bag_lens and 2 in bag_lens and any(n >= 4 for n in bag_lens), bag_lens)
        # Enum tuple variant with Vec field must cover empty, single, duplicate, and many
        pkt_data_lens = [len(r[1]["fields"][0][0]) for r in rows if r[1]["variant"] == "Data"]
        self.assertTrue(0 in pkt_data_lens and 1 in pkt_data_lens and 2 in pkt_data_lens and any(n >= 4 for n in pkt_data_lens), pkt_data_lens)
        # HashMap must cover empty, single, duplicate key, and many
        map_entries = [r[2]["__map__"] for r in rows]
        self.assertTrue(any(len(m) == 0 for m in map_entries))
        self.assertTrue(any(len(m) == 1 for m in map_entries))
        self.assertTrue(any(len(m) == 2 and m[0][0] == m[1][0] for m in map_entries))
        self.assertTrue(any(len(m) >= 3 for m in map_entries))
        # HashSet must cover empty, single, duplicate value, and many
        set_entries = [r[3]["__set__"] for r in rows]
        self.assertTrue(any(len(s) == 0 for s in set_entries))
        self.assertTrue(any(len(s) == 1 for s in set_entries))
        self.assertTrue(any(len(s) == 2 and s[0] == s[1] for s in set_entries))
        self.assertTrue(any(len(s) >= 3 for s in set_entries))

        # Blocked types
        with self.assertRaises(Problem):
            _generate_inputs_for_ir(["std::collections::BTreeMap<String, i64>"], structs, enums, 4, 1, 0, 10)
        with self.assertRaises(Problem):
            _generate_inputs_for_ir(["UnknownType"], structs, enums, 4, 1, 0, 10)

    def test_crate_rust_literal_nested_qualified_and_private_ctor_blocked(self) -> None:
        structs = {
            "Oid": {
                "name": "Oid",
                "path": "core::Oid",
                "is_tuple": True,
                "fields": [{"name": "f0", "ty": "[u8; 2]", "public": False}],
            },
            "PrivNoCtor": {
                "name": "PrivNoCtor",
                "path": "core::PrivNoCtor",
                "is_tuple": True,
                "fields": [{"name": "f0", "ty": "u64", "public": False}],
            },
        }
        enums = {
            "Pkt": {
                "name": "Pkt",
                "path": "proto::Pkt",
                "variants": [
                    {"name": "Data", "kind": "tuple", "fields": [{"name": "f0", "ty": "std::vec::Vec<u8>"}]},
                    {"name": "Named", "kind": "struct", "fields": [{"name": "v", "ty": "u64"}]},
                ],
            },
        }
        vec_val = [{"__struct__": "Oid", "fields": {"f0": ([1, 2], "[u8; 2]")}}]
        lit = _crate_rust_literal(vec_val, "std::vec::Vec<Oid>", "my_crate", structs, enums, {"Oid": "from_bytes"})
        self.assertEqual(lit, "vec![my_crate::core::Oid::from_bytes([1_u8, 2_u8])]")

        enum_lit = _crate_rust_literal(
            {"__enum__": "Pkt", "variant": "Data", "fields": [([9, 8], "std::vec::Vec<u8>")]},
            "Pkt", "my_crate", structs, enums,
        )
        self.assertEqual(enum_lit, "my_crate::proto::Pkt::Data(vec![9_u8, 8_u8])")

        named_lit = _crate_rust_literal(
            {"__enum__": "Pkt", "variant": "Named", "named_fields": {"v": (5, "u64")}},
            "Pkt", "my_crate", structs, enums,
        )
        self.assertEqual(named_lit, "my_crate::proto::Pkt::Named { v: 5_u64 }")

        with self.assertRaises(Problem):
            _crate_rust_literal(
                {"__struct__": "PrivNoCtor", "fields": {"f0": (7, "u64")}},
                "PrivNoCtor", "my_crate", structs, enums, {},
            )


@unittest.skipUnless(_docker_ok(), "Docker sandbox unavailable")
class OracleShapesRejectionTests(unittest.TestCase):
    def _run_pkg(self, code: str, sym: str, params: list[str], ret: str, cases: list[PortCase]) -> bool:
        with TemporaryDirectory(prefix="tf-shape-test-") as tmp:
            pkg = Path(tmp)
            (pkg / "package.blood").write_text('Package {\n    name: "port"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (pkg / "port.blood").write_text(code, encoding="utf-8")
            ok, _ = _verify_blood_package(pkg, sym, params, ret, cases, image=IMAGE)
            return ok

    def test_order_independent_map_and_set_and_rejections(self) -> None:
        map_code = """
pub fn make_map(flip: bool) -> Map<str, i64> {
    let m = Map.new<str, i64>()
    if flip {
        m.replace(move "b", move 2i64)
        m.replace(move "a", move 1i64)
    } else {
        m.replace(move "a", move 1i64)
        m.replace(move "b", move 2i64)
    }
    m
}
"""
        expected_map = {"__map__": [("a", 1), ("b", 2)], "kty": "str", "vty": "i64"}
        # Reversed insertion order MUST pass
        self.assertTrue(self._run_pkg(map_code, "make_map", ["bool"], "Map<str, i64>", [PortCase([True], expected_map)]))
        # Wrong value MUST fail
        wrong_val = {"__map__": [("a", 1), ("b", 99)], "kty": "str", "vty": "i64"}
        self.assertFalse(self._run_pkg(map_code, "make_map", ["bool"], "Map<str, i64>", [PortCase([True], wrong_val)]))
        # Missing key / wrong length MUST fail
        short_map = {"__map__": [("a", 1)], "kty": "str", "vty": "i64"}
        self.assertFalse(self._run_pkg(map_code, "make_map", ["bool"], "Map<str, i64>", [PortCase([True], short_map)]))

        set_code = """
pub fn make_set(flip: bool) -> Set<i64> {
    let s = Set.new<i64>()
    if flip {
        s.insert(move 30i64)
        s.insert(move 10i64)
    } else {
        s.insert(move 10i64)
        s.insert(move 30i64)
    }
    s
}
"""
        expected_set = {"__set__": [10, 30], "ty": "i64"}
        # Reversed insertion order MUST pass
        self.assertTrue(self._run_pkg(set_code, "make_set", ["bool"], "Set<i64>", [PortCase([True], expected_set)]))
        # Wrong element MUST fail
        wrong_set = {"__set__": [10, 99], "ty": "i64"}
        self.assertFalse(self._run_pkg(set_code, "make_set", ["bool"], "Set<i64>", [PortCase([True], wrong_set)]))

    def test_struct_enum_vec_option_struct_rejections(self) -> None:
        code = """
@derive(Copy, std.Eq)
pub struct Pair {
    pub a: i64,
    pub b: i64,
}

@derive(std.Eq)
pub enum Msg {
    Empty,
    Num(i64),
}

pub fn make_pair() -> Pair {
    Pair { a: 3i64, b: 4i64 }
}

pub fn make_msg() -> Msg {
    Msg.Num(7i64)
}

pub fn make_vec() -> Vec<i64> {
    let v = Vec.new<i64>()
    v.push(10i64)
    v.push(20i64)
    v
}

pub fn make_opt_pair(some: bool) -> Option<Pair> {
    if some {
        .Some(Pair { a: 1i64, b: 2i64 })
    } else {
        .None
    }
}
"""
        # Struct
        good_pair = {"__struct__": "Pair", "fields": {"a": (3, "i64"), "b": (4, "i64")}}
        bad_pair = {"__struct__": "Pair", "fields": {"a": (3, "i64"), "b": (9, "i64")}}
        self.assertTrue(self._run_pkg(code, "make_pair", [], "Pair", [PortCase([], good_pair)]))
        self.assertFalse(self._run_pkg(code, "make_pair", [], "Pair", [PortCase([], bad_pair)]))

        # Enum
        good_msg = {"__enum__": "Msg", "variant": "Num", "fields": [(7, "i64")]}
        bad_payload = {"__enum__": "Msg", "variant": "Num", "fields": [(8, "i64")]}
        bad_variant = {"__enum__": "Msg", "variant": "Empty"}
        self.assertTrue(self._run_pkg(code, "make_msg", [], "Msg", [PortCase([], good_msg)]))
        self.assertFalse(self._run_pkg(code, "make_msg", [], "Msg", [PortCase([], bad_payload)]))
        self.assertFalse(self._run_pkg(code, "make_msg", [], "Msg", [PortCase([], bad_variant)]))

        # Vec
        good_vec = {"__vec__": [10, 20], "ty": "i64"}
        bad_vec_el = {"__vec__": [10, 21], "ty": "i64"}
        bad_vec_len = {"__vec__": [10], "ty": "i64"}
        self.assertTrue(self._run_pkg(code, "make_vec", [], "Vec<i64>", [PortCase([], good_vec)]))
        self.assertFalse(self._run_pkg(code, "make_vec", [], "Vec<i64>", [PortCase([], bad_vec_el)]))
        self.assertFalse(self._run_pkg(code, "make_vec", [], "Vec<i64>", [PortCase([], bad_vec_len)]))

        # Option<Struct>
        good_opt = {"__option__": "Some", "value": {"__struct__": "Pair", "fields": {"a": (1, "i64"), "b": (2, "i64")}}, "ty": "Pair"}
        bad_opt = {"__option__": "Some", "value": {"__struct__": "Pair", "fields": {"a": (1, "i64"), "b": (99, "i64")}}, "ty": "Pair"}
        self.assertTrue(self._run_pkg(code, "make_opt_pair", ["bool"], "Option<Pair>", [PortCase([True], good_opt)]))
        self.assertFalse(self._run_pkg(code, "make_opt_pair", ["bool"], "Option<Pair>", [PortCase([True], bad_opt)]))


if __name__ == "__main__":
    unittest.main()
