"""Smoke test for `scripts/migrate_fuzz.py` (skipped if Docker sandbox is unavailable)."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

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


@unittest.skipUnless(_has_sandbox(), f"Docker image {DEFAULT_SANDBOX_IMAGE} not available")
class MigrateFuzzSmokeTests(unittest.TestCase):
    def test_fuzz_two_seeds_pass_or_trap_match(self) -> None:
        import migrate_fuzz

        payload = migrate_fuzz.run_fuzz_batch(start_seed=0, count=2, image=DEFAULT_SANDBOX_IMAGE)
        counts = payload["counts"]
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["mismatch"], 0, payload["seeds"])
        self.assertEqual(counts["migrate_fail"], 0, payload["seeds"])
        self.assertEqual(counts["orig_build_fail"], 0, payload["seeds"])
        self.assertTrue(counts["source_unchanged_all"])


if __name__ == "__main__":
    unittest.main()
