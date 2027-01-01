"""Permanent regression tests for converted outside std-only Rust CLI apps."""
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

from transfusion.rust_cli_convert import convert_cli_crate
IMAGE = "tf-sandbox-clean:latest"
CACHE_DIR = ROOT / ".cache" / "outside_dev"


def _has_sandbox() -> bool:
    if not shutil.which("docker"):
        return False
    p = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, text=True)
    return p.returncode == 0


def _cached_app(slug: str) -> Path | None:
    p = CACHE_DIR / slug
    return p if (p / "Cargo.toml").is_file() else None


@unittest.skipUnless(_has_sandbox(), "Docker sandbox required")
class OutsideAppRegressionTests(unittest.TestCase):
    def _assert_converts_and_builds(self, slug: str, expected_fns: int) -> None:
        app_dir = _cached_app(slug)
        if app_dir is None:
            self.skipTest(f"cached outside app not found: {CACHE_DIR / slug}")
        with TemporaryDirectory(prefix=f"tf-reg-{slug}-") as td:
            res = convert_cli_crate(app_dir, Path(td) / "blood_out", image=IMAGE)
        self.assertEqual(
            res.get("status"),
            "ok",
            f"{slug} failed to convert/build: {res.get('blockers')}",
        )
        self.assertTrue(res.get("build_ok"))
        self.assertEqual(res.get("functions_total"), expected_fns)

    def test_eip55_checksum_regression(self) -> None:
        self._assert_converts_and_builds("adimsaenko__eip55-checksum", 8)

    def test_abidec_rs_regression(self) -> None:
        self._assert_converts_and_builds("azman82__abidec-rs", 12)

    def test_eip55_sum_regression(self) -> None:
        self._assert_converts_and_builds("italiy1912__eip55-sum", 7)

    def test_keccak_selector_regression(self) -> None:
        self._assert_converts_and_builds("ete325__keccak-selector", 9)


if __name__ == "__main__":
    unittest.main()
