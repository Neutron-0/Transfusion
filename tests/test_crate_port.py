"""Tests for whole-Cargo-crate analysis, cross-module imports, and oracle verification."""
from __future__ import annotations

from pathlib import Path
import subprocess
from unittest.mock import patch
import unittest

from tempfile import TemporaryDirectory
from transfusion.core import atomic, mkdir
from transfusion.crate_port import (
    _crate_rust_literal,
    _find_public_tuple_ctors,
    _is_vendor_cache_complete,
    _vendor_cache_key,
    default_eval_cache_dir,
    default_vendor_cache_dir,
    eval_cache_key,
    evaluate_cargo_root,
    group_blocked_errors,
    vendor_cargo_deps,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE, PortCase, _verify_blood_package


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


class MultiFileCrateTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_multifile_crate_with_cross_module_imports_verifies_and_rejects_wrong(self):
        with TemporaryDirectory(prefix="tf-multicrate-") as tmp:
            root = Path(tmp) / "mini_crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "mini_crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "types.rs").write_text(
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub struct Pair { pub a: i32, pub b: i32 }\n\n"
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub enum Op { Add, Sub }\n",
                encoding="utf-8",
            )
            (root / "src" / "math.rs").write_text(
                "use crate::types::{Op, Pair};\n\n"
                "pub fn helper(x: i32) -> i32 {\n"
                "    x * 2\n"
                "}\n\n"
                "pub fn eval_pair(p: Pair, op: Op) -> i32 {\n"
                "    match op {\n"
                "        Op::Add => helper(p.a) + p.b,\n"
                "        Op::Sub => p.a - p.b,\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                "pub mod math;\npub mod types;\n",
                encoding="utf-8",
            )

            res = evaluate_cargo_root("mini_crate", root)
            self.assertEqual(res["total"], 2, res)
            self.assertEqual(res["verified"], 2, res)
            verified_names = {it["name"] for it in res["items"] if it["status"] == "verified"}
            self.assertEqual(verified_names, {"math::helper", "math::eval_pair"})

            # Deliberately wrong Blood implementation must be rejected against recorded oracle cases.
            wrong_pkg = Path(tmp) / "wrong_pkg"
            mkdir(wrong_pkg)
            atomic(wrong_pkg / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
            atomic(
                wrong_pkg / "port.blood",
                b"pub fn port_math__helper(x: i32) -> i32 {\n    x * 3i32\n}\n",
            )
            ok, diag = _verify_blood_package(
                wrong_pkg,
                "port_math__helper",
                ["i32"],
                "i32",
                [PortCase(args=[5], expected=10)],
            )
            self.assertFalse(ok)
            self.assertTrue(diag)

    def test_group_blocked_errors_separates_project_loading_and_unsupported(self):
        items = [
            {"crate": "c1", "file": "a.rs", "name": "f1", "status": "blocked", "category": "project_loading", "reason": "missing lib"},
            {"crate": "c1", "file": "a.rs", "name": "f2", "status": "blocked", "category": "project_loading", "reason": "missing lib"},
            {"crate": "c2", "file": "b.rs", "name": "g1", "status": "blocked", "category": "unsupported_feature", "reason": "generic function"},
            {"crate": "c2", "file": "b.rs", "name": "g2", "status": "verified", "cases_passed": 4},
            {"crate": "c2", "file": "b.rs", "name": "g3", "status": "tested, limited", "cases_passed": 10},
        ]
        grouped = group_blocked_errors(items)
        self.assertEqual(len(grouped["project_loading"]), 1)
        self.assertEqual(grouped["project_loading"][0]["count"], 2)
        self.assertEqual(len(grouped["unsupported_feature"]), 1)
        self.assertEqual(grouped["unsupported_feature"][0]["count"], 1)

    def test_lost_function_check_detects_dropouts_ignoring_case_labels(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "crate_coverage", Path(__file__).resolve().parents[1] / "scripts" / "crate_coverage.py",
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        prev = [
            "c::m::a (4 cases)",
            "c::m::b (16 cases)",
        ]
        curr_ok = [
            "c::m::a (4 cases, exhaustive)",
            "c::m::b (64 cases, sampled)",
            "c::m::c (2 cases, exhaustive)",
        ]
        self.assertEqual(mod.find_lost_functions(prev, curr_ok), [])
        curr_lost = ["c::m::a (4 cases, exhaustive)"]
        self.assertEqual(mod.find_lost_functions(prev, curr_lost), ["c::m::b"])

    def test_private_tuple_struct_uses_public_passthrough_ctor(self):
        ir_structs = {
            "Tag": {
                "name": "Tag",
                "path": "Tag",
                "public": True,
                "is_tuple": True,
                "fields": [{"name": "f0", "ty": "[u8; 2]", "public": False}],
            }
        }
        ir_methods = [
            {
                "type": "Tag",
                "name": "from_bytes",
                "public": True,
                "params": [{"name": "bytes", "ty": "[u8; 2]"}],
                "result": "Tag",
                "body": {
                    "kind": "call",
                    "callee": {"kind": "ctor", "path": "Tag"},
                    "args": [{"kind": "local", "name": "bytes"}],
                },
            }
        ]
        ctors = _find_public_tuple_ctors(ir_structs, ir_methods)
        self.assertEqual(ctors, {"Tag": "from_bytes"})
        lit = _crate_rust_literal(
            {"__struct__": "Tag", "fields": {"f0": ([1, 2], "[u8; 2]")}},
            "Tag",
            "my_crate",
            ir_structs,
            {},
            ctors,
        )
        self.assertEqual(lit, "my_crate::Tag::from_bytes([1_u8, 2_u8])")

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_private_tuple_struct_verifies_in_crate_oracle(self):
        with TemporaryDirectory(prefix="tf-priv-tup-") as tmp:
            root = Path(tmp) / "priv_tup_crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "priv_tup_crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\n"
                "pub struct Tag([u8; 4]);\n"
                "impl Tag {\n"
                "    pub const fn from_bytes(bytes: [u8; 4]) -> Self {\n"
                "        Self(bytes)\n"
                "    }\n"
                "    pub fn as_bytes(&self) -> [u8; 4] {\n"
                "        self.0\n"
                "    }\n"
                "    pub fn first_byte(&self) -> u8 {\n"
                "        self.0[0]\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("priv_tup_crate", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["Tag.first_byte"]["status"], "verified", by_name.get("Tag.first_byte"))
            self.assertEqual(by_name["Tag.as_bytes"]["status"], "verified", by_name.get("Tag.as_bytes"))
            self.assertEqual(by_name["Tag.from_bytes"]["status"], "verified", by_name.get("Tag.from_bytes"))

    def test_broken_vendor_cache_triggers_rebuild(self):
        with TemporaryDirectory(prefix="tf-broken-cache-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "mini"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text("pub fn f() -> i32 { 1 }\n", encoding="utf-8")

            cache_dir = Path(tmp) / "cache"
            key_dir = cache_dir / _vendor_cache_key(root)
            fake_dep = key_dir / "vendor" / "ahash"
            mkdir(fake_dep)
            (fake_dep / ".cargo-checksum.json").write_text("{}", encoding="utf-8")
            cfg_file = key_dir / "vendor_config.toml"
            cfg_file.write_text('[source.crates-io]\nreplace-with = "vendored-sources"\n', encoding="utf-8")

            self.assertFalse(_is_vendor_cache_complete(key_dir / "vendor", cfg_file))
            self.assertNotIn("temp", str(default_vendor_cache_dir()).lower())

            def fake_run(cmd, **kwargs):
                rebuilt_dep = key_dir / "vendor" / "ahash"
                rebuilt_dep.mkdir(parents=True, exist_ok=True)
                (rebuilt_dep / "Cargo.toml").write_text('[package]\nname = "ahash"\n', encoding="utf-8")
                return subprocess.CompletedProcess(
                    cmd, 0,
                    stdout='[source.crates-io]\nreplace-with = "vendored-sources"\n',
                    stderr="",
                )

            with patch("transfusion.crate_port.subprocess.run", side_effect=fake_run) as mock_run:
                ok, out = vendor_cargo_deps(root, Path(tmp) / "unused_vendor", vendor_cache_dir=cache_dir)

            self.assertTrue(ok, out)
            self.assertEqual(mock_run.call_count, 1)
            self.assertTrue(_is_vendor_cache_complete(key_dir / "vendor", cfg_file))
            self.assertFalse((fake_dep / ".cargo-checksum.json").exists())
            self.assertTrue((fake_dep / "Cargo.toml").is_file())

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_eval_cache_hits_and_invalidates_on_source_change(self):
        with TemporaryDirectory(prefix="tf-eval-cache-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "cache_test"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text("pub fn clamp_pos(x: i32) -> i32 { if x > 0 { x } else { 0 } }\n", encoding="utf-8")
            eval_cache = Path(tmp) / "eval-cache"
            self.assertNotIn("temp", str(default_eval_cache_dir()).lower())

            k1 = eval_cache_key("cache_test", root, DEFAULT_SANDBOX_IMAGE)
            uncached = evaluate_cargo_root("cache_test", root, eval_cache_dir=eval_cache, use_cache=False)
            self.assertEqual(uncached["verified"], 1)
            self.assertFalse((eval_cache / "eval" / f"{k1}.json").exists())

            first_cached = evaluate_cargo_root("cache_test", root, eval_cache_dir=eval_cache, use_cache=True)
            self.assertEqual(first_cached, uncached)
            self.assertTrue((eval_cache / "eval" / f"{k1}.json").is_file())

            with patch("transfusion.crate_port.count_crate_functions", side_effect=AssertionError("should hit cache")):
                second_cached = evaluate_cargo_root("cache_test", root, eval_cache_dir=eval_cache, use_cache=True)
            self.assertEqual(second_cached, uncached)

            (root / "src" / "lib.rs").write_text("pub fn clamp_pos(x: i32) -> i32 { if x > 1 { x } else { 1 } }\n", encoding="utf-8")
            k2 = eval_cache_key("cache_test", root, DEFAULT_SANDBOX_IMAGE)
            self.assertNotEqual(k1, k2)
            recomputed = evaluate_cargo_root("cache_test", root, eval_cache_dir=eval_cache, use_cache=True)
            self.assertEqual(recomputed["verified"], 1)

    def test_eval_cache_rejects_corrupt_or_mismatched_key_and_no_cache_bypasses(self):
        with TemporaryDirectory(prefix="tf-eval-cache-neg-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "neg_cache"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text("pub fn f() -> i32 { 1 }\n", encoding="utf-8")
            eval_cache = Path(tmp) / "eval-cache"
            k = eval_cache_key("neg_cache", root, DEFAULT_SANDBOX_IMAGE)
            cache_file = eval_cache / "eval" / f"{k}.json"
            mkdir(cache_file.parent)
            # Corrupt JSON or wrong cache_key must not be trusted
            cache_file.write_text('{"cache_key": "wrong_key", "value": {"verified": 999}}', encoding="utf-8")
            with patch("transfusion.crate_port.count_crate_functions", side_effect=RuntimeError("recomputed")) as m:
                with self.assertRaises(RuntimeError):
                    evaluate_cargo_root("neg_cache", root, eval_cache_dir=eval_cache, use_cache=True)
            self.assertEqual(m.call_count, 1)

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_nested_struct_with_addr_of_getter_and_usize_field_verifies(self):
        with TemporaryDirectory(prefix="tf-nested-struct-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "nested_test"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub struct Id([u8; 4]);
impl Id {
    pub const fn from_bytes(b: [u8; 4]) -> Self { Self(b) }
    pub fn as_bytes(&self) -> &[u8; 4] { &self.0 }
}
pub struct Record {
    pub count: usize,
    pub parents: Vec<Id>,
}
impl Record {
    pub fn primary_parent(&self) -> Option<&Id> {
        self.parents.first()
    }
    pub fn has_parents(&self) -> bool {
        self.count > 0 && !self.parents.is_empty()
    }
}
pub fn pair_check(t: (i32, bool)) -> (bool, i32) {
    (t.1, t.0)
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("nested_test", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["Id.from_bytes"]["status"], "verified", by_name.get("Id.from_bytes"))
            self.assertEqual(by_name["Id.as_bytes"]["status"], "verified", by_name.get("Id.as_bytes"))
            self.assertEqual(by_name["Record.primary_parent"]["status"], "verified", by_name.get("Record.primary_parent"))
            self.assertEqual(by_name["Record.has_parents"]["status"], "verified", by_name.get("Record.has_parents"))
            self.assertEqual(by_name["pair_check"]["status"], "verified", by_name.get("pair_check"))

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_tuple_harness_generates_and_verifies_blood_package(self):
        from transfusion.port import generate_inputs_with_meta
        inputs, meta = generate_inputs_with_meta(["(i32, bool)"], {}, {}, 64, 42, -100, 100)
        self.assertGreaterEqual(len(inputs), 64)
        self.assertFalse(meta["exhaustive"])
        cases = [
            PortCase(args=row, expected={"__tuple__": [(row[0]["__tuple__"][1][0], "bool"), (row[0]["__tuple__"][0][0], "i32")]})
            for row in inputs
        ]
        with TemporaryDirectory(prefix="tf-tup-harness-") as tmp:
            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            (pkg / "package.blood").write_text('Package {\n    name: "tup"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (pkg / "tup.blood").write_text(
                "fn swap_pair(t: (i32, bool)) -> (bool, i32) {\n    let (a, b) = t\n    (b, a)\n}\n",
                encoding="utf-8",
            )
            ok, diag = _verify_blood_package(pkg, "swap_pair", ["(i32, bool)"], "(bool, i32)", cases, image=DEFAULT_SANDBOX_IMAGE)
            self.assertTrue(ok, diag)

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_private_helpers_constants_and_must_use_verify(self):
        with TemporaryDirectory(prefix="tf-const-priv-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "const_priv"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
const BASE_OFFSET: u32 = 10;
fn priv_scale(x: u32) -> u32 { x + BASE_OFFSET }
pub struct BoxedVal { pub v: u32 }
impl BoxedVal {
    pub const EMPTY: Self = Self { v: 0 };
    fn priv_bump(x: u32) -> u32 { x + 1 }
    pub fn empty() -> Self { Self::EMPTY }
    pub fn compute(x: u32) -> u32 {
        Self::priv_bump(priv_scale(x))
    }
}
pub fn bad_const_call() -> &'static str {
    std::env!("CARGO_PKG_NAME")
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("const_priv", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["BoxedVal.empty"]["status"], "verified", by_name.get("BoxedVal.empty"))
            self.assertEqual(by_name["BoxedVal.compute"]["status"], "verified", by_name.get("BoxedVal.compute"))
            self.assertEqual(by_name["priv_scale"]["status"], "blocked")
            self.assertEqual(by_name["priv_scale"]["reason"], "private function (not pub)")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_for_while_if_let_let_else_and_ranges_verify(self):
        with TemporaryDirectory(prefix="tf-loops-3b-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "loops_3b"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub fn sum_range(n: u8) -> u32 {
    let mut acc: u32 = 0;
    for i in 0..n {
        acc += i as u32;
    }
    acc
}
pub fn sum_inclusive(n: u8) -> u32 {
    let mut acc: u32 = 0;
    for i in 0..=n {
        if i == 2 { continue; }
        acc += i as u32;
    }
    acc
}
pub fn sum_slice_while(xs: &[u8]) -> u32 {
    let mut acc: u32 = 0;
    let mut i: usize = 0;
    while i < xs.len() {
        acc += xs[i] as u32;
        i += 1;
    }
    acc
}
pub fn if_let_and_let_else(a: Option<i32>, b: Option<i32>) -> i32 {
    let v = if let Some(x) = a { x } else { 0 };
    let Some(y) = b else { return v; };
    v + y
}
pub fn bad_for_step(n: u32) -> u32 {
    let mut s = 0;
    for i in (0..n).step_by(2) {
        s += i;
    }
    s
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("loops_3b", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["sum_range"]["status"], "verified", by_name.get("sum_range"))
            self.assertEqual(by_name["sum_inclusive"]["status"], "verified", by_name.get("sum_inclusive"))
            self.assertEqual(by_name["sum_slice_while"]["status"], "verified", by_name.get("sum_slice_while"))
            self.assertEqual(by_name["if_let_and_let_else"]["status"], "verified", by_name.get("if_let_and_let_else"))
            self.assertEqual(by_name["bad_for_step"]["status"], "blocked")
            self.assertEqual(by_name["bad_for_step"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_closures_and_iterators_verify(self):
        with TemporaryDirectory(prefix="tf-iter-3c-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "iter_3c"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub fn iter_any_all(xs: &[i32], thresh: i32) -> bool {
    let has_big = xs.iter().any(|&x| x > thresh);
    let all_pos = xs.iter().all(|&x| x >= 0);
    has_big && all_pos
}
pub fn iter_map_filter_sum(xs: &[i32]) -> i32 {
    xs.iter().copied().filter(|&x| x > 0).map(|x| x * 2).sum()
}
pub fn iter_fold_count_find(xs: &[i32], target: i32) -> Option<i32> {
    let cnt = xs.iter().filter(|&&x| x > 0).count();
    let acc = xs.iter().fold(0i32, |a, &b| a + b);
    if cnt == 0 {
        return None;
    }
    match xs.iter().copied().find(|&x| x == target) {
        Some(v) => Some(v),
        None => Some(acc),
    }
}
pub fn bad_iter_zip(xs: &[i32], ys: &[i32]) -> usize {
    xs.iter().zip(ys.iter()).count()
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("iter_3c", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["iter_any_all"]["status"], "verified", by_name.get("iter_any_all"))
            self.assertEqual(by_name["iter_map_filter_sum"]["status"], "verified", by_name.get("iter_map_filter_sum"))
            self.assertEqual(by_name["iter_fold_count_find"]["status"], "verified", by_name.get("iter_fold_count_find"))
            self.assertEqual(by_name["bad_iter_zip"]["status"], "blocked")
            self.assertEqual(by_name["bad_iter_zip"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_option_result_combinators_and_try_verify(self):
        with TemporaryDirectory(prefix="tf-optres-3d-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "optres_3d"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub fn opt_combinators(a: Option<i32>, b: Option<i32>) -> i32 {
    let x = a.map(|v| v + 1).filter(|v| *v > 0).unwrap_or(10);
    let y = b.and_then(|v| if v > 0 { Some(v * 2) } else { None }).or(Some(5)).unwrap_or(0);
    x + y
}
pub fn opt_try(a: Option<i32>, b: Option<i32>) -> Option<i32> {
    let x = a?;
    let y = b?;
    Some(x + y)
}
pub fn res_combinators_and_try(a: Result<i32, i32>, b: Result<i32, i32>) -> Result<i32, i32> {
    let x = a.map(|v| v + 1)?;
    let y = b.map_err(|e| e - 1)?;
    Ok(x + y)
}
pub fn res_ok_err(a: Result<i32, i32>) -> i32 {
    a.ok().unwrap_or(0) + a.err().unwrap_or(0)
}
pub fn bad_opt_unwrap(a: Option<i32>) -> i32 {
    a.unwrap_or_default()
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("optres_3d", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["opt_combinators"]["status"], "verified", by_name.get("opt_combinators"))
            self.assertEqual(by_name["opt_try"]["status"], "verified", by_name.get("opt_try"))
            self.assertEqual(by_name["res_combinators_and_try"]["status"], "verified", by_name.get("res_combinators_and_try"))
            self.assertEqual(by_name["res_ok_err"]["status"], "verified", by_name.get("res_ok_err"))
            self.assertEqual(by_name["bad_opt_unwrap"]["status"], "blocked")
            self.assertEqual(by_name["bad_opt_unwrap"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_unicode_string_ops_and_trim_block_verify(self):
        with TemporaryDirectory(prefix="tf-str-3e-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "str_3e"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub fn check_prefix_suffix(s: &str, pre: &str, suf: &str) -> bool {
    s.starts_with(pre) && s.ends_with(suf) && s.contains(pre)
}
pub fn strip_both(s: &str) -> Option<String> {
    let a = s.strip_prefix("ref:")?;
    let b = a.strip_suffix(".git")?;
    Some(b.to_string())
}
pub fn ascii_trim_and_bytes(s: &str) -> usize {
    s.trim_ascii().as_bytes().len()
}
pub fn unicode_trim_len(s: &str) -> usize {
    s.trim().len()
}
pub fn bad_to_lowercase(s: &str) -> usize {
    s.to_lowercase().len()
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("str_3e", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["check_prefix_suffix"]["status"], "verified", by_name.get("check_prefix_suffix"))
            self.assertEqual(by_name["strip_both"]["status"], "verified", by_name.get("strip_both"))
            self.assertEqual(by_name["ascii_trim_and_bytes"]["status"], "verified", by_name.get("ascii_trim_and_bytes"))
            self.assertEqual(by_name["unicode_trim_len"]["status"], "verified", by_name.get("unicode_trim_len"))
            self.assertEqual(by_name["bad_to_lowercase"]["status"], "blocked")
            self.assertEqual(by_name["bad_to_lowercase"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_vec_slice_ops_and_ordered_map_block_verify(self):
        with TemporaryDirectory(prefix="tf-vec-3f-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "vec_3f"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
use std::collections::BTreeMap;
pub fn vec_build_pop_last(xs: &[i32]) -> Option<i32> {
    let mut v = Vec::with_capacity(xs.len());
    v.extend_from_slice(xs);
    let _p = v.pop();
    v.last().copied()
}
pub fn slice_prefix_suffix(xs: &[u8], pre: &[u8], suf: &[u8]) -> bool {
    xs.starts_with(pre) && xs.ends_with(suf)
}
pub fn bad_btree(k: i32, v: i32) -> BTreeMap<i32, i32> {
    let mut m = BTreeMap::new();
    m.insert(k, v);
    m
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("vec_3f", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["vec_build_pop_last"]["status"], "verified", by_name.get("vec_build_pop_last"))
            self.assertEqual(by_name["slice_prefix_suffix"]["status"], "verified", by_name.get("slice_prefix_suffix"))
            self.assertEqual(by_name["bad_btree"]["status"], "blocked")
            self.assertEqual(by_name["bad_btree"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_into_string_from_and_trait_bounds_verify(self):
        with TemporaryDirectory(prefix="tf-into-3g-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "into_3g"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub struct Msg {
    pub text: String,
}
impl Msg {
    pub fn allow(reason: impl Into<String>) -> Self {
        Self { text: reason.into() }
    }
}
pub fn widen_from(x: u8, y: i16) -> i64 {
    let a = u32::from(x) as i64;
    let b: i64 = y.into();
    a + b
}
pub fn bad_trait_display<T: std::fmt::Display>(x: T) -> usize {
    let _ = x;
    1
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("into_3g", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["Msg.allow"]["status"], "verified", by_name.get("Msg.allow"))
            self.assertEqual(by_name["widen_from"]["status"], "verified", by_name.get("widen_from"))
            self.assertEqual(by_name["bad_trait_display"]["status"], "blocked")
            self.assertEqual(by_name["bad_trait_display"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_cli_analyze_and_port_crate_with_resume_and_untouched_source(self):
        from transfusion.cli import main as cli_main
        with TemporaryDirectory(prefix="tf-cli-crate-") as tmp:
            crate = Path(tmp) / "sample_crate"
            mkdir(crate / "src")
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "sample_crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            lib_rs = crate / "src" / "lib.rs"
            orig_bytes = (
                b"pub fn add_pos(x: i32) -> i32 { if x > 0 { x + 1 } else { 0 } }\n"
                b"pub fn blocked_fn(p: &std::path::Path) -> usize { let _ = p; 1 }\n"
            )
            lib_rs.write_bytes(orig_bytes)

            # Positive: analyze
            rc_an = cli_main(["analyze", str(crate), "--json"])
            self.assertEqual(rc_an, 0)

            # Positive: port --out DIR
            out_dir = Path(tmp) / "ported_out"
            rc_port = cli_main(["port", str(crate), "--out", str(out_dir)])
            self.assertEqual(rc_port, 0)
            self.assertTrue((out_dir / "package.blood").is_file())
            self.assertTrue((out_dir / "sample_crate.blood").is_file())
            self.assertTrue((out_dir / "report.json").is_file())
            import json as _json
            rep = _json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
            self.assertTrue(rep["blood_check_ok"], rep.get("blood_check_diag"))
            self.assertEqual(rep["verified"], 1)
            self.assertEqual(rep["blocked"], 1)
            # Source untouched
            self.assertEqual(lib_rs.read_bytes(), orig_bytes)
            self.assertFalse((crate / "target").exists())

            # Positive: resume reuses partial
            rc_res = cli_main(["port", str(crate), "--out", str(out_dir), "--resume"])
            self.assertEqual(rc_res, 0)

            # Negative: missing crate path & non-Cargo dir return exit code 2
            rc_missing = cli_main(["analyze", str(Path(tmp) / "does_not_exist")])
            self.assertEqual(rc_missing, 2)
            empty_dir = Path(tmp) / "empty"
            mkdir(empty_dir)
            rc_empty = cli_main(["port", str(empty_dir), "--out", str(Path(tmp) / "o2")])
            self.assertEqual(rc_empty, 2)

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_mut_refs_default_and_arrays_verify(self):
        with TemporaryDirectory(prefix="tf-mut-def-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "mut_def"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
#[derive(Default)]
pub struct Acc {
    pub total: i32,
}
impl Acc {
    pub fn new() -> Self {
        Self::default()
    }
    pub fn add(&mut self, delta: i32) {
        self.total += delta;
    }
}
pub fn push_twice(v: &mut Vec<i32>, x: i32) -> usize {
    v.push(x);
    v.push(x);
    v.len()
}
pub fn zero_arr() -> [u8; 4] {
    [0u8; 4]
}
pub fn bad_mut_ret(a: &mut Acc) -> &mut i32 {
    &mut a.total
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("mut_def", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["Acc.new"]["status"], "verified", by_name.get("Acc.new"))
            self.assertEqual(by_name["Acc.add"]["status"], "verified", by_name.get("Acc.add"))
            self.assertEqual(by_name["push_twice"]["status"], "verified", by_name.get("push_twice"))
            self.assertEqual(by_name["zero_arr"]["status"], "verified", by_name.get("zero_arr"))
            self.assertEqual(by_name["bad_mut_ret"]["status"], "blocked")
            self.assertEqual(by_name["bad_mut_ret"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_byte_char_literals_chars_and_ascii_ops_verify(self):
        with TemporaryDirectory(prefix="tf-chars-p2-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "chars_p2"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub fn byte_and_char_lits(b: u8, s: &str) -> bool {
    let tag = b"OK";
    (b == b'A' || b == tag[0]) && s.is_ascii()
}
pub fn count_ascii_digits(s: &str) -> usize {
    s.chars().filter(|c| c.is_ascii_digit() || *c == 'é').count()
}
pub fn eq_ci(a: &str, b: &str) -> bool {
    a.eq_ignore_ascii_case(b)
}
pub fn bad_float_lit() -> f32 {
    1.5f32
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("chars_p2", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["byte_and_char_lits"]["status"], "verified", by_name.get("byte_and_char_lits"))
            self.assertEqual(by_name["count_ascii_digits"]["status"], "verified", by_name.get("count_ascii_digits"))
            self.assertEqual(by_name["eq_ci"]["status"], "verified", by_name.get("eq_ci"))
            self.assertEqual(by_name["bad_float_lit"]["status"], "blocked")
            self.assertEqual(by_name["bad_float_lit"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_asref_bytes_endian_bytes_and_vec_turbofish_verify(self):
        with TemporaryDirectory(prefix="tf-p3-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "p3_test"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub fn checksum_bytes<T: AsRef<[u8]>>(data: T) -> u32 {
    let b = data.as_ref();
    let mut acc: u32 = 0;
    for &x in b {
        acc = acc.wrapping_add(x as u32);
    }
    acc
}
pub fn le_and_be(x: u32) -> [u8; 4] {
    let le = x.to_le_bytes();
    let be = x.to_be_bytes();
    [le[0] ^ be[0], le[1] ^ be[1], le[2] ^ be[2], le[3] ^ be[3]]
}
pub fn mk_vec(n: u8) -> Vec<u8> {
    let mut v = Vec::<u8>::new();
    v.push(n);
    v
}
pub fn bad_asref_path<P: AsRef<std::path::Path>>(p: P) -> usize {
    let _ = p;
    1
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("p3_test", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["checksum_bytes"]["status"], "verified", by_name.get("checksum_bytes"))
            self.assertEqual(by_name["le_and_be"]["status"], "verified", by_name.get("le_and_be"))
            self.assertEqual(by_name["mk_vec"]["status"], "verified", by_name.get("mk_vec"))
            self.assertEqual(by_name["bad_asref_path"]["status"], "blocked")
            self.assertEqual(by_name["bad_asref_path"]["category"], "unsupported_feature")

    @unittest.skipUnless(READY, "Docker sandbox image unavailable")
    def test_private_field_struct_without_public_ctor_is_harness_blocker(self):
        with TemporaryDirectory(prefix="tf-priv-struct-") as tmp:
            root = Path(tmp) / "crate"
            mkdir(root / "src")
            (root / "Cargo.toml").write_text(
                '[package]\nname = "priv_struct"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (root / "src" / "lib.rs").write_text(
                """
pub struct Secret {
    hidden: i32,
}
impl Secret {
    pub fn get(&self) -> i32 { self.hidden }
}
""",
                encoding="utf-8",
            )
            res = evaluate_cargo_root("priv_struct", root)
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["Secret.get"]["status"], "blocked")
            self.assertEqual(by_name["Secret.get"]["category"], "harness_blocker")
            grouped = group_blocked_errors(res["items"])
            self.assertTrue(grouped["harness_blocker"])
            self.assertEqual(grouped["unsupported_feature"], [])
