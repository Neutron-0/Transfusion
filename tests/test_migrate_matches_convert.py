"""Contract test: any crate that `convert` passes, `migrate` must output as pure Blood with parity."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from transfusion.migrate import migrate_crate
from transfusion.port import DEFAULT_SANDBOX_IMAGE
from transfusion.rust_cli_convert import convert_cli_crate

CACHE_DIR = ROOT / ".cache" / "outside_dev"


def _has_sandbox() -> bool:
    if not shutil.which("docker"):
        return False
    p = subprocess.run(["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE], capture_output=True, text=True)
    return p.returncode == 0


@unittest.skipUnless(_has_sandbox(), f"Docker image {DEFAULT_SANDBOX_IMAGE} not available")
class MigrateMatchesConvertTests(unittest.TestCase):
    def _assert_migrate_matches_convert(self, crate_dir: Path, parity_cases: list[dict] | None = None) -> None:
        with TemporaryDirectory(prefix="tf-mig-conv-") as td:
            base = Path(td)
            conv = convert_cli_crate(crate_dir, base / "conv", image=DEFAULT_SANDBOX_IMAGE)
            if conv.get("status") != "ok" or not conv.get("build_ok"):
                self.fail(f"expected convert to pass for {crate_dir.name}, got: {conv}")
            mig = migrate_crate(
                crate_dir,
                base / "mig",
                image=DEFAULT_SANDBOX_IMAGE,
                parity_cases=parity_cases,
                try_whole_program=True,
            )
            self.assertEqual(mig["mode"], "pure_blood", f"{crate_dir.name} fell back to {mig['mode']}: {mig.get('diagnostics')}")
            self.assertTrue(mig["pure_blood"])
            self.assertEqual(mig["native_fn_pct"], 100.0)
            self.assertEqual(mig["native_line_pct"], 100.0)
            self.assertTrue(mig["parity_ok"])
            self.assertEqual(mig["parity_matched"], mig["parity_total"])
            self.assertTrue(mig["source_unchanged"])

    def test_outside_apps_convert_and_migrate_pure_blood(self) -> None:
        cases = [
            ("adimsaenko__eip55-checksum", [{"name": "addr", "args": ["0x5aaeb6053f3e94c9b9a09f33669435e7ef1beaed"], "stdin": b""}]),
            ("italiy1912__eip55-sum", [{"name": "addr", "args": ["0x5aaeb6053f3e94c9b9a09f33669435e7ef1beaed"], "stdin": b""}]),
            ("azman82__abidec-rs", [{"name": "empty", "args": [], "stdin": b""}]),
            ("ete325__keccak-selector", [{"name": "sig", "args": ["transfer(address,uint256)"], "stdin": b""}]),
        ]
        checked = 0
        for slug, pcases in cases:
            app_dir = CACHE_DIR / slug
            if not (app_dir / "Cargo.toml").is_file():
                continue
            checked += 1
            with self.subTest(app=slug):
                self._assert_migrate_matches_convert(app_dir, pcases)
        if checked == 0:
            self.skipTest("no cached outside apps found")

    def test_local_example_cli_suite_matches_convert(self) -> None:
        crate_dir = ROOT / "examples" / "cli_suite" / "expr_calc"
        if not (crate_dir / "Cargo.toml").is_file():
            self.skipTest("expr_calc example not found")
        self._assert_migrate_matches_convert(crate_dir, [{"name": "calc", "args": ["2+3*4"], "stdin": b""}])


if __name__ == "__main__":
    unittest.main()
