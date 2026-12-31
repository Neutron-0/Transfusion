from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic, mkdir
from transfusion.crate_port import (
    evaluate_cargo_root,
    vendor_cargo_deps,
    verify_mut_method_sequences,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE


def _write_cargo_crate(root: Path, name: str, lib_rs: str) -> Path:
    mkdir(root / "src")
    (root / "Cargo.toml").write_text(
        f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (root / "src" / "lib.rs").write_text(lib_rs, encoding="utf-8")
    return root


def _has_sandbox() -> bool:
    import subprocess
    try:
        return subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(_has_sandbox(), f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
class PrivateFieldTypesTests(unittest.TestCase):
    def test_private_fields_constructors_and_mut_sequences(self) -> None:
        with TemporaryDirectory() as tmp:
            crate_dir = _write_cargo_crate(
                Path(tmp) / "priv_wallet",
                "priv_wallet",
                """
pub struct Wallet {
    balance: u64,
    ops: u32,
}

impl Wallet {
    pub fn new(start: u64) -> Self {
        Wallet { balance: start, ops: 0 }
    }

    pub fn deposit(&mut self, amt: u64) -> u64 {
        self.balance = self.balance.wrapping_add(amt);
        self.ops = self.ops.wrapping_add(1);
        self.balance
    }

    pub fn withdraw(&mut self, amt: u64) -> bool {
        if self.balance >= amt {
            self.balance = self.balance - amt;
            self.ops = self.ops.wrapping_add(1);
            true
        } else {
            false
        }
    }

    pub fn balance(&self) -> u64 {
        self.balance
    }
}

pub struct Opaque {
    secret: u32,
}

impl Opaque {
    pub fn reveal(&self) -> u32 {
        self.secret
    }
}
""",
            )
            orig_lib = (crate_dir / "src" / "lib.rs").read_text(encoding="utf-8")
            res = evaluate_cargo_root(
                "priv_wallet", crate_dir, image=DEFAULT_SANDBOX_IMAGE, use_cache=False,
                include_blood_code=True,
            )
            by_name = {it["name"]: it for it in res["items"]}
            for mname in ("Wallet.new", "Wallet.deposit", "Wallet.withdraw", "Wallet.balance"):
                self.assertEqual(by_name[mname]["status"], "verified", by_name[mname])
            # Opaque has private field and NO public constructor — must stay blocked!
            self.assertEqual(by_name["Opaque.reveal"]["status"], "blocked", by_name["Opaque.reveal"])
            self.assertEqual(by_name["Opaque.reveal"]["category"], "harness_blocker", by_name["Opaque.reveal"])
            # Source crate must be completely untouched.
            self.assertEqual((crate_dir / "src" / "lib.rs").read_text(encoding="utf-8"), orig_lib)

            # Verify multi-step &mut self call sequences including private field `ops`.
            blood_code = by_name["Wallet.deposit"]["blood_code"]
            # Combine all methods cleanly via evaluate_cargo_root's full lowered code?
            # Verify sequence runner against Wallet.deposit + Wallet.withdraw + Wallet.balance.
            from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood
            ir = extract_rust_ir(crate_dir / "src" / "lib.rs", image=DEFAULT_SANDBOX_IMAGE)
            low = lower_rust_ir_to_blood(ir)
            seqs = [
                {
                    "ctor": ("new", [100], ["u64"]),
                    "steps": [
                        ("deposit", [50], ["u64"], "u64", True),
                        ("withdraw", [30], ["u64"], "bool", True),
                        ("withdraw", [500], ["u64"], "bool", True),
                        ("balance", [], [], "u64", False),
                    ],
                },
                {
                    "ctor": ("new", [0], ["u64"]),
                    "steps": [
                        ("deposit", [10], ["u64"], "u64", True),
                        ("deposit", [25], ["u64"], "u64", True),
                        ("withdraw", [35], ["u64"], "bool", True),
                        ("balance", [], [], "u64", False),
                    ],
                },
            ]
            ok, diag = verify_mut_method_sequences(
                crate_dir, "priv_wallet", "Wallet", low["blood_code"],
                {s["name"]: s for s in ir["structs"]},
                {e["name"]: e for e in ir["enums"]},
                seqs,
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertTrue(ok, diag)

            # Negative: mutate Blood `deposit` to drop private `me.ops` increment.
            mut_code = low["blood_code"].replace(
                "me.ops = _wrapping_add_u32(me.ops, 1u32)",
                "me.ops = me.ops",
            )
            self.assertNotEqual(mut_code, low["blood_code"])
            ok_mut, diag_mut = verify_mut_method_sequences(
                crate_dir, "priv_wallet", "Wallet", mut_code,
                {s["name"]: s for s in ir["structs"]},
                {e["name"]: e for e in ir["enums"]},
                seqs,
                image=DEFAULT_SANDBOX_IMAGE,
            )
            self.assertFalse(ok_mut, "mutating private field `ops` must fail sequence verification")

    def test_submodule_private_struct_observer_and_restore(self) -> None:
        with TemporaryDirectory() as tmp:
            crate_dir = Path(tmp) / "sub_priv"
            mkdir(crate_dir / "src")
            (crate_dir / "Cargo.toml").write_text(
                '[package]\nname = "sub_priv"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            lib_txt = "pub mod inner;\n"
            inner_txt = (
                "pub struct SubCounter {\n"
                "    n: u32,\n"
                "}\n"
                "impl SubCounter {\n"
                "    pub fn new(n: u32) -> Self { SubCounter { n } }\n"
                "    pub fn inc(&mut self) -> u32 { self.n = self.n.wrapping_add(1); self.n }\n"
                "}\n"
            )
            (crate_dir / "src" / "lib.rs").write_text(lib_txt, encoding="utf-8")
            (crate_dir / "src" / "inner.rs").write_text(inner_txt, encoding="utf-8")
            res = evaluate_cargo_root(
                "sub_priv", crate_dir, image=DEFAULT_SANDBOX_IMAGE, use_cache=False,
            )
            by_name = {it["name"]: it for it in res["items"]}
            self.assertEqual(by_name["SubCounter.new"]["status"], "verified", by_name["SubCounter.new"])
            self.assertEqual(by_name["SubCounter.inc"]["status"], "verified", by_name["SubCounter.inc"])
            self.assertEqual((crate_dir / "src" / "lib.rs").read_text(encoding="utf-8"), lib_txt)
            self.assertEqual((crate_dir / "src" / "inner.rs").read_text(encoding="utf-8"), inner_txt)


if __name__ == "__main__":
    unittest.main()
