"""Differential tests for Rust Option<T> and Result<T, E> lowering and crate oracle verification."""
from __future__ import annotations

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.crate_port import evaluate_cargo_root
from transfusion.port import DEFAULT_SANDBOX_IMAGE


def _has_sandbox() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _has_sandbox()


class RustOptionResultTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_option_and_result_with_non_copy_error_enum_verify(self):
        with TemporaryDirectory(prefix="tf-opt-res-") as tmp:
            root = Path(tmp) / "opt_res_crate"
            (root / "src").mkdir(parents=True)
            (root / "Cargo.toml").write_text(
                '[package]\nname = "opt_res_crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                "#[derive(Debug, Clone, PartialEq, Eq)]\n"
                "pub enum MyError {\n"
                "    BadMsg(String),\n"
                "    BadCode(u8),\n"
                "}\n\n"
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub enum Kind {\n"
                "    Blob,\n"
                "    Tree,\n"
                "}\n\n"
                "impl Kind {\n"
                "    pub fn from_u8(val: u8) -> Result<Self, MyError> {\n"
                "        match val {\n"
                "            1 => Ok(Self::Blob),\n"
                "            2 => Ok(Self::Tree),\n"
                "            other => Err(MyError::BadCode(other)),\n"
                "        }\n"
                "    }\n"
                "}\n\n"
                "pub fn maybe_pos(x: i32) -> Option<i32> {\n"
                "    if x > 0 { Some(x) } else { None }\n"
                "}\n\n"
                "pub fn check_nonzero(x: u8) -> Result<(), MyError> {\n"
                "    if x == 0 { Err(MyError::BadCode(0)) } else { Ok(()) }\n"
                "}\n",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("opt_res_crate", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["Kind.from_u8"]["status"], "verified", by_name.get("Kind.from_u8"))
            self.assertEqual(by_name["maybe_pos"]["status"], "verified", by_name.get("maybe_pos"))
            self.assertEqual(by_name["check_nonzero"]["status"], "verified", by_name.get("check_nonzero"))
