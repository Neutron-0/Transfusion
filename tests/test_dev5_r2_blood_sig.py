"""Focused unit tests for submodule-mangled matching in `blood_sig_matches`."""
from __future__ import annotations

import unittest

from transfusion.migrate_bridge import blood_sig_matches


class BloodSigMatchesSubmoduleTests(unittest.TestCase):
    def test_qualified_submodule_function_matches_mangled_port_name(self) -> None:
        blood_code = (
            "@derive(Copy, std.Eq)\n"
            "pub enum OutputUnit {\n"
            "    Sec\n"
            "    Min\n"
            "}\n\n"
            "pub fn port_parser__format_seconds(total: u64, unit: OutputUnit) -> u64 {\n"
            "    total\n"
            "}\n"
        )
        sig = blood_sig_matches(blood_code, "parser::format_seconds", 2)
        self.assertEqual(sig, ("port_parser__format_seconds", ["u64", "OutputUnit"], "u64"))

    def test_qualified_submodule_str_option_function(self) -> None:
        blood_code = (
            "pub fn port_parser__unit_multiplier(unit: str) -> Option<u64> {\n"
            "    .None\n"
            "}\n"
        )
        sig = blood_sig_matches(blood_code, "parser::unit_multiplier", 1)
        self.assertEqual(sig, ("port_parser__unit_multiplier", ["str"], "Option<u64>"))

    def test_nested_module_and_method_names(self) -> None:
        nested = "pub fn port_a__b__c__helper(x: i32) -> i32 {\n    x\n}\n"
        self.assertEqual(
            blood_sig_matches(nested, "a::b::c::helper", 1),
            ("port_a__b__c__helper", ["i32"], "i32"),
        )

        method = "pub fn port_Foo__bar(x: i64, y: i64) -> i64 {\n    x + y\n}\n"
        self.assertEqual(
            blood_sig_matches(method, "Foo.bar", 2),
            ("port_Foo__bar", ["i64", "i64"], "i64"),
        )

    def test_short_name_unique_mangled_fallback(self) -> None:
        blood_code = "pub fn port_parser__unit_multiplier(unit: str) -> Option<u64> {\n    .None\n}\n"
        self.assertEqual(
            blood_sig_matches(blood_code, "unit_multiplier", 1),
            ("port_parser__unit_multiplier", ["str"], "Option<u64>"),
        )

    def test_short_name_ambiguous_mangled_returns_none(self) -> None:
        blood_code = (
            "pub fn port_a__compute(x: i64) -> i64 {\n    x\n}\n\n"
            "pub fn port_b__compute(x: i64) -> i64 {\n    x + 1i64\n}\n"
        )
        self.assertIsNone(blood_sig_matches(blood_code, "compute", 1))
        self.assertEqual(
            blood_sig_matches(blood_code, "b::compute", 1),
            ("port_b__compute", ["i64"], "i64"),
        )

    def test_needs_and_fails_still_rejected(self) -> None:
        with_needs = "pub fn port_io_mod__read(x: i64) -> i64 needs IO {\n    x\n}\n"
        with_fails = "pub fn port_io_mod__parse(x: str) -> i64 fails ParseError {\n    0i64\n}\n"
        self.assertIsNone(blood_sig_matches(with_needs, "io_mod::read", 1))
        self.assertIsNone(blood_sig_matches(with_needs, "read", 1))
        self.assertIsNone(blood_sig_matches(with_fails, "io_mod::parse", 1))
        self.assertIsNone(blood_sig_matches(with_fails, "parse", 1))

    def test_param_count_mismatch_returns_none(self) -> None:
        blood_code = "pub fn port_parser__unit_multiplier(unit: str) -> Option<u64> {\n    .None\n}\n"
        self.assertIsNone(blood_sig_matches(blood_code, "parser::unit_multiplier", 2))

    def test_direct_unmangled_still_works(self) -> None:
        blood_code = "pub fn port_add(a: i64, b: i64) -> i64 {\n    a + b\n}\n"
        self.assertEqual(blood_sig_matches(blood_code, "add", 2), ("port_add", ["i64", "i64"], "i64"))
        plain = "fn sub(a: i64, b: i64) -> i64 {\n    a - b\n}\n"
        self.assertEqual(blood_sig_matches(plain, "sub", 2), ("sub", ["i64", "i64"], "i64"))


if __name__ == "__main__":
    unittest.main()
