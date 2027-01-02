"""Unit and Docker round-trip tests for `transfusion.migrate_bridge`."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from transfusion.migrate_bridge import (
    SCALAR_MAP,
    UNIT_TYPES,
    AbiTypeDescriptor,
    SerializedBridgeSpec,
    blood_sig_matches,
    build_blood_codec_helpers,
    build_export_wrapper,
    build_mut_copyback_wrapper,
    build_rust_call_body,
    build_rust_codec_helpers,
    build_rust_extern_decl,
    build_serialized_bridge_spec,
    c_abi_param_info,
    c_abi_ret_info,
    explain_bridge_rejection,
    is_shared_ref_blocked,
    parse_rust_params,
    parse_rust_type,
)
from transfusion.port import DEFAULT_SANDBOX_IMAGE


SAMPLE_REGISTRY: dict[str, dict] = {
    "Point": {
        "kind": "struct",
        "fields": [
            {"name": "x", "ty": "i64"},
            {"name": "y", "ty": "i64"},
            {"name": "label", "ty": "String"},
        ],
    },
    "Shape": {
        "kind": "enum",
        "variants": [
            {"name": "Empty"},
            {"name": "Circle", "tuple_tys": ["f64"]},
            {
                "name": "Rect",
                "fields": [
                    {"name": "origin", "ty": "Point"},
                    {"name": "w", "ty": "u32"},
                    {"name": "h", "ty": "u32"},
                ],
            },
        ],
    },
    "MyErr": {
        "kind": "enum",
        "variants": [
            {"name": "NotFound"},
            {"name": "Msg", "tuple_tys": ["String"]},
        ],
    },
    "LoopA": {
        "kind": "struct",
        "fields": [{"name": "b", "ty": "LoopB"}],
    },
    "LoopB": {
        "kind": "struct",
        "fields": [{"name": "a", "ty": "LoopA"}],
    },
}


def _has_sandbox() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class BackwardCompatTests(unittest.TestCase):
    def test_constants_and_legacy_functions(self) -> None:
        self.assertIn("i64", SCALAR_MAP)
        self.assertIn("bool", SCALAR_MAP)
        self.assertIn("()", UNIT_TYPES)

        self.assertEqual(parse_rust_params("a: i64, mut b: &str"), [("a", "i64"), ("b", "&str")])
        self.assertIsNone(parse_rust_params("&self, a: i64"))
        self.assertEqual(c_abi_param_info("i32")["kind"], "scalar")
        self.assertEqual(c_abi_param_info("&str")["kind"], "str")
        self.assertEqual(c_abi_param_info("&[u8]")["kind"], "bytes")
        self.assertIsNone(c_abi_param_info("String"))
        self.assertEqual(c_abi_ret_info("()")["kind"], "unit")
        self.assertEqual(c_abi_ret_info("bool")["c_ty"], "u8")
        self.assertIsNone(c_abi_ret_info("Vec<u8>"))

        blood_code = "pub fn port_add(a: i64, b: i64) -> i64 {\n    a + b\n}\n"
        sig = blood_sig_matches(blood_code, "add", 2)
        self.assertEqual(sig, ("port_add", ["i64", "i64"], "i64"))

        params = [("a", c_abi_param_info("i64")), ("b", c_abi_param_info("i64"))]
        ret = c_abi_ret_info("i64")
        wrapper = build_export_wrapper("tf_blood_add", "port_add", params, ["i64", "i64"], ret, "i64")
        self.assertIn('@export("tf_blood_add")', wrapper)
        decl = build_rust_extern_decl("tf_blood_add", params, ret)
        self.assertIn("fn tf_blood_add(_p0: i64, _p1: i64) -> i64;", decl)
        body = build_rust_call_body("tf_blood_add", params, ret)
        self.assertIn("tfb_last_trap_code()", body)


class PositiveTypeAndBridgeTests(unittest.TestCase):
    def test_parse_all_supported_types(self) -> None:
        for scalar in ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize", "f32", "f64", "bool", "char"):
            d = parse_rust_type(scalar)
            self.assertIsInstance(d, AbiTypeDescriptor)
            self.assertEqual(d.kind, "scalar")

        self.assertEqual(parse_rust_type("String").kind, "string")
        self.assertEqual(parse_rust_type("std::string::String").kind, "string")
        self.assertEqual(parse_rust_type("&str").kind, "str")
        self.assertEqual(parse_rust_type("&'static str").kind, "str")
        self.assertEqual(parse_rust_type("&[u8]").kind, "bytes")
        self.assertEqual(parse_rust_type("&'static [u8]").kind, "bytes")

        v = parse_rust_type("std::vec::Vec<Point>", SAMPLE_REGISTRY)
        self.assertEqual(v.kind, "vec")
        self.assertEqual(v.args[0].kind, "struct")

        o = parse_rust_type("Option<Shape>", SAMPLE_REGISTRY)
        self.assertEqual(o.kind, "option")
        self.assertEqual(o.args[0].kind, "enum")

        r = parse_rust_type("core::result::Result<Vec<Option<String>>, MyErr>", SAMPLE_REGISTRY)
        self.assertEqual(r.kind, "result")
        self.assertEqual(r.args[0].kind, "vec")
        self.assertEqual(r.args[1].kind, "enum")

        m = parse_rust_type("&mut Point", SAMPLE_REGISTRY)
        self.assertEqual(m.kind, "mut_ref")
        self.assertTrue(m.is_mut)
        self.assertEqual(m.args[0].rust_ty, "Point")

    def test_methods_with_concrete_self_ty(self) -> None:
        spec_ref = build_serialized_bridge_spec(
            "tf_blood_point_label",
            "port_point_label",
            "&self, suffix: String",
            "String",
            registry=SAMPLE_REGISTRY,
            self_ty="Point",
        )
        self.assertIsNotNone(spec_ref)
        self.assertTrue(spec_ref.params[0].is_self)
        self.assertEqual(spec_ref.params[0].self_mode, "ref")
        self.assertFalse(spec_ref.has_copyback)
        self.assertTrue(spec_ref.uses_out_buffer)

        spec_mut = build_serialized_bridge_spec(
            "tf_blood_point_shift",
            "port_point_shift",
            "&mut self, dx: i64, dy: i64",
            "Self",
            registry=SAMPLE_REGISTRY,
            self_ty="Point",
        )
        self.assertIsInstance(spec_mut, SerializedBridgeSpec)
        self.assertTrue(spec_mut.has_copyback)
        self.assertEqual(spec_mut.ret_ty.rust_ty, "Point")
        w = build_mut_copyback_wrapper(spec_mut)
        self.assertIn('@export("tf_blood_point_shift")', w["blood_wrapper"])
        self.assertIn("tfb_last_trap_code()", w["rust_body"])
        trap_idx = w["rust_body"].index("tfb_last_trap_code()")
        assign_idx = w["rust_body"].index("*self =")
        self.assertLess(trap_idx, assign_idx, "trap check must run BEFORE &mut copy-back assignment")

        spec_val = build_serialized_bridge_spec(
            "tf_blood_point_consume",
            "port_point_consume",
            "self",
            "i64",
            registry=SAMPLE_REGISTRY,
            self_ty="Point",
        )
        self.assertIsNotNone(spec_val)
        self.assertEqual(spec_val.params[0].self_mode, "val")

    def test_disjoint_mut_copyback_and_codec_generation(self) -> None:
        spec = build_serialized_bridge_spec(
            "tf_blood_update_all",
            "port_update_all",
            "p: &mut Point, count: &mut i32, shape: Shape",
            "Result<Option<String>, MyErr>",
            registry=SAMPLE_REGISTRY,
        )
        self.assertIsNotNone(spec)
        self.assertEqual(len(spec.mut_params), 2)
        w = build_mut_copyback_wrapper(spec)
        # Must check trap code before copying back either mut param
        trap_idx = w["rust_body"].index("tfb_last_trap_code()")
        self.assertLess(trap_idx, w["rust_body"].index("*p ="))
        self.assertLess(trap_idx, w["rust_body"].index("*count ="))

        rust_codecs = build_rust_codec_helpers(list(spec.all_types))
        blood_codecs = build_blood_codec_helpers(list(spec.all_types))
        for sym in ("_tf_enc_Point", "_tf_dec_Point", "_tf_enc_Shape", "_tf_dec_Shape", "_tf_enc_MyErr", "_tf_dec_MyErr"):
            self.assertIn(sym, rust_codecs)
            self.assertIn(sym, blood_codecs)
        self.assertIn("Option", rust_codecs)
        self.assertIn("Result", rust_codecs)
        self.assertIn(".Some", blood_codecs)
        self.assertIn(".Ok", blood_codecs)

    def test_shared_str_bytes_with_scalar_return_no_out_buf(self) -> None:
        spec = build_serialized_bridge_spec(
            "tf_blood_hash",
            "port_hash",
            "s: &str, data: &[u8]",
            "u64",
        )
        self.assertIsNotNone(spec)
        self.assertFalse(spec.uses_out_buffer)
        w = build_mut_copyback_wrapper(spec)
        self.assertIn("-> u64;", w["rust_extern"])
        self.assertIn("tfb_last_trap_code()", w["rust_body"])


class NegativeSafetyBlockingTests(unittest.TestCase):
    def test_blocks_unpreservable_shared_refs_and_nested_refs(self) -> None:
        blocked_cases = [
            ("&i32", "shared_reference"),
            ("&String", "shared_reference"),
            ("&Vec<i32>", "shared_reference"),
            ("&Point", "shared_reference"),
            ("&[i32]", "shared_reference"),
            ("&[&str]", "nested_reference"),
            ("&[&Point]", "nested_reference"),
            ("Vec<&str>", "nested_reference"),
            ("Option<&Point>", "nested_reference"),
            ("Result<&str, String>", "nested_reference"),
            ("&mut &i32", "nested_reference"),
            ("&mut &mut i32", "nested_reference"),
            ("&mut str", "unsized_mut_ref"),
            ("&mut [u8]", "unsized_mut_ref"),
            ("&mut [i32]", "unsized_mut_ref"),
        ]
        for ty, expected_reason in blocked_cases:
            blocked, reason = is_shared_ref_blocked(ty, SAMPLE_REGISTRY)
            self.assertTrue(blocked, f"expected {ty} to be blocked")
            self.assertEqual(reason, expected_reason, f"wrong reason for {ty}: {reason}")
            self.assertIsNone(parse_rust_type(ty, SAMPLE_REGISTRY), f"parse_rust_type must reject {ty}")

    def test_blocks_raw_ptrs_dyn_impl_closures_lifetimes_generics(self) -> None:
        blocked_cases = [
            ("*const u8", "raw_pointer"),
            ("*mut i32", "raw_pointer"),
            ("dyn Display", "trait_object"),
            ("impl Iterator", "impl_trait"),
            ("fn(i32) -> i32", "closure_or_fn_ptr"),
            ("FnMut(i32) -> i32", "closure_or_fn_ptr"),
            ("&'a str", "explicit_lifetime"),
            ("&'a [u8]", "explicit_lifetime"),
            ("&'a mut Point", "explicit_lifetime"),
            ("T", "generic_param"),
            ("Vec<T>", "generic_param"),
            ("Self", "unresolved_self"),
            ("Box<i32>", "unsupported_container"),
            ("UnknownType", "unknown_type"),
        ]
        for ty, expected_reason in blocked_cases:
            blocked, reason = is_shared_ref_blocked(ty, SAMPLE_REGISTRY)
            self.assertTrue(blocked, f"expected {ty} to be blocked")
            self.assertEqual(reason, expected_reason, f"wrong reason for {ty}: {reason}")

    def test_blocks_aliasing_mut_params(self) -> None:
        self.assertEqual(
            explain_bridge_rejection("a: &mut i32, b: &mut i32", "()"),
            "potential_mut_aliasing",
        )
        self.assertEqual(
            explain_bridge_rejection("a: &mut Point, b: &mut Point", "()", registry=SAMPLE_REGISTRY),
            "potential_mut_aliasing",
        )
        self.assertEqual(
            explain_bridge_rejection("&mut self, other: &mut Point", "()", registry=SAMPLE_REGISTRY, self_ty="Point"),
            "potential_mut_aliasing",
        )
        self.assertIsNone(
            build_serialized_bridge_spec("tf_s", "p_s", "a: &mut i32, b: &mut i32", "()")
        )

    def test_blocks_unresolved_self_and_explicit_lifetime_self_and_borrowed_ret(self) -> None:
        self.assertEqual(explain_bridge_rejection("&self", "i64"), "unresolved_self")
        self.assertEqual(explain_bridge_rejection("&mut self", "Self", registry=SAMPLE_REGISTRY), "unresolved_self")
        self.assertEqual(explain_bridge_rejection("&'a self", "i64", registry=SAMPLE_REGISTRY, self_ty="Point"), "explicit_lifetime")
        self.assertEqual(explain_bridge_rejection("a: i64", "&str"), "borrowed_return")
        self.assertEqual(explain_bridge_rejection("a: i64", "&[u8]"), "borrowed_return")

    def test_blocks_recursive_struct_cycle(self) -> None:
        self.assertIsNone(parse_rust_type("LoopA", SAMPLE_REGISTRY))


@unittest.skipUnless(_has_sandbox(), f"Docker image {DEFAULT_SANDBOX_IMAGE} not available")
class RustCodecRoundTripDockerTests(unittest.TestCase):
    def test_generated_rust_codecs_and_mut_copyback_compile_and_roundtrip(self) -> None:
        types = [
            parse_rust_type("String"),
            parse_rust_type("Vec<i32>"),
            parse_rust_type("Vec<String>"),
            parse_rust_type("Point", SAMPLE_REGISTRY),
            parse_rust_type("Shape", SAMPLE_REGISTRY),
            parse_rust_type("Option<Point>", SAMPLE_REGISTRY),
            parse_rust_type("Result<Vec<i32>, MyErr>", SAMPLE_REGISTRY),
        ]
        codecs = build_rust_codec_helpers(types)
        spec = build_serialized_bridge_spec(
            "tf_blood_bump_point",
            "port_bump_point",
            "p: &mut Point, dx: i64",
            "i64",
            registry=SAMPLE_REGISTRY,
        )
        wrapper = build_mut_copyback_wrapper(spec)

        rust_src = f"""
