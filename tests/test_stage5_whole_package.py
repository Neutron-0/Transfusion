from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic
from transfusion.crate_port import port_crate
from transfusion.port import DEFAULT_SANDBOX_IMAGE


def _tree_hashes(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "target" not in p.parts:
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _has_sandbox() -> bool:
    try:
        return subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(_has_sandbox(), f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
class Stage5WholePackageTests(unittest.TestCase):
    def test_fnv_whole_package_public_api_determinism_resume_and_untouched(self) -> None:
        fnv_dir = Path.home() / ".cache" / "transfusion" / "second-test-set" / "fnv-1.0.7"
        if not (fnv_dir / "Cargo.toml").is_file():
            self.skipTest("second-test-set fnv-1.0.7 not cached")
        before = _tree_hashes(fnv_dir)
        with TemporaryDirectory(prefix="tf-s5-fnv-") as tmp:
            out1 = Path(tmp) / "pkg1"
            out2 = Path(tmp) / "pkg2"
            r1 = port_crate(fnv_dir, out1, image=DEFAULT_SANDBOX_IMAGE)
            r2 = port_crate(fnv_dir, out2, image=DEFAULT_SANDBOX_IMAGE, resume=True, partial_dir=out1 / ".partial")
            self.assertEqual(r1["verified"], 4, r1)
            self.assertEqual(r1["total"], 4, r1)
            self.assertTrue(r1["blood_check_ok"], r1["blood_check_diag"])
            self.assertTrue(r2["blood_check_ok"], r2["blood_check_diag"])
            self.assertEqual(Path(r1["blood_file"]).read_bytes(), Path(r2["blood_file"]).read_bytes())
            self.assertEqual(Path(r1["package_blood"]).read_bytes(), Path(r2["package_blood"]).read_bytes())

            # Exercise ALL verified functions TOGETHER as one Blood package against known FNV-1a vectors!
            bpath = Path(r1["blood_file"])
            joint_test = (
                bpath.read_text(encoding="utf-8")
                + '\ntest "joint_fnv_public_api" {\n'
                + '    let h0 = FnvHasher.default()\n'
                + '    assert FnvHasher.finish(h0) == 14695981039346656037u64\n'
                + '    FnvHasher.write(mut h0, [97u8])\n'
                + '    assert FnvHasher.finish(h0) == 12638187200555641996u64\n'
                + '    let h1 = FnvHasher.with_key(14695981039346656037u64)\n'
                + '    FnvHasher.write(mut h1, [98u8])\n'
                + '    assert FnvHasher.finish(h1) == 12638190499090526629u64\n'
                + '}\n'
            )
            atomic(bpath, joint_test.encode("utf-8"))
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{out1.resolve()}:/pkg", "-w", "/pkg",
                    DEFAULT_SANDBOX_IMAGE, "sh", "-c", "blood check && blood test",
                ],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
        self.assertEqual(_tree_hashes(fnv_dir), before, "source crate was modified!")

    def test_adler2_whole_package_public_api(self) -> None:
        adler_dir = Path.home() / ".cache" / "transfusion" / "second-test-set" / "adler2-2.0.1"
        if not (adler_dir / "Cargo.toml").is_file():
            self.skipTest("second-test-set adler2-2.0.1 not cached")
        with TemporaryDirectory(prefix="tf-s5-adler-") as tmp:
            out = Path(tmp) / "pkg"
            r = port_crate(adler_dir, out, image=DEFAULT_SANDBOX_IMAGE)
            self.assertEqual(r["verified"], 5, r)
            self.assertTrue(r["blood_check_ok"], r["blood_check_diag"])
            bpath = Path(r["blood_file"])
            joint_test = (
                bpath.read_text(encoding="utf-8")
                + '\ntest "joint_adler2_public_api" {\n'
                + '    let a0 = Adler32.new()\n'
                + '    let a1 = Adler32.default()\n'
                + '    assert Adler32.checksum(a0) == 1u32\n'
                + '    assert Adler32.checksum(a1) == 1u32\n'
                + '    assert Adler32.finish(a0) == 1u64\n'
                + '    let a2 = Adler32.from_checksum(296878984u32)\n'
                + '    assert Adler32.checksum(a2) == 296878984u32\n'
                + '    assert Adler32.finish(a2) == 296878984u64\n'
                + '}\n'
            )
            atomic(bpath, joint_test.encode("utf-8"))
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{out.resolve()}:/pkg", "-w", "/pkg",
                    DEFAULT_SANDBOX_IMAGE, "sh", "-c", "blood check && blood test",
                ],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)


if __name__ == "__main__":
    unittest.main()
