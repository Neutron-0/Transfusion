from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic, mkdir
from transfusion.crate_port import evaluate_cargo_root
from transfusion.port import (
    DEFAULT_SANDBOX_IMAGE,
    PortCase,
    _verify_blood_package,
    extract_ir_constants,
    generate_inputs_with_meta,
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
class Stage3TraitsAndPatternsTests(unittest.TestCase):
    def test_custom_default_and_hasher_trait_impls_verify_in_crate(self) -> None:
        with TemporaryDirectory() as tmp:
            crate_dir = Path(tmp) / "trait_hasher"
            mkdir(crate_dir / "src")
            (crate_dir / "Cargo.toml").write_text(
                '[package]\nname = "trait_hasher"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (crate_dir / "src" / "lib.rs").write_text(
                """
use std::hash::Hasher;

pub struct Acc(u64);

impl Default for Acc {
    fn default() -> Self {
        Acc(17)
    }
}

impl Acc {
    pub fn new() -> Self {
        Self::default()
    }
    pub fn from_seed(seed: u64) -> Self {
        Acc(seed)
    }
}

impl Hasher for Acc {
    fn finish(&self) -> u64 {
        self.0
    }
    fn write(&mut self, bytes: &[u8]) {
        let Acc(mut h) = *self;
        for b in bytes.iter() {
            h = h.wrapping_mul(31).wrapping_add(*b as u64);
        }
        *self = Acc(h);
    }
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root(
                "trait_hasher", crate_dir, image=DEFAULT_SANDBOX_IMAGE, use_cache=False,
            )
            by_name = {it["name"]: it for it in res["items"]}
            for m in ("Acc.default", "Acc.new", "Acc.from_seed", "Acc.finish", "Acc.write"):
                self.assertEqual(by_name[m]["status"], "verified", by_name.get(m))

    def test_byte_range_pat_match_guard_and_char_whitespace(self) -> None:
        with TemporaryDirectory() as tmp:
            rs = Path(tmp) / "s3.rs"
            rs.write_text(
                """
pub fn hex_nibble(b: u8) -> u8 {
    match b {
        b'0'..=b'9' => b - b'0',
        b'a'..=b'f' => b - b'a' + 10,
        b'A'..=b'F' => b - b'A' + 10,
        _ => 255,
    }
}

pub fn guard_classify(x: i32) -> i32 {
    match x {
        n if n < 0 => -1,
        n if n > 100 => 2,
        0 => 0,
        _ => 1,
    }
}

pub fn count_ws_chars(s: &str) -> usize {
    let mut n: usize = 0;
    for (_i, c) in s.chars().enumerate() {
        if c.is_whitespace() {
            n += usize::from(true);
        }
    }
    n
}

pub fn split_sum(xs: &[u8], mid: usize) -> usize {
    let m = mid.min(xs.len());
    let (a, b) = xs.split_at(m);
    a.len() + b.len() * 10
}
""",
                encoding="utf-8",
            )
            ir = extract_rust_ir(rs, image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            for fn_name in ("hex_nibble", "guard_classify", "count_ws_chars", "split_sum"):
                self.assertIn(fn_name, low["functions"], low["blocked"])
            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "s3"\n    version: "0.1.0"\n}\n')
            atomic(pkg / "s3.blood", low["blood_code"].encode("utf-8"))

            for fn_name, p_tys, r_ty in (
                ("hex_nibble", ["u8"], "u8"),
                ("guard_classify", ["i32"], "i32"),
                ("count_ws_chars", ["str"], "usize"),
            ):
                inputs, _ = generate_inputs_with_meta(p_tys, {}, {}, 64, 42, -120, 120, constants=extract_ir_constants(ir))
                if fn_name == "count_ws_chars":
                    # Include Rust's exact Unicode whitespace boundaries vs non-whitespace!
                    inputs.extend([
                        [" \t\n\x0b\x0c\r\u0085\u00a0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000"],
                        ["\u200b\u200c\u200d\ufeffa"],
                    ])
                cases = record_rust_cases(rs, fn_name, p_tys, r_ty, inputs, image=DEFAULT_SANDBOX_IMAGE)
                ok, diag = _verify_blood_package(
                    pkg, low["functions"][fn_name]["symbol"],
                    low["functions"][fn_name]["params"], low["functions"][fn_name]["result"],
                    cases, image=DEFAULT_SANDBOX_IMAGE,
                )
                self.assertTrue(ok, f"{fn_name} failed: {diag}")

            # Negative: mutating char::is_whitespace to drop U+00A0 (NBSP) must fail!
            bad_ws = low["blood_code"].replace("c == 160u32 || ", "")
            self.assertNotEqual(bad_ws, low["blood_code"])
            atomic(pkg / "s3.blood", bad_ws.encode("utf-8"))
            ws_cases = record_rust_cases(rs, "count_ws_chars", ["str"], "usize", [["\u00a0"]], image=DEFAULT_SANDBOX_IMAGE)
            ok_bad, _ = _verify_blood_package(
                pkg, low["functions"]["count_ws_chars"]["symbol"], ["str"], "u64", ws_cases,
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertFalse(ok_bad, "dropping U+00A0 from _char_is_whitespace must fail oracle")


if __name__ == "__main__":
    unittest.main()
