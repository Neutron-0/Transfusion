"""Status is a read-only resume point. Live behavior is checked through the session audit."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from transfusion.core import Problem, file_hash, load, save, seal
from transfusion.session import Failure, Session
from transfusion.status import inspect_status
from transfusion.translate import lower


CAT = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"]


def _can_symlink(root: Path) -> bool:
    probe, target = root / ".sym-probe", root / ".sym-target"
    target.write_bytes(b"")
    try:
        probe.symlink_to(target)
        return True
    except OSError:
        return False
    finally:
        probe.unlink(missing_ok=True)
        target.unlink(missing_ok=True)


class Status(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="mn-inspect-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.plan = self.root / "transfusion.json"
        self.config = dict(version=1, original=CAT, protocol="json",
                           cases=[{"private": "secret label"}],
                           port={"kind": "command", "command": CAT})

    def inspect(self, *args, **kwargs):
        def snapshot():
            return sorted((str(p), p.lstat().st_mtime_ns) for p in self.root.rglob("*"))
        before = snapshot()
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected command")), \
             patch.object(Session, "execute", side_effect=AssertionError("unexpected workload")):
            report = inspect_status(self.root, *args, **kwargs)
        self.assertEqual(snapshot(), before)
        self.assertNotIn("secret label", json.dumps(report))
        return report

    def test_no_artifacts_or_unverified_plan(self):
        self.assertEqual(self.inspect()["status"], "empty")
        save(self.plan, self.config)
        report = self.inspect()
        self.assertEqual(report["status"], "planned")
        self.assertEqual(report["plan"], "transfusion.json")
        self.assertFalse((self.root / ".transfusion").exists())
        self.assertEqual(self.inspect(plan=Path("unknown.json"))["status"], "blocked")

    def test_checked_against_files_without_replaying_commands(self):
        (self.root / "dep.py").write_text("version = 1")
        save(self.plan, {**self.config, "sources": ["dep.py"]})
        runner = Session.from_path(self.plan)
        runner.record()
        self.assertEqual(self.inspect()["status"], "recorded")
        runner.verify()
        report = self.inspect()
        self.assertEqual(report["status"], "sampled")
        self.assertEqual(report["targets"], ["command"])
        self.assertEqual(report["verified_samples"], 1)
        self.assertEqual(report["evidence"], ".transfusion/latest.json")
        (self.root / "dep.py").write_text("version = 2")
        self.assertEqual(self.inspect()["status"], "stale")
        runner.invalidate("secret label")
        self.assertEqual(self.inspect()["status"], "incomplete")

    def test_mismatch_retains_only_local_fixture_reference(self):
        save(self.plan, {**self.config, "port": {"kind": "command", "command": [sys.executable, "-c", "print('1')"]}})
        with self.assertRaises(Failure):
            Session.from_path(self.plan).verify(budget=0)
        report = self.inspect()
        self.assertEqual(report["status"], "mismatch")
        fixture = self.root / report["regression"]
        self.assertTrue(fixture.is_file())
        fixture.write_text("{}")
        self.assertEqual(self.inspect()["status"], "stale")

    def test_profile_and_conflicting_defaults(self):
        plan = self.root / ".transfusion/plan.json"
        save(plan, self.config)
        runner = Session.from_path(plan)
        seal(plan.parent / "first.json", dict(identity=runner.inputs(), input=self.config["cases"][0],
                                              outcome=runner.stable(None, self.config["cases"][0], "original")))
        save(plan.parent / "draft/translation.json", {"status": "checked"})
        report = self.inspect()
        self.assertEqual(report["status"], "profiled")
        self.assertEqual(report["draft"], ".transfusion/draft")
        save(self.plan, self.config)
        with self.assertRaisesRegex(Problem, "both"):
            self.inspect()
        with self.assertRaises(Problem):
            self.inspect(self.root, plan=self.plan)
        self.assertEqual(self.inspect(plan=plan)["status"], "profiled")
        self.assertEqual(self.inspect(plan=self.plan)["status"], "profiled")
        plan.write_text("{}")
        self.assertEqual(self.inspect(plan=plan)["status"], "blocked")

    def test_static_translation_is_never_inferred_to_have_passed(self):
        source = self.root / "source.py"
        source.write_text("raise RuntimeError('never import me')\n"
                          "def square(x): return x * x\ndef skipped(x): return x.upper()\n")
        out = self.root / "blood-port"
        lower(source, out)
        report = self.inspect()
        self.assertEqual(report["status"], "emitted")
        self.assertTrue(report["partial"])
        self.assertEqual((report["emitted"], report["blocked"]), (1, 1))
        self.assertEqual(report["diagnostics"][0]["function"], "skipped")
        self.assertEqual(self.inspect(Path("blood-port")), report)
        file = out / "translation.json"
        data = load(file)
        save(file, {**data, "status": "checked"})
        self.assertEqual(self.inspect()["status"], "checked")
        port = out / "port/port.blood"
        port.write_text(port.read_text() + "// edit\n")
        self.assertEqual(self.inspect()["status"], "edited")
        save(file, {**data, "status": "sampled", "verified_samples": 999})
        self.assertEqual(self.inspect()["status"], "stale")
        save(file, data)
        source.write_text("def square(n): return n")
        self.assertEqual(self.inspect()["status"], "stale")

    def test_skipped_rust_items_are_partial_and_reported(self):
        source = self.root / "shape.rs"
        source.write_text("pub struct Point { x: i32 }\n"
                          "pub enum Mode { A, B }\n"
                          "pub fn square(x: i32) -> i32 { x * x }\n")
        out = self.root / "shapes"
        _, _, summary = lower(source, out)
        self.assertEqual((summary["emitted"], summary["blocked"], summary["skipped"],
                          summary["partial"]), (1, 0, 2, True))
        report = self.inspect(out)
        self.assertEqual(report["status"], "emitted")
        self.assertTrue(report["partial"])
        self.assertEqual([(row["kind"], row["item"], row["line"]) for row in report["diagnostics"]],
                         [("struct", "Point", 1), ("enum", "Mode", 2)])
        self.assertTrue(all(row["reason"] for row in report["diagnostics"]))

    def test_unrelated_passing_plan_cannot_approve_a_translation(self):
        source = self.root / "source.py"
        source.write_text("def square(x): return x * x\n")
        out = self.root / "review"
        lower(source, out)
        other = out / "transfusion.json"
        save(other, self.config)
        Session.from_path(other).verify()
        self.assertEqual(self.inspect(plan=other)["status"], "sampled")
        data = load(out / "translation.json")
        data["files"][0].update(plan=other.name, plan_sha256=file_hash(other))
        save(out / "translation.json", {**data, "status": "sampled"})
        self.assertEqual(self.inspect(out)["status"], "stale")

    def test_symlinks_and_damaged_reports(self):
        if not _can_symlink(self.root):
            self.skipTest("symlinks require privilege on this Windows host")
        save(self.plan, self.config)
        self.plan.with_name("alias.json").symlink_to(self.plan)
        with self.assertRaises(Problem):
            self.inspect(plan=Path("alias.json"))
        save(self.root / ".transfusion/other.json", {"secret label": "secret label"})
        (self.root / ".transfusion/latest.json").symlink_to("other.json")
        self.assertEqual(self.inspect()["status"], "blocked")
        out = self.root / "review"
        save(out / "translation.json", {"status": "sampled", "version": 1})
        self.assertEqual(self.inspect(out)["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
