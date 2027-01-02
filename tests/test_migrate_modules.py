"""Unit and Docker integration tests for `transfusion.migrate_modules`."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.crate_port import PINNED_TOOLCHAIN
from transfusion.migrate_modules import (
    apply_replacements_to_copy,
    apply_span_replacements,
    extract_crate_spans,
    find_free_fn_span,
    find_matching_brace,
    find_self_contained_groups,
    plan_module_group_replacements,
    resolve_rs_file,
    split_free_fn_name,
    strip_test_mod_region,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE


def _has_sandbox() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, text=True, timeout=10,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _item(
    def_id: str,
    *,
    module_path: str = "",
    kind: str = "fn",
    file: str = "src/lib.rs",
    body_start: int = 10,
    body_end: int = 20,
    is_test: bool = False,
    callees: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "def_id": def_id,
        "def_path": f"demo::{module_path}::{def_id}" if module_path else f"demo::{def_id}",
        "crate": "demo",
        "module_path": module_path,
        "kind": kind,
        "file": file,
        "byte_start": max(0, body_start - 5),
        "byte_end": body_end,
        "body_byte_start": body_start if kind in ("fn", "method") else None,
        "body_byte_end": body_end if kind in ("fn", "method") else None,
        "is_test": is_test,
        "callees": callees or [],
    }


class SelfContainedGroupingTests(unittest.TestCase):
    def test_chain_and_disjoint_module_clusters(self) -> None:
        items = [
            _item("a1", module_path="alpha", callees=[{"def_id": "a2", "local": True}]),
            _item("a2", module_path="alpha", callees=[{"def_id": "a3", "local": True}]),
            _item("a3", module_path="alpha"),
            _item("b1", module_path="beta", callees=[{"def_id": "b2", "local": True}]),
            _item("b2", module_path="beta"),
        ]
        groups = find_self_contained_groups(items, {"a1", "a2", "a3", "b1", "b2"})
        self.assertEqual(groups, [["a1", "a2", "a3"], ["b1", "b2"]])

    def test_mutual_recursion_scc_all_or_nothing(self) -> None:
        items = [
            _item("even", module_path="math", callees=[{"def_id": "odd", "local": True}]),
            _item("odd", module_path="math", callees=[{"def_id": "even", "local": True}]),
        ]
        self.assertEqual(
            find_self_contained_groups(items, {"even", "odd"}),
            [["even", "odd"]],
        )
        # If one half of an SCC is unverified, the whole SCC is excluded.
        self.assertEqual(find_self_contained_groups(items, {"even"}), [])

    def test_blocked_dependency_excludes_caller_but_keeps_verified_leaf(self) -> None:
        items = [
            _item("top", callees=[{"def_id": "mid", "local": True}]),
            _item("mid", callees=[{"def_id": "leaf", "local": True}]),
            _item("leaf"),
        ]
        # mid is unverified -> top blocked, leaf still self-contained.
        self.assertEqual(
            find_self_contained_groups(items, {"top", "leaf"}),
            [["leaf"]],
        )

    def test_external_dependency_requires_bridge(self) -> None:
        items = [
            _item("uses_ext", callees=[{"def_id": "std:42", "local": False}]),
            _item("pure"),
        ]
        self.assertEqual(
            find_self_contained_groups(items, {"uses_ext", "pure"}),
            [["pure"]],
        )
        self.assertEqual(
            find_self_contained_groups(
                items,
                {"uses_ext", "pure"},
                bridged_external_def_ids={"std:42"},
            ),
            [["pure"], ["uses_ext"]],
        )

    def test_local_struct_callee_does_not_block_verified_fn(self) -> None:
        items = [
            _item("Point", kind="struct"),
            _item("make_point", callees=[{"def_id": "Point", "local": True}]),
        ]
        self.assertEqual(
            find_self_contained_groups(items, {"make_point"}),
            [["make_point"]],
        )

    def test_test_items_are_excluded(self) -> None:
        items = [
            _item("prod_fn"),
            _item("test_fn", is_test=True),
            _item("calls_test", callees=[{"def_id": "test_fn", "local": True}]),
        ]
        self.assertEqual(
            find_self_contained_groups(items, {"prod_fn", "test_fn", "calls_test"}),
            [["prod_fn"]],
        )


class SpanReplacementTests(unittest.TestCase):
    def test_plan_rejects_overlap_and_test_items(self) -> None:
        idx = {
            "a": _item("a", body_start=10, body_end=30),
            "b": _item("b", body_start=25, body_end=40),
            "t": _item("t", body_start=50, body_end=60, is_test=True),
        }
        with self.assertRaises(ValueError):
            plan_module_group_replacements([["a", "b"]], idx)
        with self.assertRaises(ValueError):
            plan_module_group_replacements([["t"]], idx)

    def test_utf8_multibyte_and_duplicate_names_and_fake_comments(self) -> None:
        src = (
            "// fake fn foo() { panic!(\"no\"); } 🚀 日本語 café\n"
            "pub mod m1 {\n"
            "    /// café résumé\n"
            "    pub fn foo(x: i64) -> i64 { x + 1 }\n"
            "}\n"
            "pub mod m2 {\n"
            '    pub const S: &str = "fn foo() { 999 } 🦀";\n'
            "    pub fn foo(x: i64) -> i64 { x + 2 }\n"
            "}\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    pub fn foo(x: i64) -> i64 { x + 100 }\n"
            "}\n"
        )
        raw = src.encode("utf-8")
        b1_s = raw.index(b"{ x + 1 }")
        b1_e = b1_s + len(b"{ x + 1 }")
        b2_s = raw.index(b"{ x + 2 }")
        b2_e = b2_s + len(b"{ x + 2 }")

        with TemporaryDirectory(prefix="tf-span-utf8-") as tmp:
            root = Path(tmp)
            fpath = root / "src" / "lib.rs"
            fpath.parent.mkdir(parents=True)
            fpath.write_bytes(raw)

            span_index = {
                "demo:1": _item("demo:1", module_path="m1", file="src/lib.rs", body_start=b1_s, body_end=b1_e),
                "demo:2": _item("demo:2", module_path="m2", file="src/lib.rs", body_start=b2_s, body_end=b2_e),
            }
            plans = plan_module_group_replacements(
                [["demo:1"], ["demo:2"]],
                span_index,
                call_bodies={
                    "demo:1": "{ unsafe { tf_m1_foo(x) } }",
                    "demo:2": "{ unsafe { tf_m2_foo(x) } }",
                },
                extern_decls={
                    "demo:1": "fn tf_m1_foo(x: i64) -> i64;",
                    "demo:2": "fn tf_m2_foo(x: i64) -> i64;",
                },
            )
            externs = apply_span_replacements(root, plans, edition="2024")
            self.assertEqual(len(externs), 2)
            out = fpath.read_text(encoding="utf-8")
            # Comments, string literals, and #[cfg(test)] untouched.
            self.assertIn('// fake fn foo() { panic!("no"); } 🚀 日本語 café', out)
            self.assertIn('pub const S: &str = "fn foo() { 999 } 🦀";', out)
            self.assertIn("pub fn foo(x: i64) -> i64 { x + 100 }", out)
            # Both duplicate-named production functions replaced accurately.
            self.assertIn("pub fn foo(x: i64) -> i64 { unsafe { tf_m1_foo(x) } }", out)
            self.assertIn("pub fn foo(x: i64) -> i64 { unsafe { tf_m2_foo(x) } }", out)
            self.assertIn('unsafe extern "C" {', out)

    def test_rejects_split_utf8_boundary_and_overlap(self) -> None:
        raw = "fn f() { let _ = \"🚀\"; }\n".encode("utf-8")
        emoji_pos = raw.index("🚀".encode("utf-8"))
        with TemporaryDirectory(prefix="tf-span-err-") as tmp:
            root = Path(tmp)
            fpath = root / "src" / "lib.rs"
            fpath.parent.mkdir(parents=True)
            fpath.write_bytes(raw)

            with self.assertRaises(ValueError):
                apply_span_replacements(root, [{
                    "def_id": "bad_utf8",
                    "file": "src/lib.rs",
                    "body_byte_start": emoji_pos + 1,
                    "body_byte_end": emoji_pos + 4,
                    "call_body": "{}",
                }])
            with self.assertRaises(ValueError):
                apply_span_replacements(root, [
                    {"def_id": "o1", "file": "src/lib.rs", "body_byte_start": 7, "body_byte_end": 15, "call_body": "{}"},
                    {"def_id": "o2", "file": "src/lib.rs", "body_byte_start": 12, "body_byte_end": 20, "call_body": "{}"},
                ])


class LegacyCompatTests(unittest.TestCase):
    def test_legacy_helpers(self) -> None:
        src = (
            "pub fn add(a: i64, b: i64) -> i64 { a + b }\n"
            "#[cfg(test)]\nmod tests {\n    fn add() {}\n}\n"
        )
        self.assertEqual(find_matching_brace("{ a { b } c }", 0), 12)
        self.assertEqual(len(strip_test_mod_region(src)), 1)
        sp = find_free_fn_span(src, "add")
        self.assertIsNotNone(sp)
        self.assertEqual(split_free_fn_name("a::b::c"), ("a/b", "c"))
        self.assertIsNone(split_free_fn_name("MyStruct.method"))

        with TemporaryDirectory(prefix="tf-legacy-") as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "lib.rs").write_text(src, encoding="utf-8")
            self.assertEqual(resolve_rs_file(root, "src/lib.rs", "add"), root / "src" / "lib.rs")
            decls = apply_replacements_to_copy(root, [{
                "file": "src/lib.rs",
                "name": "add",
                "short_name": "add",
                "call_body": "{ a + b }",
                "extern_decl": "fn tf_add(a: i64, b: i64) -> i64;",
            }], "2021")
            self.assertEqual(decls, ["fn tf_add(a: i64, b: i64) -> i64;"])


@unittest.skipUnless(_has_sandbox(), f"Docker image {DEFAULT_SANDBOX_IMAGE} not available")
class RustcSpansDockerIntegrationTests(unittest.TestCase):
    def test_extract_group_plan_replace_and_compile(self) -> None:
        with TemporaryDirectory(prefix="tf-spans-e2e-") as tmp:
            crate = Path(tmp) / "span_demo"
            (crate / "src").mkdir(parents=True)
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "span_demo"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (crate / "src" / "mod_a.rs").write_text(
                "// fake fn calc() { 0 } 🚀 café\n"
                "pub fn helper(x: i64) -> i64 {\n"
                "    x + 1\n"
                "}\n"
                "pub fn calc(x: i64) -> i64 {\n"
                "    helper(x) * 2\n"
                "}\n",
                encoding="utf-8",
            )
            (crate / "src" / "mod_b.rs").write_text(
                'pub const FAKE: &str = "fn helper(x: i64) -> i64 { 999 }";\n'
                "pub struct Acc { pub v: i64 }\n"
                "impl Acc {\n"
                "    pub fn bump(&self, d: i64) -> i64 {\n"
                "        self.v + d\n"
                "    }\n"
                "}\n"
                "pub fn helper(x: i64) -> i64 {\n"
                "    let a = Acc { v: x };\n"
                "    a.bump(10)\n"
                "}\n",
                encoding="utf-8",
            )
            (crate / "src" / "lib.rs").write_text(
                "pub mod mod_a;\n"
                "pub mod mod_b;\n"
                "#[cfg(test)]\n"
                "mod tests {\n"
                "    #[test]\n"
                "    fn smoke() {\n"
                "        assert_eq!(crate::mod_a::calc(3), 8);\n"
                "        assert_eq!(crate::mod_b::helper(5), 15);\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )

            items = extract_crate_spans(crate, image=DEFAULT_SANDBOX_IMAGE)
            by_path = {it["def_path"]: it for it in items}

            self.assertIn("span_demo::mod_a::helper", by_path)
            self.assertIn("span_demo::mod_a::calc", by_path)
            self.assertIn("span_demo::mod_b::helper", by_path)
            self.assertIn("span_demo::mod_b::Acc", by_path)
            self.assertIn("span_demo::mod_b::Acc::bump", by_path)

            helper_a = by_path["span_demo::mod_a::helper"]
            calc_a = by_path["span_demo::mod_a::calc"]
            helper_b = by_path["span_demo::mod_b::helper"]
            bump_b = by_path["span_demo::mod_b::Acc::bump"]

            # Exact body byte spans start with '{' and end with '}'.
            for it in (helper_a, calc_a, helper_b, bump_b):
                raw = (crate / it["file"]).read_bytes()
                body = raw[it["body_byte_start"]:it["body_byte_end"]]
                self.assertTrue(body.startswith(b"{"), f"{it['def_path']}: {body!r}")
                self.assertTrue(body.endswith(b"}"), f"{it['def_path']}: {body!r}")

            # Verify exact DefId callee edges.
            calc_callees = {c["def_id"] for c in calc_a["callees"]}
            self.assertIn(helper_a["def_id"], calc_callees)
            helper_b_callees = {c["def_id"] for c in helper_b["callees"]}
            self.assertIn(bump_b["def_id"], helper_b_callees)

            # Group self-contained clusters and apply exact byte-span replacement.
            verified = {helper_a["def_id"], calc_a["def_id"], helper_b["def_id"], bump_b["def_id"]}
            groups = find_self_contained_groups(items, verified)
            self.assertEqual(len(groups), 2)

            span_index = {it["def_id"]: it for it in items}
            plans = plan_module_group_replacements(
                groups,
                span_index,
                call_bodies={
                    helper_a["def_id"]: "{ x + 1 }",
                    calc_a["def_id"]: "{ helper(x) * 2 }",
                    helper_b["def_id"]: "{ let a = Acc { v: x }; a.bump(10) }",
                    bump_b["def_id"]: "{ self.v + d }",
                },
            )
            apply_span_replacements(crate, plans, edition="2021")

            # Patched crate must still type-check cleanly in offline Docker.
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                    "-v", f"{crate.resolve()}:/crate",
                    "-w", "/crate",
                    DEFAULT_SANDBOX_IMAGE, "sh", "-c",
                    "CARGO_TARGET_DIR=/tmp/check_target cargo check --offline --lib",
                ],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
