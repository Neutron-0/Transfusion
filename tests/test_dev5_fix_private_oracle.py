"""Tests for private free functions and methods in submodules inside the in-crate oracle."""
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

from transfusion.core import Problem
from transfusion.crate_port import _record_crate_oracle_cases


def _make_crate(root: Path, *, is_bin: bool = False) -> tuple[Path, Path, Path, Path]:
    src_dir = root / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    vendor_dir = root / "vendor"
    vendor_dir.mkdir(parents=True, exist_ok=True)
    if is_bin:
        cargo = '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n\n[[bin]]\nname = "demo"\npath = "src/main.rs"\n'
        entry_rs = src_dir / "main.rs"
        entry_rs.write_text("mod parser;\nfn main() {}\n", encoding="utf-8")
    else:
        cargo = '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n'
        entry_rs = src_dir / "lib.rs"
        entry_rs.write_text("pub mod parser;\n", encoding="utf-8")
    (root / "Cargo.toml").write_text(cargo, encoding="utf-8")
    sub_rs = src_dir / "parser.rs"
    sub_rs.write_text(
        "fn unit_multiplier(unit: &str) -> Option<u64> {\n"
        "    match unit { \"s\" => Some(1), _ => None }\n"
        "}\n"
        "\n"
        "pub struct Counter { val: i64 }\n"
        "impl Counter {\n"
        "    fn bump(&self, delta: i64) -> i64 { self.val + delta }\n"
        "    fn secret_add(a: i64, b: i64) -> i64 { a + b }\n"
        "}\n",
        encoding="utf-8",
    )
    return root, vendor_dir, entry_rs, sub_rs


