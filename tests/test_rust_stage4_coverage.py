from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic, mkdir
from transfusion.port import (
    DEFAULT_SANDBOX_IMAGE,
    _verify_blood_package,
    extract_ir_constants,
    generate_inputs_with_meta,
    port_single_function,
    record_rust_cases,
)
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood


def _has_sandbox() -> bool:
    import subprocess
    try:
        return subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(_has_sandbox(), f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
class Stage4CoverageTests(unittest.TestCase):
    def test_string_building_formatting_and_int_to_string(self) -> None:
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "s4.rs"
            rs.write_text(
                """
pub fn build_greeting(name: &str) -> String {
    let mut s = String::with_capacity(16);
    s.push_str("hi ");
    s.push_str(name);
    s
}

pub fn fmt_i32(x: i32) -> String {
    x.to_string()
}

pub fn fmt_bool(b: bool) -> String {
    b.to_string()
}

pub fn clear_if_empty(s: &str, flag: bool) -> String {
    let mut out = s.to_owned();
    if flag {
        out.clear();
    }
    out
}
""",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "s4"\n    version: "0.1.0"\n}\n')
            atomic(pkg / "s4.blood", low["blood_code"].encode("utf-8"))

            for fn_name, p_tys, r_ty in (
                ("build_greeting", ["str"], "String"),
                ("fmt_i32", ["i32"], "String"),
                ("fmt_bool", ["bool"], "String"),
                ("clear_if_empty", ["str", "bool"], "String"),
            ):
                self.assertIn(fn_name, low["functions"], low["blocked"])
                inputs, _ = generate_inputs_with_meta(p_tys, {}, {}, 64, 42, -100, 100, constants=extract_ir_constants(ir))
                cases = record_rust_cases(rs, fn_name, p_tys, r_ty, inputs, image=DEFAULT_SANDBOX_IMAGE)
                ok, diag = _verify_blood_package(
                    pkg, low["functions"][fn_name]["symbol"],
                    low["functions"][fn_name]["params"], low["functions"][fn_name]["result"],
                    cases, image=DEFAULT_SANDBOX_IMAGE,
                )
                self.assertTrue(ok, f"{fn_name} failed: {diag}")

    def test_labeled_loop_break_and_unsupported_collections_blocked(self) -> None:
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "neg4.rs"
            rs.write_text(
                """
use std::collections::{BTreeMap, VecDeque};

pub fn labeled_exit(n: i32) -> i32 {
    let mut found = 0;
    let mut i = 0;
    'outer: loop {
        if i >= n { break; }
        let mut j = 0;
        loop {
            if j >= n { break; }
            if i == 1 && j == 2 {
                found = 12;
                break 'outer;
            }
            j += 1;
        }
        i += 1;
    }
    found
}

pub fn use_deque(x: i32) -> usize {
    let mut d = VecDeque::new();
    d.push_back(x);
    d.len()
}

pub fn use_btree(k: i32, v: i32) -> usize {
    let mut m = BTreeMap::new();
    m.insert(k, v);
    m.len()
}
""",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            blocked = {b["name"]: b["reason"] for b in low["blocked"]}
            for fn_name in ("labeled_exit", "use_deque", "use_btree"):
                self.assertNotIn(fn_name, low["functions"], f"{fn_name} must remain blocked")
                self.assertIn(fn_name, blocked)
            self.assertIn("labeled break", blocked["labeled_exit"])


if __name__ == "__main__":
    unittest.main()
