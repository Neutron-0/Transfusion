"""Public CLI integration tests. No compiler is required for static translation."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

CLI = [sys.executable, str(Path(__file__).resolve().parents[1] / "bin/transfusion")]
BLOOD = shutil.which(os.environ.get("BLOOD", "blood"))


class TranslateCLI(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="mn-source-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, action, *args, status=0):
        proc = subprocess.run([*CLI, action, "--json", *args], cwd=self.root,
                              capture_output=True, text=True, timeout=180)
        self.assertEqual(proc.returncode, status, proc.stderr + proc.stdout[:500])
        return json.loads(proc.stdout)

    def test_narrow_and_keep_helpers_without_running_input(self):
        source = self.root / "calc.py"
        text = ('raise RuntimeError("do not import me")\n'
                'def double(x): return 2*x\n'
                'def bill(x): return double(x) - 3\n'
                'def complex(x): return x.upper()\n')
        source.write_text(text)
        result = self.cli("translate", "calc.py", "port", "-f", "bill", "--strict")
        self.assertEqual(result["status"], "emitted")
        self.assertEqual((result["emitted"], result["exports"]), (2, 1))
        out = self.root / "port/port/port.blood"
        generated = out.read_text()
        self.assertIn('port_double(', generated)
        self.assertIn('@export("port_bill")', generated)
        self.assertNotIn('@export("port_double")', generated)
        self.assertNotIn('complex', generated)
        self.cli("translate", "calc.py", "port", status=2)
        self.assertEqual(generated, out.read_text())
        self.assertEqual(source.read_text(), text)
        self.assertEqual(self.cli("translate", "calc.py", "strict", "--strict", status=2)["blocked"], 1)

    def test_blocked_dependency_becomes_a_visible_trapping_stub(self):
        (self.root / "app.rs").write_text("pub fn bad(x: i32) -> i32 { missing(x) }\n"
                                           "pub fn other(x: i32) -> i32 { bad(x) + 1 }\n")
        report = self.cli("translate", "app.rs", status=2)
        self.assertEqual((report["emitted"], report["blocked"], report["exports"], report["partial"]),
                         (0, 2, 0, True))
        rows = report["files"][0]["functions"]
        self.assertEqual([(row["name"], row["status"], row["stub"], row["symbol"]) for row in rows],
                         [("bad", "blocked", True, "port_bad"),
                          ("other", "blocked", True, "port_other")])
        self.assertIn("requires unsupported helper bad", rows[1]["reason"])
        code = (self.root / "blood-port/port/port.blood").read_text()
        self.assertEqual(code.count("assert(false) // TODO(Transfusion):"), 2)
        self.assertIn("pub fn port_bad() -> i32", code)
        self.assertIn("pub fn port_other() -> i32", code)
        self.assertIn("TODO(Transfusion): app.rs:1 bad was not translated:", code)
        self.assertNotIn("@export", code)

    def test_duplicate_source_names_get_distinct_stub_symbols(self):
        (self.root / "dup.py").write_text("def f(x): return x\n"
                                          "def f(x): return x + 1\n")
        report = self.cli("translate", "dup.py", status=2)
        rows = report["files"][0]["functions"]
        self.assertEqual([row["symbol"] for row in rows], ["port_f", "port_f_stub_2"])
        code = (self.root / "blood-port/port/port.blood").read_text()
        self.assertIn("pub fn port_f() -> i32", code)
        self.assertIn("pub fn port_f_stub_2() -> i32", code)
        self.assertEqual(code.count("assert(false)"), 2)

    def test_partial_package_keeps_good_code_and_strict_controls_exit(self):
        source = ("pub fn good(x: i32) -> i32 { x + 1 }\n"
                  "pub fn gap(x: i32) -> i32 { missing(x) }\n")
        (self.root / "mix.rs").write_text(source)
        loose = self.cli("translate", "mix.rs", "partial")
        self.assertEqual((loose["emitted"], loose["blocked"], loose["exports"], loose["partial"]),
                         (1, 1, 1, True))
        code = (self.root / "partial/port/port.blood").read_text()
        self.assertIn('@export("port_good")', code)
        self.assertIn("pub fn port_gap() -> i32", code)
        self.assertNotIn('@export("port_gap")', code)
        self.assertIn("assert(false) // TODO(Transfusion):", code)
        strict = self.cli("translate", "mix.rs", "strict", "--strict", status=2)
        self.assertTrue(strict["partial"])
        self.assertEqual(strict["emitted"], loose["emitted"])
        self.assertEqual((self.root / "strict/port/port.blood").read_text(), code)
        plain = subprocess.run([*CLI, "translate", "mix.rs", "explain"], cwd=self.root,
                               capture_output=True, text=True, timeout=180)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertIn("gap", plain.stdout)
        self.assertIn("Unverified", plain.stdout)

    def test_skipped_rust_structs_and_enums_are_reported_and_partial(self):
        (self.root / "shapes.rs").write_text("pub struct Point { x: i32 }\n"
                                             "pub enum Kind { A, B }\n"
                                             "pub fn okay(x: i32) -> i32 { x + 1 }\n")
        report = self.cli("translate", "shapes.rs", "shapes")
        self.assertEqual((report["status"], report["emitted"], report["blocked"],
                          report["skipped"], report["exports"], report["partial"]),
                         ("emitted", 1, 0, 2, 1, True))
        self.assertEqual([(item["kind"], item["name"], item["line"], item["reason"])
                          for item in report["files"][0]["skipped"]], [
            ("struct", "Point", 1, "unsupported Rust struct"),
            ("enum", "Kind", 2, "unsupported Rust enum"),
        ])
        code = (self.root / "shapes/port/port.blood").read_text()
        self.assertIn("pub fn port_okay(", code)
        self.assertNotIn("Point", code)
        self.assertNotIn("assert(false)", code)
        strict = self.cli("translate", "shapes.rs", "strict", "--strict", status=2)
        self.assertTrue(strict["partial"])
        self.assertEqual(strict["skipped"], 2)

    def test_rust_macro_subset_translates_completely(self):
        source = 'const LIMIT: i32 = 5;\n' \
                 'pub fn checked(x: i32) -> i32 {\n' \
                 '    assert!(x > 0, "positive");\n' \
                 '    debug_assert_ne!(x, 0);\n' \
                 '    assert_eq!(matches!(x, 1 | 2..=LIMIT), x <= LIMIT);\n' \
                 '    dbg!(x + 1)\n' \
                 '}\n' \
                 'pub fn halt(x: i32) -> i32 {\n' \
                 '    if x < 0 { panic!("negative") } else { x }\n' \
                 '}\n'
        (self.root / "macros.rs").write_text(source)
        report = self.cli("translate", "macros.rs", "macros", "--strict")
        self.assertEqual((report["status"], report["emitted"], report["blocked"],
                          report["skipped"], report["exports"], report["partial"]),
                         ("emitted", 2, 0, 0, 2, False))
        code = (self.root / "macros/port/port.blood").read_text()
        self.assertIn('assert((v_x > 0i32)) // positive', code)
        self.assertIn("assert((v_x != 0i32))", code)
        self.assertIn("dbg((v_x + 1i32))", code)
        self.assertIn("assert(false) // negative", code)
        self.assertIn('@export("port_checked")', code)
        self.assertIn('@export("port_halt")', code)

    @unittest.skipUnless(BLOOD, "requires Blood on PATH or set BLOOD to its executable")
    def test_macro_package_passes_blood_check(self):
        source = ('pub fn checked(x: i32) -> i32 {\n'
                  '    assert!(x > 0, "positive");\n'
                  '    debug_assert!(x < 100);\n'
                  '    assert_ne!(x, 7);\n'
                  '    debug_assert_eq!(x, x);\n'
                  '    let ok = matches!(x, 1 | 2..=5);\n'
                  '    dbg!(ok);\n'
                  '    dbg!(x + 1)\n'
                  '}\n'
                  'pub fn halt(x: i32) -> i32 { if x < 0 { todo!() } else { x } }\n'
                  'pub fn stop(x: i32) -> i32 { if x < 0 { unreachable!(); } x }\n'
                  'pub fn missing(x: i32) -> i32 { if x < 0 { unimplemented!() } else { x } }\n')
        (self.root / "macros.rs").write_text(source)
        report = self.cli("translate", "macros.rs", "macros", "--strict")
        self.assertEqual((report["emitted"], report["blocked"], report["partial"]),
                         (4, 0, False))
        result = subprocess.run([BLOOD, "check"], cwd=self.root / "macros/port",
                                capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(BLOOD, "requires Blood on PATH or set BLOOD to its executable")
    def test_partial_and_stub_packages_pass_blood_check(self):
        cases = {
            "mixed": ("pub fn good(x: i32) -> i32 { x + 1 }\n"
                      "pub fn gap(x: i32) -> i32 { missing(x) }\n", 0),
            "stubs": ("pub fn bad(x: i32) -> i32 { missing(x) }\n"
                      "pub fn other(x: i32) -> i32 { bad(x) + 1 }\n", 2),
        }
        for name, (source, code) in cases.items():
            with self.subTest(name=name):
                (self.root / f"{name}.rs").write_text(source)
                self.cli("translate", f"{name}.rs", name, status=code)
                result = subprocess.run([BLOOD, "check"], cwd=self.root / name / "port",
                                        capture_output=True, text=True, timeout=180)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_go_emits_a_real_draft_and_never_runs_the_workload_twice(self):
        text = ("def charge(x): return x * x + 1\n"
                "with open('hits','a') as counter: counter.write('x')\n"
                "print(sum(charge(i) for i in range(5000)))\n")
        (self.root / "app.py").write_text(text)
        result = self.cli("go", "--", sys.executable, "app.py")
        self.assertEqual(result["draft"]["emitted"], 1)
        draft = self.root / result["draft"]["directory"] / "port/port.blood"
        self.assertIn("port_charge", draft.read_text())
        self.assertEqual((self.root / "hits").read_text(), "x")
        draft.write_text("// user changes\n")
        self.cli("go", "--", sys.executable, "app.py")
        self.assertEqual(draft.read_text(), "// user changes\n")

    def test_ranked_caller_drafts_its_imported_helper_not_unmeasured_code(self):
        (self.root / "costs.py").write_text("def price(x): return x + 1\n")
        (self.root / "app.py").write_text(
            "from costs import price\n"
            "def unused(n): return n * n\n"
            "def total(n):\n"
            "    s = 0\n"
            "    for i in range(n): s += price(i)\n"
            "    return s\n"
            "if __name__ == '__main__': print(total(50000))\n")
        args = ["--", sys.executable, "app.py"]
        self.cli("go", "--profile-only", *args)
        self.assertFalse((self.root / ".transfusion/draft").exists())
        report = self.cli("go", *args)
        out = self.root / report["draft"]["directory"]
        data = json.loads((out / "translation.json").read_bytes())
        rows = {row["name"]: row for rec in data["files"] for row in rec["functions"]}
        self.assertEqual(set(rows), {"total", "price"})
        self.assertEqual(rows["total"]["calls"], ["costs.py:price"])
        self.assertTrue(rows["total"]["exported"])
        self.assertFalse(rows["price"]["exported"])
        repeated = self.cli("go", *args)
        self.assertTrue(repeated["draft"]["kept"])
        self.assertIn("verify .transfusion/draft", (out.parent / "TASK.md").read_text())

    def test_go_refuses_source_drift_before_sealing_the_first_response(self):
        (self.root / "lib.py").write_text("def price(x): return x + 1\n")
        (self.root / "app.py").write_text(
            "import lib\nfrom pathlib import Path\nprint(lib.price(1))\n"
            "Path('lib.py').write_text('def price(x): return x + 9')\n")
        failure = self.cli("go", "--", sys.executable, "app.py", status=2)
        self.assertIn("changed", failure["reason"])
        for name in ("first.json", "draft", "plan.json"):
            self.assertFalse((self.root / ".transfusion" / name).exists())

    def test_go_detects_complete_command_and_wires_actual_input(self):
        (self.root / "charge.py").write_text("def fee(x): return x+2\nprint(fee(int(input())))\n")
        (self.root / "one").write_bytes(b"19\n")
        first = self.cli("go", "--stdin", "one", "--", sys.executable, "charge.py")
        self.assertEqual(first["draft"]["kind"], "app")
        plan = json.loads((self.root / first["plan"]).read_bytes())
        self.assertEqual(plan["port"]["dir"], ".transfusion/draft/port")
        self.assertEqual(plan["cases"], [{"base64": "MTkK"}])
        self.assertNotIn("evidence", first)

    def test_folder_verification_keeps_edits_and_rejects_stale_sources(self):
        source = self.root / "maths.py"
        source.write_text("def double(n): return n + n\n")
        self.cli("translate", "maths.py", "draft")
        out = self.root / "draft/port/port.blood"
        edited = out.read_text() + "// local edit\n"
        out.write_text(edited)
        source.write_text("raise RuntimeError('do not run')\n")
        result = self.cli("verify", "draft", status=2)
        self.assertIn("stale draft", result["reason"])
        self.assertFalse((self.root / "draft/caller").exists())
        self.assertEqual(out.read_text(), edited)
        source.write_text("def double(n): return n + n\n")
        result = self.cli("verify", "draft", "--compiler", "./missing", "--count", "3", status=2)
        self.assertIn("missing", result["reason"])
        self.assertEqual(out.read_text(), edited)
        plan = self.root / "draft/transfusion.json"
        self.assertEqual(len(json.loads(plan.read_bytes())["cases"][0]["inputs"]), 3)
        plan.write_text("{}")
        self.assertIn("plan changed", self.cli("verify", "draft", status=2)["reason"])
        self.assertEqual(plan.read_text(), "{}")

    def test_bad_batch_does_not_leave_half_a_caller_behind(self):
        (self.root / "score.mjs").write_text("export function score(n) { return n * 2; }")
        self.cli("translate", "score.mjs", "draft")
        cases = self.root / "cases.jsonl"
        cases.write_text('{"function":"score","inputs":[]}\n')
        self.assertIn("nonempty", self.cli("verify", "draft", "--cases", cases, status=2)["reason"])
        self.assertEqual(sorted(p.name for p in (self.root / "draft").iterdir()),
                         ["port", "translation.json"])
        cases.write_text('{"function":"score","inputs":[[3]]}\n')
        failure = self.cli("verify", "draft", "--cases", cases, "--compiler", "./missing", status=2)
        self.assertIn("missing", failure["reason"])
        self.assertTrue((self.root / "draft/port.mjs").is_file())

    def test_same_name_in_different_modules(self):
        for filename in ("a.py", "b.py"):
            (self.root / filename).write_text("def sum2(a, b): return a+b\n")
        report = self.cli("translate", ".", "paired")
        self.assertEqual(report["exports"], 2)
        self.assertEqual(len({f["functions"][0]["symbol"] for f in report["files"]}), 2)


if __name__ == "__main__":
    unittest.main()