class PrivateSubmoduleOracleTests(unittest.TestCase):
    def test_private_free_fn_in_submodule_injects_wrapper_and_restores(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, main_rs, parser_rs = _make_crate(Path(td), is_bin=True)
            orig_main = main_rs.read_text(encoding="utf-8")
            orig_parser = parser_rs.read_text(encoding="utf-8")
            captured: dict[str, str] = {}

            def fake_run(cmd, **kwargs):
                captured["main"] = main_rs.read_text(encoding="utf-8")
                captured["parser"] = parser_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="__TF_ORACLE_BEGIN__\nSOME\n1\nNONE\n__TF_ORACLE_END__\n",
                    stderr="",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run):
                cases = _record_crate_oracle_cases(
                    crate_dir,
                    crate_dir,
                    vendor_dir,
                    "demo",
                    "parser::unit_multiplier",
                    ["str"],
                    "Option<u64>",
                    [["s"], ["x"]],
                    {},
                    {},
                    force_in_crate=True,
                    target_kind="bin",
                    target_bin="demo",
                    is_private=True,
                )

            self.assertEqual(len(cases), 2)
            self.assertEqual(cases[0].expected, {"__option__": "Some", "value": 1, "ty": "u64"})
            self.assertEqual(cases[1].expected, {"__option__": "None"})
            # Wrapper lives in parser.rs with &str param (not String) and pub(crate) #[cfg(test)].
            self.assertIn("#[cfg(test)]", captured["parser"])
            self.assertIn(
                "pub(crate) fn _tf_call_unit_multiplier(_p0: &str) -> Option<u64> { unit_multiplier(_p0) }",
                captured["parser"],
            )
            # _tf_oracle_mod calls the wrapper instead of the private function directly.
            self.assertIn("crate::parser::_tf_call_unit_multiplier(_a0)", captured["main"])
            # Files are restored verbatim after the oracle run.
            self.assertEqual(main_rs.read_text(encoding="utf-8"), orig_main)
            self.assertEqual(parser_rs.read_text(encoding="utf-8"), orig_parser)

    def test_private_free_fn_restores_files_on_failure(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, lib_rs, parser_rs = _make_crate(Path(td), is_bin=False)
            orig_lib = lib_rs.read_text(encoding="utf-8")
            orig_parser = parser_rs.read_text(encoding="utf-8")

            def failing_run(cmd, **kwargs):
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=101,
                    stdout="",
                    stderr="error[E0001]: simulated failure\n",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=failing_run):
                with self.assertRaises(Problem):
                    _record_crate_oracle_cases(
                        crate_dir,
                        crate_dir,
                        vendor_dir,
                        "demo",
                        "parser::unit_multiplier",
                        ["str"],
                        "Option<u64>",
                        [["s"]],
                        {},
                        {},
                        force_in_crate=True,
                        is_private=True,
                    )

            self.assertEqual(lib_rs.read_text(encoding="utf-8"), orig_lib)
            self.assertEqual(parser_rs.read_text(encoding="utf-8"), orig_parser)

    def test_private_method_and_assoc_fn_in_submodule(self) -> None:
        with TemporaryDirectory() as td:
            crate_dir, vendor_dir, lib_rs, parser_rs = _make_crate(Path(td), is_bin=False)
            orig_lib = lib_rs.read_text(encoding="utf-8")
            orig_parser = parser_rs.read_text(encoding="utf-8")
            ir_structs = {
                "Counter": {
                    "name": "Counter",
                    "path": "parser::Counter",
                    "fields": [{"name": "val", "ty": "i64", "public": True}],
                }
            }
            ir_methods = [
                {
                    "type": "Counter",
                    "name": "bump",
                    "public": False,
                    "params": [
                        {"name": "self", "ty": "Counter", "is_ref": True},
                        {"name": "delta", "ty": "i64", "is_ref": False},
                    ],
                },
                {
                    "type": "Counter",
                    "name": "secret_add",
                    "public": False,
                    "params": [
                        {"name": "a", "ty": "i64", "is_ref": False},
                        {"name": "b", "ty": "i64", "is_ref": False},
                    ],
                },
            ]

            captured_m: dict[str, str] = {}

            def fake_run_m(cmd, **kwargs):
                captured_m["lib"] = lib_rs.read_text(encoding="utf-8")
                captured_m["parser"] = parser_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="__TF_ORACLE_BEGIN__\n7\n__TF_ORACLE_END__\n",
                    stderr="",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run_m):
                cases_m = _record_crate_oracle_cases(
                    crate_dir,
                    crate_dir,
                    vendor_dir,
                    "demo",
                    "Counter.bump",
                    ["Counter", "i64"],
                    "i64",
                    [[{"__struct__": "Counter", "fields": {"val": (5, "i64")}}, 2]],
                    ir_structs,
                    {},
                    ir_methods=ir_methods,
                    force_in_crate=True,
                    is_private=True,
                )

            self.assertEqual(cases_m[0].expected, 7)
            self.assertIn("impl Counter {", captured_m["parser"])
            self.assertIn("pub(crate) fn _tf_call_bump(&self, _p1: i64) -> i64 { self.bump(_p1) }", captured_m["parser"])
            self.assertIn("(_a0)._tf_call_bump(_a1)", captured_m["lib"])
            self.assertEqual(lib_rs.read_text(encoding="utf-8"), orig_lib)
            self.assertEqual(parser_rs.read_text(encoding="utf-8"), orig_parser)

            captured_a: dict[str, str] = {}

            def fake_run_a(cmd, **kwargs):
                captured_a["lib"] = lib_rs.read_text(encoding="utf-8")
                captured_a["parser"] = parser_rs.read_text(encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout="__TF_ORACLE_BEGIN__\n9\n__TF_ORACLE_END__\n",
                    stderr="",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run_a):
                cases_a = _record_crate_oracle_cases(
                    crate_dir,
                    crate_dir,
                    vendor_dir,
                    "demo",
                    "Counter.secret_add",
                    ["i64", "i64"],
                    "i64",
                    [[4, 5]],
                    ir_structs,
                    {},
                    ir_methods=ir_methods,
                    force_in_crate=True,
                    is_private=True,
                )

            self.assertEqual(cases_a[0].expected, 9)
            self.assertIn(
                "pub(crate) fn _tf_call_Counter_secret_add(_p0: i64, _p1: i64) -> i64 { Counter::secret_add(_p0, _p1) }",
                captured_a["parser"],
            )
            self.assertIn("crate::parser::_tf_call_Counter_secret_add(_a0, _a1)", captured_a["lib"])
            self.assertEqual(lib_rs.read_text(encoding="utf-8"), orig_lib)
            self.assertEqual(parser_rs.read_text(encoding="utf-8"), orig_parser)


if __name__ == "__main__":
    unittest.main()
