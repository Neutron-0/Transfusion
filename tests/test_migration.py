"""Verify backward compatibility and migration from Mnemo to Transfusion."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from transfusion.core import save
from transfusion.session import Session, plan_path
from transfusion.status import inspect_status

CAT = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"]


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="tf-migrate-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_legacy_mnemo_project_resumes_and_migrates(self):
        legacy_plan = self.root / "mnemo.json"
        (self.root / ".mnemo").mkdir()
        save(legacy_plan, {"version": 1, "original": CAT, "cases": ["hello"],
                           "port": {"kind": "command", "command": CAT}})
        self.assertEqual(plan_path(self.root), legacy_plan)

        # Resume and verify using the legacy .mnemo state directory.
        session = Session(self.root)
        self.assertEqual(session.work.name, ".mnemo")
        self.assertEqual(session.verify()["status"], "sampled")
        self.assertEqual(inspect_status(self.root)["status"], "sampled")

        # Check-only migration leaves files untouched.
        check = subprocess.run(
            [sys.executable, str(ROOT / "bin/transfusion"), "migrate", "--check", "--json"],
            cwd=self.root, capture_output=True, text=True, timeout=60, check=True,
        )
        info = json.loads(check.stdout)
        self.assertTrue(info["legacy_found"])
        self.assertFalse((self.root / ".transfusion").exists())

        # Perform migration and confirm Transfusion state is active.
        run = subprocess.run(
            [sys.executable, str(ROOT / "bin/transfusion"), "migrate", "--json"],
            cwd=self.root, capture_output=True, text=True, timeout=60, check=True,
        )
        done = json.loads(run.stdout)
        self.assertEqual({a["status"] for a in done["actions"]}, {"migrated"})
        self.assertTrue((self.root / ".transfusion").is_dir())
        self.assertTrue((self.root / "transfusion.json").is_file())
        self.assertEqual(inspect_status(self.root)["status"], "sampled")

    def test_legacy_mnemo_cli_alias_works(self):
        res = subprocess.run(
            [sys.executable, str(ROOT / "bin/mnemo"), "--version"],
            cwd=self.root, capture_output=True, text=True, timeout=30, check=True,
        )
        self.assertIn("transfusion", res.stdout)

    def test_fresh_translation_uses_canonical_transfusion_plan(self):
        from transfusion.api import load_port
        from transfusion.translate import _manifest, lower

        src = self.root / "calc.py"
        src.write_text("def double(x: int) -> int:\n    return x + x\n", encoding="utf-8")
        out = self.root / "translated"
        base, units, _ = lower(src, out)
        record, _, exports = units[0]
        _manifest(base, out, record, exports, label="caller", target="native", custom=None,
                  count=2, seed=42, low=0, high=2, node=False, records=[record])
        self.assertTrue((out / "transfusion.json").is_file())
        self.assertFalse((out / "mnemo.json").exists())
        self.assertEqual(plan_path(out), out / "transfusion.json")
        port = load_port(plan_path(out), mode="original")
        self.assertEqual(port.double(7), 14)


if __name__ == "__main__":
    unittest.main()
