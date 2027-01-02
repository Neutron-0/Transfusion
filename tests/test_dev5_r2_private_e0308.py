"""Tests for generic _tf_call_ wrapper type fixes in crate_port.py."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from transfusion.crate_port import (
    _extract_rust_fn_sig_hints,
    _record_crate_oracle_cases,
    _ret_conv_expr,
)


def _make_bin_crate(root: Path, mod_name: str, mod_src: str) -> tuple[Path, Path, Path, Path]:
    src_dir = root / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    vendor_dir = root / "vendor"
    vendor_dir.mkdir(parents=True, exist_ok=True)
    (root / "Cargo.toml").write_text(
        '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[[bin]]\nname = "demo"\npath = "src/main.rs"\n',
        encoding="utf-8",
    )
    main_rs = src_dir / "main.rs"
    main_rs.write_text(f"mod {mod_name};\nfn main() {{}}\n", encoding="utf-8")
    sub_rs = src_dir / f"{mod_name}.rs"
    sub_rs.write_text(mod_src, encoding="utf-8")
    return root, vendor_dir, main_rs, sub_rs


class ExtractRustSigHintsTests(unittest.TestCase):
    def test_single_and_multiline_signatures(self) -> None:
        src = (
            "fn short_to_long(flag: char) -> Option<&'static str> { None }\n"
            "fn take_value(\n"
            "    name: &str, // option name\n"
            "    inline: Option<String>,\n"
            "    args: &[String],\n"
            "    index: &mut usize,\n"
            ") -> Result<String, String> { Err(String::new()) }\n"
            "fn no_value(name: &str, inline: &Option<String>) -> Result<(), String> { Ok(()) }\n"
            "fn parse_num(name: &str, value: &str, min: usize, max: usize) -> Result<usize, String> { Ok(min) }\n"
        )
        self.assertEqual(
            _extract_rust_fn_sig_hints(src, "short_to_long"),
            (["char"], "Option<&'static str>"),
        )
        self.assertEqual(
            _extract_rust_fn_sig_hints(src, "take_value"),
            (["&str", "Option<String>", "&[String]", "&mut usize"], "Result<String, String>"),
        )
        self.assertEqual(
            _extract_rust_fn_sig_hints(src, "no_value"),
            (["&str", "&Option<String>"], "Result<(), String>"),
        )
        self.assertEqual(
            _extract_rust_fn_sig_hints(src, "parse_num"),
            (["&str", "&str", "usize", "usize"], "Result<usize, String>"),
        )

    def test_impl_method_signature(self) -> None:
        src = (
            "pub struct S;\n"
            "impl S {\n"
            "    fn count(&self, items: &[String]) -> usize { items.len() }\n"
            "}\n"
        )
        self.assertEqual(
            _extract_rust_fn_sig_hints(src, "count", ty_name="S"),
            (["&self", "&[String]"], "usize"),
        )

    def test_ret_conv_expr(self) -> None:
        self.assertEqual(_ret_conv_expr("f(x)", "usize", "u64"), "(f(x)) as u64")
        self.assertEqual(_ret_conv_expr("f(x)", "isize", "i64"), "(f(x)) as i64")
        self.assertEqual(_ret_conv_expr("f(x)", "Option<usize>", "Option<u64>"), "(f(x)).map(|_v| _v as u64)")
        self.assertEqual(_ret_conv_expr("f(x)", "Result<usize, String>", "Result<u64, String>"), "(f(x)).map(|_v| _v as u64)")
        self.assertEqual(_ret_conv_expr("f(x)", "usize", "usize"), "f(x)")


class PrivateWrapperTypeTests(unittest.TestCase):
    def test_option_static_str_return_preserved(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, _main_rs, sub_rs = _make_bin_crate(
                Path(td),
                "cli",
                "fn short_to_long(flag: char) -> Option<&'static str> { Some(\"w\") }\n",
            )
            captured: dict[str, str] = {}

            def fake_run(cmd, **kwargs):
                captured["sub"] = sub_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout='__TF_ORACLE_BEGIN__\nSOME\n"w"\n__TF_ORACLE_END__\n',
                    stderr="",
                )

            ir_fns = [
                {
                    "name": "short_to_long",
                    "path": "cli::short_to_long",
                    "params": [{"name": "flag", "ty": "char", "is_ref": False}],
                    "result": "std::option::Option<&'static str>",
                }
            ]
            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run):
                cases = _record_crate_oracle_cases(
                    crate_dir, crate_dir, vendor_dir, "demo", "cli::short_to_long",
                    ["char"], "Option<str>", [["w"]], {}, {},
                    ir_functions=ir_fns, force_in_crate=True, target_kind="bin",
                    target_bin="demo", is_private=True,
                )
            self.assertEqual(cases[0].expected, {"__option__": "Some", "value": "w", "ty": "str"})
            self.assertIn(
                "pub(crate) fn _tf_call_short_to_long(_p0: char) -> Option<&'static str> { short_to_long(_p0) }",
                captured["sub"],
            )

    def test_slice_param_and_mut_usize_copy_in_out(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, _main_rs, sub_rs = _make_bin_crate(
                Path(td),
                "cli",
                "fn take_value(\n"
                "    name: &str,\n"
                "    inline: Option<String>,\n"
                "    args: &[String],\n"
                "    index: &mut usize,\n"
                ") -> Result<String, String> { Ok(String::new()) }\n",
            )
            captured: dict[str, str] = {}

            def fake_run(cmd, **kwargs):
                captured["sub"] = sub_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout='__TF_ORACLE_BEGIN__\nOK\n""\n0\n__TF_ORACLE_END__\n',
                    stderr="",
                )

            ir_fns = [
                {
                    "name": "take_value",
                    "path": "cli::take_value",
                    "params": [
                        {"name": "name", "ty": "str", "is_ref": False},
                        {"name": "inline", "ty": "std::option::Option<std::string::String>", "is_ref": False},
                        {"name": "args", "ty": "[std::string::String]", "is_ref": False},
                        {"name": "index", "ty": "&mut u64", "is_ref": True},
                    ],
                    "result": "std::result::Result<std::string::String, std::string::String>",
                }
            ]
            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run):
                _record_crate_oracle_cases(
                    crate_dir, crate_dir, vendor_dir, "demo", "cli::take_value",
                    ["str", "std::option::Option<std::string::String>", "[std::string::String]", "&mut u64"],
                    "Result<str, str>",
                    [["w", {"__option__": "None"}, [], 0]],
                    {}, {},
                    ir_functions=ir_fns,
                    mut_ref_params=[False, False, False, True],
                    force_in_crate=True, target_kind="bin", target_bin="demo", is_private=True,
                )
            self.assertIn("_p2: &[std::string::String]", captured["sub"])
            self.assertIn("let mut _m3: usize = (*_p3) as usize;", captured["sub"])
            self.assertIn("take_value(_p0, _p1, _p2, &mut _m3)", captured["sub"])
            self.assertIn("*_p3 = _m3 as u64;", captured["sub"])

    def test_ref_option_param_borrows_in_wrapper(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, _main_rs, sub_rs = _make_bin_crate(
                Path(td),
                "cli",
                "fn no_value(name: &str, inline: &Option<String>) -> Result<(), String> { Ok(()) }\n",
            )
            captured: dict[str, str] = {}

            def fake_run(cmd, **kwargs):
                captured["sub"] = sub_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="__TF_ORACLE_BEGIN__\nOK\nUNIT\n__TF_ORACLE_END__\n",
                    stderr="",
                )

            ir_fns = [
                {
                    "name": "no_value",
                    "path": "cli::no_value",
                    "params": [
                        {"name": "name", "ty": "str", "is_ref": False},
                        {"name": "inline", "ty": "std::option::Option<std::string::String>", "is_ref": True},
                    ],
                    "result": "std::result::Result<(), std::string::String>",
                }
            ]
            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run):
                _record_crate_oracle_cases(
                    crate_dir, crate_dir, vendor_dir, "demo", "cli::no_value",
                    ["str", "std::option::Option<std::string::String>"],
                    "Result<(), str>",
                    [["h", {"__option__": "None"}]],
                    {}, {},
                    ir_functions=ir_fns, force_in_crate=True, target_kind="bin",
                    target_bin="demo", is_private=True,
                )
            self.assertIn("no_value(_p0, &_p1)", captured["sub"])

    def test_result_usize_and_scalar_usize_return(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, _main_rs, sub_rs = _make_bin_crate(
                Path(td),
                "render",
                "fn pixel_width(text: &str, spacing: usize, shadow: bool) -> usize { spacing }\n"
                "fn parse_num(name: &str, value: &str, min: usize, max: usize) -> Result<usize, String> { Ok(min) }\n",
            )
            captured: dict[str, str] = {}

            def fake_run_pw(cmd, **kwargs):
                captured["pw"] = sub_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="__TF_ORACLE_BEGIN__\n3\n__TF_ORACLE_END__\n",
                    stderr="",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run_pw):
                cases = _record_crate_oracle_cases(
                    crate_dir, crate_dir, vendor_dir, "demo", "render::pixel_width",
                    ["str", "usize", "bool"], "u64", [["a", 3, False]], {}, {},
                    ir_functions=[{
                        "name": "pixel_width",
                        "path": "render::pixel_width",
                        "params": [
                            {"name": "text", "ty": "str", "is_ref": False},
                            {"name": "spacing", "ty": "u64", "is_ref": False},
                            {"name": "shadow", "ty": "bool", "is_ref": False},
                        ],
                        "result": "u64",
                    }],
                    force_in_crate=True, target_kind="bin", target_bin="demo", is_private=True,
                )
            self.assertEqual(cases[0].expected, 3)
            self.assertIn(
                "pub(crate) fn _tf_call_pixel_width(_p0: &str, _p1: usize, _p2: bool) -> u64 { (pixel_width(_p0, _p1, _p2)) as u64 }",
                captured["pw"],
            )

            def fake_run_pn(cmd, **kwargs):
                captured["pn"] = sub_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="__TF_ORACLE_BEGIN__\nOK\n1\n__TF_ORACLE_END__\n",
                    stderr="",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run_pn):
                cases_pn = _record_crate_oracle_cases(
                    crate_dir, crate_dir, vendor_dir, "demo", "render::parse_num",
                    ["str", "str", "usize", "usize"], "Result<u64, str>", [["w", "1", 1, 10]], {}, {},
                    ir_functions=[{
                        "name": "parse_num",
                        "path": "render::parse_num",
                        "params": [
                            {"name": "name", "ty": "str", "is_ref": False},
                            {"name": "value", "ty": "str", "is_ref": False},
                            {"name": "min", "ty": "u64", "is_ref": False},
                            {"name": "max", "ty": "u64", "is_ref": False},
                        ],
                        "result": "std::result::Result<usize, std::string::String>",
                    }],
                    force_in_crate=True, target_kind="bin", target_bin="demo", is_private=True,
                )
            self.assertEqual(cases_pn[0].expected, {"__result__": "Ok", "value": 1, "ty": "u64"})
            self.assertIn(
                "pub(crate) fn _tf_call_parse_num(_p0: &str, _p1: &str, _p2: usize, _p3: usize) -> Result<usize, std::string::String> { parse_num(_p0, _p1, _p2, _p3) }",
                captured["pn"],
            )


if __name__ == "__main__":
    unittest.main()