#![allow(non_snake_case, dead_code, unused_variables, unused_assignments, unused_mut)]

#[derive(Debug, Clone, PartialEq)]
struct Point {{
    x: i64,
    y: i64,
    label: String,
}}

#[derive(Debug, Clone, PartialEq)]
enum Shape {{
    Empty,
    Circle(f64),
    Rect {{ origin: Point, w: u32, h: u32 }},
}}

#[derive(Debug, Clone, PartialEq)]
enum MyErr {{
    NotFound,
    Msg(String),
}}

{codecs}

static mut MOCK_TRAP: i32 = 0;
unsafe fn tfb_last_trap_code() -> i32 {{ MOCK_TRAP }}

unsafe fn tf_blood_bump_point(
    _p0_ptr: *const u8,
    _p0_len: usize,
    _p1: i64,
    _out_ptr: *mut u8,
    _out_cap: usize,
    _out_len_ptr: *mut u64,
    _out_len_cap: usize,
) -> i32 {{
    if _p1 == -999 {{
        MOCK_TRAP = 7;
        return 0;
    }}
    MOCK_TRAP = 0;
    let _src = std::slice::from_raw_parts(_p0_ptr, _p0_len);
    let mut _pos: usize = 0;
    let mut p = _tf_dec_Point(_src, &mut _pos);
    p.x += _p1;
    p.label.push_str("!");
    let mut _buf: Vec<u8> = Vec::new();
    _tf_enc_i64(&mut _buf, p.x);
    _tf_enc_Point(&mut _buf, &p);
    assert!(_out_len_cap >= 1);
    *_out_len_ptr = _buf.len() as u64;
    if _buf.len() > _out_cap {{
        return 1;
    }}
    std::ptr::copy_nonoverlapping(_buf.as_ptr(), _out_ptr, _buf.len());
    0
}}

