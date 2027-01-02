"""End-to-end tests for `transfusion migrate` (Gate 1, Gate 2, honest accounting)."""
from __future__ import annotations

import shutil
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from transfusion.migrate import _hash_source_tree, migrate_crate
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


def _run_in_docker(bin_dir: Path, cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{bin_dir.resolve()}:/b:ro",
            DEFAULT_SANDBOX_IMAGE, "sh", "-c", cmd,
        ],
        capture_output=True, text=True, timeout=60,
    )


@unittest.skipUnless(_has_sandbox(), f"Docker image {DEFAULT_SANDBOX_IMAGE} not available")
class MigrateTests(unittest.TestCase):
    def test_gate1_args_stdin_stdout_stderr_exit_panic_parity(self) -> None:
        with TemporaryDirectory(prefix="tf-mig-g1-") as tmp:
            root = Path(tmp)
            crate = root / "app"
            (crate / "src").mkdir(parents=True)
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "mig_g1_demo"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (crate / "src" / "main.rs").write_text(
                """
use std::io::{self, Read};

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.get(1).map(|s| s.as_str()) == Some("panic") {
        panic!("boom-parity");
    }
    if args.get(1).map(|s| s.as_str()) == Some("exit") {
        std::process::exit(42);
    }
    if args.get(1).map(|s| s.as_str()) == Some("stderr") {
        eprintln!("err-parity");
        return;
    }
    let mut s = String::new();
    io::stdin().read_to_string(&mut s).unwrap();
    println!("args={:?} stdin={:?}", &args[1..], s);
}
""".lstrip(),
                encoding="utf-8",
            )
            before = _hash_source_tree(crate)
            out = root / "out"
            rep = migrate_crate(crate, out, use_cache=False)
            after = _hash_source_tree(crate)

            self.assertTrue(rep["gate1_ok"], rep["diagnostics"])
            self.assertTrue(rep["source_unchanged"])
            self.assertEqual(before, after)

            bin_dir = Path(rep["binary"]).parent
            name = Path(rep["binary"]).name

            # Args + stdin + stdout
            r1 = _run_in_docker(bin_dir, f'printf "hi" | /b/{name} foo bar')
            self.assertEqual(r1.returncode, 0)
            self.assertEqual(r1.stdout.strip(), 'args=["foo", "bar"] stdin="hi"')

            # Custom exit code
            r2 = _run_in_docker(bin_dir, f"/b/{name} exit")
            self.assertEqual(r2.returncode, 42)

            # Stderr
            r3 = _run_in_docker(bin_dir, f"/b/{name} stderr")
            self.assertEqual(r3.returncode, 0)
            self.assertEqual(r3.stderr.strip(), "err-parity")

            # Panic
            r4 = _run_in_docker(bin_dir, f"/b/{name} panic")
            self.assertEqual(r4.returncode, 101)
            self.assertIn("boom-parity", r4.stderr)

    def test_gate2_replaces_verified_fn_and_propagates_trap(self) -> None:
        with TemporaryDirectory(prefix="tf-mig-g2-") as tmp:
            root = Path(tmp)
            crate = root / "app"
            (crate / "src").mkdir(parents=True)
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "mig_g2_demo"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (crate / "src" / "lib.rs").write_text(
                """
pub fn add_checked(a: i64, b: i64) -> i64 {
    a + b
}
""".lstrip(),
                encoding="utf-8",
            )
            (crate / "src" / "main.rs").write_text(
                """
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let mode = args.get(1).map(|s| s.as_str()).unwrap_or("ok");
    if mode == "trap" {
        println!("{}", mig_g2_demo::add_checked(i64::MAX, 1));
    } else {
        println!("{}", mig_g2_demo::add_checked(19, 23));
    }
}
""".lstrip(),
                encoding="utf-8",
            )
            out = root / "out"
            rep = migrate_crate(crate, out, use_cache=False)

            self.assertTrue(rep["gate1_ok"], rep["diagnostics"])
            self.assertTrue(rep["gate2_ok"], rep["diagnostics"])
            self.assertEqual(rep["native_functions"], 1)
            self.assertGreater(rep["native_fn_pct"], 0.0)
            self.assertTrue(rep["source_unchanged"])

            bin_dir = Path(rep["binary"]).parent
            name = Path(rep["binary"]).name

            ok = _run_in_docker(bin_dir, f"/b/{name} ok")
            self.assertEqual(ok.returncode, 0)
            self.assertEqual(ok.stdout.strip(), "42")

            trap = _run_in_docker(bin_dir, f"/b/{name} trap")
            self.assertEqual(trap.returncode, 101)
            self.assertIn("blood trap code=", trap.stderr)

    def test_gate2_defid_spans_bin_only_private_fn_and_serialized_bridge(self) -> None:
        with TemporaryDirectory(prefix="tf-mig-bin-priv-") as tmp:
            root = Path(tmp)
            crate = root / "app"
            (crate / "src").mkdir(parents=True)
            (crate / "Cargo.toml").write_text(
                '[package]\nname = "mig_bin_priv_demo"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (crate / "src" / "main.rs").write_text(
                """
fn sum_vec(xs: Vec<i64>) -> i64 {
    let mut acc: i64 = 0;
    for x in xs {
        acc += x;
    }
    acc
}

fn priv_mul(a: i64, b: i64) -> i64 {
    a * b
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.get(1).map(|s| s.as_str()) == Some("trap") {
        println!("{}", priv_mul(i64::MAX, 2));
    } else if args.get(1).map(|s| s.as_str()) == Some("vec") {
        let v = vec![10i64, 20i64, 12i64];
        println!("{}", sum_vec(v));
    } else {
        println!("{}", priv_mul(6, 7));
    }
}
""".lstrip(),
                encoding="utf-8",
            )
            out = root / "out"
            rep = migrate_crate(crate, out, use_cache=False, try_whole_program=False)

            self.assertEqual(rep["kind"], "bin")
            self.assertTrue(rep["gate1_ok"], rep["diagnostics"])
            self.assertTrue(rep["gate2_ok"], rep["diagnostics"])
            self.assertGreater(rep["spans_extracted"], 0)
            self.assertGreaterEqual(len(rep["native_def_ids"]), 1)
            self.assertGreaterEqual(rep["native_functions"], 1)
            self.assertTrue(rep["source_unchanged"])

            bin_dir = Path(rep["binary"]).parent
            name = Path(rep["binary"]).name

            ok = _run_in_docker(bin_dir, f"/b/{name} ok")
            self.assertEqual(ok.returncode, 0)
            self.assertEqual(ok.stdout.strip(), "42")

            vec_r = _run_in_docker(bin_dir, f"/b/{name} vec")
            self.assertEqual(vec_r.returncode, 0)
            self.assertEqual(vec_r.stdout.strip(), "42")

            trap = _run_in_docker(bin_dir, f"/b/{name} trap")
            self.assertEqual(trap.returncode, 101)
            self.assertIn("blood trap code=", trap.stderr)


if __name__ == "__main__":
    unittest.main()
