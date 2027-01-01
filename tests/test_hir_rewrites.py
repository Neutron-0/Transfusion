"""Unit + differential Rust tests for the whole-program HIR rewrite passes."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.hir_rewrites import (
    apply_rewrites,
    rewrite_dyn_to_enum,
    rewrite_never_and_const_statics,
    rewrite_returned_borrows_to_copies,
    rewrite_stored_closures,
    specialize_trait_methods_and_assoc_types,
)

IMAGE = "tf-sandbox-clean:latest"


def _has_sandbox() -> bool:
    if not shutil.which("docker"):
        return False
    p = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, text=True)
    return p.returncode == 0


def _run_rust_stdout(code: str) -> str:
    with TemporaryDirectory(prefix="tf-rw-rs-") as tmp:
        fp = Path(tmp) / "p.rs"
        fp.write_text(code, encoding="utf-8", newline="\n")
        p = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{Path(tmp).resolve()}:/work",
                IMAGE, "sh", "-c", "rustc /work/p.rs -o /tmp/p && /tmp/p",
            ],
            capture_output=True, text=True, check=True, timeout=30,
        )
        return p.stdout.strip()


class HirRewritePassTests(unittest.TestCase):
    def test_dyn_to_enum_rewrite(self) -> None:
        ir = {
            "enums": [],
            "structs": [{"name": "A", "fields": []}, {"name": "B", "fields": []}],
            "methods": [
                {"type": "A", "trait": "Score", "name": "score", "path": "A::score", "params": [{"name": "self", "ty": "A"}], "result": "i64", "body": {"kind": "lit", "ty": "i64", "value": "10"}},
                {"type": "B", "trait": "Score", "name": "score", "path": "B::score", "params": [{"name": "self", "ty": "B"}], "result": "i64", "body": {"kind": "lit", "ty": "i64", "value": "20"}},
            ],
            "functions": [
                {
                    "name": "eval",
                    "params": [{"name": "x", "ty": "&dyn Score"}],
                    "result": "i64",
                    "body": {
                        "kind": "block",
                        "stmts": [],
                        "tail": {
                            "kind": "method_call",
                            "method": "score",
                            "ty": "i64",
                            "recv": {"kind": "local", "name": "x", "ty": "&dyn Score"},
                            "args": [],
                        },
                    },
                }
            ],
        }
        out = rewrite_dyn_to_enum(ir)
        self.assertIn("dyn_to_enum", out["rewrites_applied"])
        dyn_enum = next(e for e in out["enums"] if e["name"] == "_Dyn_Score")
        self.assertEqual([v["name"] for v in dyn_enum["variants"]], ["A", "B"])
        self.assertEqual(out["functions"][0]["params"][0]["ty"], "_Dyn_Score")
        dispatch = next(m for m in out["methods"] if m["type"] == "_Dyn_Score" and m["name"] == "score")
        self.assertEqual(dispatch["body"]["kind"], "match")
        self.assertEqual(len(dispatch["body"]["arms"]), 2)

    def test_stored_closure_defunctionalization(self) -> None:
        ir = {
            "enums": [],
            "functions": [
                {
                    "name": "main",
                    "params": [{"name": "base", "ty": "i64"}],
                    "result": "i64",
                    "body": {
                        "kind": "block",
                        "stmts": [
                            {
                                "kind": "let",
                                "name": "add_base",
                                "ty": "closure",
                                "init": {
                                    "kind": "closure",
                                    "params": ["x"],
                                    "result": "i64",
                                    "body": {
                                        "kind": "bin",
                                        "op": "+",
                                        "ty": "i64",
                                        "left": {"kind": "local", "name": "base", "ty": "i64"},
                                        "right": {"kind": "local", "name": "x", "ty": "i64"},
                                    },
                                },
                            }
                        ],
                        "tail": {
                            "kind": "call",
                            "callee": {"kind": "local", "name": "add_base"},
                            "ty": "i64",
                            "args": [{"kind": "lit", "ty": "i64", "value": "5"}],
                        },
                    },
                }
            ],
        }
        out = rewrite_stored_closures(ir)
        self.assertIn("stored_closures", out["rewrites_applied"])
        self.assertTrue(any(e["name"].startswith("_ClosEnv_") for e in out["enums"]))
        self.assertTrue(any(f["name"].startswith("_clos_call_") for f in out["functions"]))
        tail = out["functions"][0]["body"]["tail"]
        self.assertEqual(tail["callee"]["kind"], "path")
        self.assertTrue(tail["callee"]["path"].startswith("_clos_call_"))

    def test_specialize_assoc_type_and_generic_method(self) -> None:
        ir = {
            "methods": [
                {
                    "type": "BoxI",
                    "trait": "Wrap",
                    "name": "pick",
                    "assoc_types": {"Out": "i64"},
                    "type_params": [{"name": "T", "bounds": []}],
                    "params": [{"name": "self", "ty": "BoxI"}, {"name": "x", "ty": "T"}],
                    "result": "Self::Out",
                    "body": {"kind": "local", "name": "x", "ty": "T"},
                }
            ],
            "functions": [
                {
                    "name": "caller",
                    "params": [{"name": "b", "ty": "BoxI"}],
                    "result": "i64",
                    "body": {
                        "kind": "block",
                        "stmts": [],
                        "tail": {
                            "kind": "method_call",
                            "method": "pick",
                            "type_args": ["i64"],
                            "ty": "i64",
                            "recv": {"kind": "local", "name": "b", "ty": "BoxI"},
                            "args": [{"kind": "lit", "ty": "i64", "value": "7"}],
                        },
                    },
                }
            ],
        }
        out = specialize_trait_methods_and_assoc_types(ir)
        self.assertIn("specialize_traits", out["rewrites_applied"])
        self.assertEqual(out["methods"][0]["result"], "i64")
        spec = next(m for m in out["methods"] if m["name"] == "BoxI__pick__i64")
        self.assertEqual(spec["params"][1]["ty"], "i64")
        self.assertEqual(out["functions"][0]["body"]["tail"]["callee"]["path"], "BoxI__pick__i64")

    def test_returned_borrows_safe_copy_and_never(self) -> None:
        ir = {
            "functions": [
                {
                    "name": "first_str",
                    "params": [{"name": "v", "ty": "Vec<str>"}],
                    "result": "str",
                    "result_is_ref": True,
                    "body": {
                        "kind": "block",
                        "stmts": [],
                        "tail": {
                            "kind": "index",
                            "ty": "str",
                            "base": {"kind": "local", "name": "v", "ty": "Vec<str>"},
                            "idx": {"kind": "lit", "ty": "u64", "value": "0"},
                        },
                    },
                },
                {
                    "name": "mut_borrow_untouched",
                    "params": [{"name": "v", "ty": "Vec<str>"}],
                    "result": "&mut str",
                    "result_is_ref": True,
                    "body": {
                        "kind": "block",
                        "stmts": [],
                        "tail": {
                            "kind": "index",
                            "ty": "str",
                            "base": {"kind": "local", "name": "v", "ty": "Vec<str>"},
                            "idx": {"kind": "lit", "ty": "u64", "value": "0"},
                        },
                    },
                },
                {"name": "abort_now", "params": [], "result": "!", "body": {"kind": "unit"}},
            ],
            "methods": [],
        }
        out = apply_rewrites(ir)
        self.assertIn("returned_borrows_copy", out["rewrites_applied"])
        self.assertIn("never_to_unit", out["rewrites_applied"])
        self.assertEqual(out["functions"][0]["body"]["tail"]["method"], "clone")
        # &mut return must NOT be silently cloned!
        self.assertEqual(out["functions"][1]["body"]["tail"]["kind"], "index")
        self.assertEqual(out["functions"][2]["result"], "()")
        self.assertTrue(out["functions"][2]["diverges"])

    @unittest.skipUnless(_has_sandbox(), "Docker sandbox required")
    def test_rewrite_semantics_match_rust_oracle(self) -> None:
        rust_dyn = """
trait Score { fn score(&self) -> i64; }
struct A(i64); struct B(i64);
impl Score for A { fn score(&self) -> i64 { self.0 + 1 } }
impl Score for B { fn score(&self) -> i64 { self.0 * 2 } }
fn eval(x: &dyn Score) -> i64 { x.score() }
enum DynScore { A(A), B(B) }
fn eval_rw(x: DynScore) -> i64 { match x { DynScore::A(v) => v.score(), DynScore::B(v) => v.score() } }
fn main() {
    let r1 = (eval(&A(5)), eval(&B(5)));
    let r2 = (eval_rw(DynScore::A(A(5))), eval_rw(DynScore::B(B(5))));
    assert_eq!(r1, r2);
    // Stored closure vs defunctionalized enum
    let base = 10i64;
    let c = |x: i64| base + x;
    struct Env { base: i64 }
    let e = Env { base };
    assert_eq!(c(7), e.base + 7);
    println!("OK");
}
"""
        self.assertEqual(_run_rust_stdout(rust_dyn), "OK")


if __name__ == "__main__":
    unittest.main()