fn call_bump(p: &mut Point, dx: i64) -> i64 {wrapper["rust_body"]}

fn main() {{
    // 1. String
    let mut b = Vec::new();
    let s = "hello blood 🦀".to_string();
    _tf_enc_str(&mut b, s.as_str());
    let mut pos = 0;
    assert_eq!(_tf_dec_String(&b, &mut pos), s);
    assert_eq!(pos, b.len());

    // 2. Vec<i32> & Vec<String>
    let mut b = Vec::new();
    let vi = vec![-5, 0, 42, i32::MAX, i32::MIN];
    _tf_enc_Vec_of_i32(&mut b, &vi);
    let mut pos = 0;
    assert_eq!(_tf_dec_Vec_of_i32(&b, &mut pos), vi);
    assert_eq!(pos, b.len());

    let mut b = Vec::new();
    let vs = vec!["a".to_string(), "".to_string(), "xyz".to_string()];
    _tf_enc_Vec_of_String(&mut b, &vs);
    let mut pos = 0;
    assert_eq!(_tf_dec_Vec_of_String(&b, &mut pos), vs);
    assert_eq!(pos, b.len());

    // 3. Struct Point
    let pt = Point {{ x: -10, y: 20, label: "origin".to_string() }};
    let mut b = Vec::new();
    _tf_enc_Point(&mut b, &pt);
    let mut pos = 0;
    assert_eq!(_tf_dec_Point(&b, &mut pos), pt);
    assert_eq!(pos, b.len());

    // 4. Enum Shape (unit, tuple, struct variants)
    for sh in [
        Shape::Empty,
        Shape::Circle(3.14159),
        Shape::Rect {{ origin: pt.clone(), w: 100, h: 200 }},
    ] {{
        let mut b = Vec::new();
        _tf_enc_Shape(&mut b, &sh);
        let mut pos = 0;
        assert_eq!(_tf_dec_Shape(&b, &mut pos), sh);
        assert_eq!(pos, b.len());
    }}

    // 5. Option<Point>
    for opt in [None, Some(pt.clone())] {{
        let mut b = Vec::new();
        _tf_enc_Option_of_Point(&mut b, &opt);
        let mut pos = 0;
        assert_eq!(_tf_dec_Option_of_Point(&b, &mut pos), opt);
        assert_eq!(pos, b.len());
    }}

    // 6. Result<Vec<i32>, MyErr>
    for res in [
        Ok(vec![1, 2, 3]),
        Err(MyErr::NotFound),
        Err(MyErr::Msg("oops".to_string())),
    ] {{
        let mut b = Vec::new();
        _tf_enc_Result_of_Vec_of_i32_and_MyErr(&mut b, &res);
        let mut pos = 0;
        assert_eq!(_tf_dec_Result_of_Vec_of_i32_and_MyErr(&b, &mut pos), res);
        assert_eq!(pos, b.len());
    }}

    // 7. &mut Point copy-back success
    let mut mp = Point {{ x: 10, y: 2, label: "ok".to_string() }};
    let ret = call_bump(&mut mp, 32);
    assert_eq!(ret, 42);
    assert_eq!(mp, Point {{ x: 42, y: 2, label: "ok!".to_string() }});

    // 8. &mut Point trap aborts BEFORE copy-back
    let mut tp = Point {{ x: 99, y: 1, label: "keep".to_string() }};
    let panicked = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {{
        call_bump(&mut tp, -999);
    }}));
    assert!(panicked.is_err());
    assert_eq!(tp, Point {{ x: 99, y: 1, label: "keep".to_string() }});

    println!("ROUNDTRIP_OK");
}}
"""
        with TemporaryDirectory(prefix="tf-bridge-rt-") as tmp:
            tdir = Path(tmp)
            (tdir / "rt.rs").write_text(rust_src, encoding="utf-8")
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-v", f"{tdir.resolve()}:/work:rw",
                    DEFAULT_SANDBOX_IMAGE, "sh", "-c",
                    "rustc --edition 2021 /work/rt.rs -o /work/rt && /work/rt",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
            self.assertEqual(proc.stdout.strip(), "ROUNDTRIP_OK")


if __name__ == "__main__":
    unittest.main()
