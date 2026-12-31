"""Differential tests for simple Rust generic functions, structs, enums, and impls."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.core import atomic, mkdir
from transfusion.port import DEFAULT_SANDBOX_IMAGE, PortCase, _verify_blood_package
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood


def _has_sandbox() -> bool:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True, timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


READY = _has_sandbox()


GENERIC_RS = r"""
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Pair {
    pub a: i32,
    pub b: i32,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Named {
    pub name: String,
    pub id: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Color {
    Red,
    Green,
    Blue,
}

pub fn identity<T>(x: T) -> T {
    x
}

pub fn first<T, U>(a: T, _b: U) -> T {
    a
}

pub fn second<T, U>(_a: T, b: U) -> U {
    b
}

pub fn choose<T>(cond: bool, a: T, b: T) -> T {
    if cond { a } else { b }
}

pub fn is_equal<T: PartialEq>(a: T, b: T) -> bool {
    a == b
}

pub fn pick_if_eq<T: Copy + PartialEq>(a: T, b: T, fallback: T) -> T {
    if a == b { a } else { fallback }
}

pub fn wrap_some<T>(x: T) -> Option<T> {
    Some(x)
}

pub fn unwrap_or_val<T>(opt: Option<T>, fallback: T) -> T {
    match opt {
        Some(v) => v,
        None => fallback,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Wrap<T> {
    pub value: T,
}

impl<T> Wrap<T> {
    pub fn new(value: T) -> Self {
        Wrap { value }
    }

    pub fn into_inner(self) -> T {
        self.value
    }

    pub fn replace(self, value: T) -> Self {
        Wrap { value }
    }

    pub fn swap<U>(self, value: U) -> Wrap<U> {
        Wrap { value }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Maybe<T> {
    Nothing,
    Just(T),
}

impl<T> Maybe<T> {
    pub fn unwrap_or(self, fallback: T) -> T {
        match self {
            Maybe::Just(v) => v,
            Maybe::Nothing => fallback,
        }
    }
}
"""

BLOCKED_RS = r"""
use std::fmt::Display;
use std::future::Future;

pub fn show_it<T: Display>(x: T) -> usize {
    let _ = x;
    1
}

pub fn take_into(s: impl Into<Vec<u8>>) -> usize {
    let _ = s;
    2
}

pub async fn async_id<T>(x: T) -> T {
    x
}

pub async fn async_plain(x: i32) -> i32 {
    x
}

pub fn apply_fn<F: Fn(i32) -> i32>(f: F, x: i32) -> i32 {
    f(x)
}

pub fn uses_closure(x: i32) -> i32 {
    let f = |v: i32| v + 1;
    f(x)
}

pub fn const_gen<const N: usize>(x: [u8; N]) -> usize {
    x.len()
}

pub struct Borrowed<'a> {
    pub text: &'a str,
}

impl<'a> Borrowed<'a> {
    pub fn len(&self) -> usize {
        self.text.len()
    }
}

pub fn ref_id<T>(x: &T) -> &T {
    x
}

pub fn partial_eq_other<T: PartialEq<i32>>(x: T) -> bool {
    x == 1
}

pub fn returns_future() -> impl Future<Output = i32> {
    async { 1 }
}

pub trait Custom {
    fn tag(&self) -> i32;
}

pub fn trait_method<T: Custom>(x: T) -> i32 {
    x.tag()
}
"""


def _run_rust_lines(src: str, main_body: str) -> list[str]:
    with TemporaryDirectory(prefix="tf-gen-rs-") as tmp:
        root = Path(tmp)
        (root / "driver.rs").write_text(
            f"#![allow(dead_code)]\n{src}\nfn main() {{\n{main_body}\n}}\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{root.resolve()}:/work", "-w", "/work",
                DEFAULT_SANDBOX_IMAGE, "sh", "-c",
                "rustc --edition 2021 -C overflow-checks=yes driver.rs -o driver && ./driver",
            ],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            raise AssertionError(f"Rust oracle failed: {proc.stdout}\n{proc.stderr}")
        return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip() != ""]


def _run_blood_check_and_test(blood_code: str, test_body: str) -> tuple[bool, str]:
    with TemporaryDirectory(prefix="tf-gen-bl-") as tmp:
        root = Path(tmp)
        atomic(root / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
        atomic(
            root / "port.blood",
            (blood_code + '\n\ntest "generic_rust_oracle" {\n' + test_body + "\n}\n").encode("utf-8"),
        )
        proc = subprocess.run(
            [
                "docker", "run", "--rm", "--network=none",
                "-v", f"{root.resolve()}:/work", "-w", "/work",
                DEFAULT_SANDBOX_IMAGE, "sh", "-c",
                "blood check && blood test",
            ],
            capture_output=True, text=True, timeout=60,
        )
        return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr).strip()


class RustGenericsTests(unittest.TestCase):
    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_simple_generic_functions_and_impls_match_rust_across_concrete_types(self):
        with TemporaryDirectory(prefix="tf-gen-src-") as tmp:
            src_path = Path(tmp) / "generics.rs"
            src_path.write_text(GENERIC_RS, encoding="utf-8")
            ir = extract_rust_ir(src_path)

        lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
        self.assertEqual(lowered["blocked"], [], lowered["blocked"])
        code = lowered["blood_code"]

        # Must emit genuinely generic Blood declarations (no monomorphization/retyping).
        self.assertIn("pub struct Wrap<T>", code)
        self.assertIn("pub enum Maybe<T>", code)
        self.assertIn("pub fn port_identity<T>(move x: T) -> T", code)
        self.assertIn("pub fn port_first<T, U>(move a: T, _b: U) -> T", code)
        self.assertIn("pub fn port_second<T, U>(_a: T, move b: U) -> U", code)
        self.assertIn("pub fn port_choose<T>(cond: bool, move a: T, move b: T) -> T", code)
        self.assertIn("pub fn port_is_equal<T: std.Eq>(a: T, b: T) -> bool", code)
        self.assertIn("pub fn port_pick_if_eq<T: Copy + std.Eq>(a: T, b: T, fallback: T) -> T", code)
        self.assertIn("pub fn port_wrap_some<T>(move x: T) -> Option<T>", code)
        self.assertIn("pub fn port_unwrap_or_val<T>(move opt: Option<T>, move fallback: T) -> T", code)
        self.assertIn("pub fn Wrap.new<T>(move value: T) -> Wrap<T>", code)
        self.assertIn("pub fn Wrap.into_inner<T>(move me: Wrap<T>) -> T", code)
        self.assertIn("pub fn Wrap.replace<T>(me: Wrap<T>, move value: T) -> Wrap<T>", code)
        self.assertIn("pub fn Wrap.swap<T, U>(me: Wrap<T>, move value: U) -> Wrap<U>", code)
        self.assertIn("pub fn Maybe.unwrap_or<T>(move me: Maybe<T>, move fallback: T) -> T", code)

        # Record outputs from the original generic Rust compiled with rustc.
        rust_out = _run_rust_lines(
            GENERIC_RS,
            "\n".join([
                'println!("{}", identity(42_i32));',
                'println!("{}", identity(999_u64));',
                'println!("{:?}", identity(true));',
                'println!("{:?}", identity(String::from("café")));',
                'println!("{}", identity(Pair { a: 3, b: 4 }).a);',
                'println!("{:?}", identity(Named { name: String::from("n"), id: 7 }).name);',
                'println!("{:?}", identity(Color::Green));',
                'println!("{}", first(10_i32, String::from("x")));',
                'println!("{:?}", second(10_i32, String::from("x")));',
                'println!("{:?}", first(true, 9_u8));',
                'println!("{}", second(true, 9_u8));',
                'println!("{}", choose(true, 1_i32, 2_i32));',
                'println!("{:?}", choose(false, String::from("a"), String::from("b")));',
                'println!("{:?}", choose(true, Color::Red, Color::Blue));',
                'println!("{:?}", is_equal(5_i32, 5_i32));',
                'println!("{:?}", is_equal(5_i32, 6_i32));',
                'println!("{:?}", is_equal(f64::NAN, f64::NAN));',
                'println!("{:?}", is_equal(-0.0_f64, 0.0_f64));',
                'println!("{:?}", is_equal(String::from("hi"), String::from("hi")));',
                'println!("{:?}", is_equal(Pair { a: 1, b: 2 }, Pair { a: 1, b: 3 }));',
                'println!("{:?}", is_equal(Color::Blue, Color::Blue));',
                'println!("{}", pick_if_eq(7_i32, 7_i32, 9_i32));',
                'println!("{}", pick_if_eq(7_i32, 8_i32, 9_i32));',
                'println!("{:?}", pick_if_eq(true, false, true));',
                'println!("{}", pick_if_eq(Pair { a: 2, b: 3 }, Pair { a: 2, b: 3 }, Pair { a: 0, b: 0 }).b);',
                'println!("{:?}", pick_if_eq(Color::Red, Color::Green, Color::Blue));',
                'println!("{:?}", wrap_some(11_i32));',
                'println!("{:?}", wrap_some(String::from("ok")));',
                'println!("{}", unwrap_or_val(Some(12_i32), 0_i32));',
                'println!("{}", unwrap_or_val(None, 99_i32));',
                'println!("{:?}", unwrap_or_val(Some(String::from("yes")), String::from("no")));',
                'println!("{:?}", unwrap_or_val(None, String::from("no")));',
                'println!("{}", Wrap::new(55_i32).into_inner());',
                'println!("{:?}", Wrap::new(String::from("wrapped")).into_inner());',
                'println!("{}", Wrap::new(Pair { a: 8, b: 9 }).into_inner().b);',
                'println!("{:?}", Wrap::new(Named { name: String::from("w"), id: 2 }).into_inner().name);',
                'println!("{}", Wrap::new(1_i32).replace(2_i32).into_inner());',
                'println!("{:?}", Wrap::new(1_i32).swap(String::from("swapped")).into_inner());',
                'println!("{}", Maybe::Just(3_i32).unwrap_or(0_i32));',
                'println!("{}", Maybe::Nothing.unwrap_or(4_i32));',
                'println!("{:?}", Maybe::Just(String::from("j")).unwrap_or(String::from("n")));',
                'println!("{:?}", Maybe::Nothing.unwrap_or(String::from("n")));',
                'println!("{:?}", Maybe::Just(Color::Green).unwrap_or(Color::Red));',
            ]),
        )
        self.assertEqual(rust_out[0], "42")
        self.assertEqual(rust_out[3], '"café"')
        self.assertEqual(rust_out[16], "false")  # NaN != NaN
        self.assertEqual(rust_out[17], "true")   # -0.0 == 0.0

        # Verify the exact lowered Blood generic code against those Rust oracle outputs.
        blood_assertions = "\n".join([
            f"    assert port_identity(move 42i32) == {rust_out[0]}i32",
            f"    assert port_identity(move 999u64) == {rust_out[1]}u64",
            f"    assert port_identity(move true) == {rust_out[2]}",
            f"    assert port_identity(move \"café\") == {rust_out[3]}",
            f"    assert port_identity(move Pair {{ a: 3i32, b: 4i32 }}).a == {rust_out[4]}i32",
            f"    assert port_identity(move Named {{ name: \"n\", id: 7u64 }}).name == {rust_out[5]}",
            "    assert port_identity(move Color.Green) == Color.Green",
            f"    assert port_first(move 10i32, \"x\") == {rust_out[7]}i32",
            f"    assert port_second(10i32, move \"x\") == {rust_out[8]}",
            f"    assert port_first(move true, 9u8) == {rust_out[9]}",
            f"    assert port_second(true, move 9u8) == {rust_out[10]}u8",
            f"    assert port_choose(true, move 1i32, move 2i32) == {rust_out[11]}i32",
            f"    assert port_choose(false, move \"a\", move \"b\") == {rust_out[12]}",
            "    assert port_choose(true, move Color.Red, move Color.Blue) == Color.Red",
            f"    assert port_is_equal(5i32, 5i32) == {rust_out[14]}",
            f"    assert port_is_equal(5i32, 6i32) == {rust_out[15]}",
            "    let nan: f64 = 0.0f64 / 0.0f64",
            f"    assert port_is_equal(nan, nan) == {rust_out[16]}",
            f"    assert port_is_equal(-0.0f64, 0.0f64) == {rust_out[17]}",
            f"    assert port_is_equal(\"hi\", \"hi\") == {rust_out[18]}",
            f"    assert port_is_equal(Pair {{ a: 1i32, b: 2i32 }}, Pair {{ a: 1i32, b: 3i32 }}) == {rust_out[19]}",
            f"    assert port_is_equal(Color.Blue, Color.Blue) == {rust_out[20]}",
            f"    assert port_pick_if_eq(7i32, 7i32, 9i32) == {rust_out[21]}i32",
            f"    assert port_pick_if_eq(7i32, 8i32, 9i32) == {rust_out[22]}i32",
            f"    assert port_pick_if_eq(true, false, true) == {rust_out[23]}",
            f"    assert port_pick_if_eq(Pair {{ a: 2i32, b: 3i32 }}, Pair {{ a: 2i32, b: 3i32 }}, Pair {{ a: 0i32, b: 0i32 }}).b == {rust_out[24]}i32",
            "    assert port_pick_if_eq(Color.Red, Color.Green, Color.Blue) == Color.Blue",
            "    assert match port_wrap_some(move 11i32) { .Some(v) => v == 11i32, .None => false, }",
            "    assert match port_wrap_some(move \"ok\") { .Some(v) => v == \"ok\", .None => false, }",
            "    let o1: Option<i32> = .Some(12i32)",
            "    let o2: Option<i32> = .None",
            f"    assert port_unwrap_or_val(move o1, move 0i32) == {rust_out[28]}i32",
            f"    assert port_unwrap_or_val(move o2, move 99i32) == {rust_out[29]}i32",
            "    let o3: Option<str> = .Some(\"yes\")",
            "    let o4: Option<str> = .None",
            f"    assert port_unwrap_or_val(move o3, move \"no\") == {rust_out[30]}",
            f"    assert port_unwrap_or_val(move o4, move \"no\") == {rust_out[31]}",
            "    let w1: Wrap<i32> = Wrap.new(move 55i32)",
            f"    assert Wrap.into_inner(move w1) == {rust_out[32]}i32",
            "    let w2: Wrap<str> = Wrap.new(move \"wrapped\")",
            f"    assert Wrap.into_inner(move w2) == {rust_out[33]}",
            "    let w3: Wrap<Pair> = Wrap.new(move Pair { a: 8i32, b: 9i32 })",
            f"    assert Wrap.into_inner(move w3).b == {rust_out[34]}i32",
            "    let w4: Wrap<Named> = Wrap.new(move Named { name: \"w\", id: 2u64 })",
            f"    assert Wrap.into_inner(move w4).name == {rust_out[35]}",
            "    let w5: Wrap<i32> = Wrap.new(move 1i32)",
            "    let w6: Wrap<i32> = Wrap.replace(w5, move 2i32)",
            f"    assert Wrap.into_inner(move w6) == {rust_out[36]}i32",
            "    let w7: Wrap<i32> = Wrap.new(move 1i32)",
            "    let w8: Wrap<str> = Wrap.swap(w7, move \"swapped\")",
            f"    assert Wrap.into_inner(move w8) == {rust_out[37]}",
            "    let m1: Maybe<i32> = Maybe.Just(3i32)",
            "    let m2: Maybe<i32> = Maybe.Nothing",
            f"    assert Maybe.unwrap_or(move m1, move 0i32) == {rust_out[38]}i32",
            f"    assert Maybe.unwrap_or(move m2, move 4i32) == {rust_out[39]}i32",
            "    let m3: Maybe<str> = Maybe.Just(\"j\")",
            "    let m4: Maybe<str> = Maybe.Nothing",
            f"    assert Maybe.unwrap_or(move m3, move \"n\") == {rust_out[40]}",
            f"    assert Maybe.unwrap_or(move m4, move \"n\") == {rust_out[41]}",
            "    let m5: Maybe<Color> = Maybe.Just(Color.Green)",
            "    assert Maybe.unwrap_or(move m5, move Color.Red) == Color.Green",
        ])
        ok, diag = _run_blood_check_and_test(code, blood_assertions)
        self.assertTrue(ok, f"Blood generic verification failed:\n{diag}\n\nCODE:\n{code}")

        # Negative test: _verify_blood_package with moved_params rejects a wrong generic function.
        with TemporaryDirectory(prefix="tf-gen-wrong-") as tmp:
            pkg = Path(tmp) / "pkg"
            mkdir(pkg)
            atomic(pkg / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
            atomic(pkg / "port.blood", b"pub fn port_choose<T>(cond: bool, move a: T, move b: T) -> T { if cond { b } else { a } }\n")
            ok_wrong, diag_wrong = _verify_blood_package(
                pkg, "port_choose", ["bool", "i32", "i32"], "i32",
                [PortCase(args=[True, 1, 2], expected=1)],
                moved_params=[False, True, True],
            )
            self.assertFalse(ok_wrong)
            self.assertTrue(diag_wrong)

    @unittest.skipUnless(READY, f"requires Docker {DEFAULT_SANDBOX_IMAGE}")
    def test_trait_heavy_async_closure_const_lifetime_and_ref_generics_blocked_with_reasons(self):
        with TemporaryDirectory(prefix="tf-gen-blocked-") as tmp:
            src_path = Path(tmp) / "blocked.rs"
            src_path.write_text(BLOCKED_RS, encoding="utf-8")
            ir = extract_rust_ir(src_path)

        lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
        reasons = {b["name"]: b["reason"] for b in lowered["blocked"]}

        self.assertIn("trait-bounded", reasons["show_it"])
        self.assertIn("Display", reasons["show_it"])
        self.assertIn("trait-bounded", reasons["take_into"])
        self.assertIn("Into", reasons["take_into"])
        self.assertIn("async", reasons["async_id"])
        self.assertIn("async", reasons["async_plain"])
        self.assertIn("closure-bounded", reasons["apply_fn"])
        self.assertIn("Fn", reasons["apply_fn"])
        self.assertIn("closure", reasons["uses_closure"])
        self.assertIn("const generic", reasons["const_gen"])
        self.assertIn("lifetime-parameterized", reasons["Borrowed.len"])
        self.assertIn("reference return", reasons["ref_id"])
        self.assertIn("trait-bounded", reasons["partial_eq_other"])
        self.assertIn("PartialEq", reasons["partial_eq_other"])
        self.assertIn("Future", reasons["returns_future"])
        self.assertIn("trait-bounded", reasons["trait_method"])
        self.assertIn("Custom", reasons["trait_method"])
