"""Source-to-AST checks for the Rust translation subset."""
from pathlib import Path
import ast
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from transfusion.core import Problem
from transfusion.translate_emit import emit
from transfusion.translate_rust import parse


class RustFrontend(unittest.TestCase):
    def one(self, source):
        fn, = parse(source, "lib.rs")
        self.assertFalse(fn.reason, fn.reason)
        return fn

    def assertBody(self, fn, expected):
        self.assertFalse(fn.reason, fn.reason)
        actual = ast.Module(fn.body, [])
        self.assertEqual(ast.dump(actual), ast.dump(ast.parse(expected)))

    def test_module_paths_private_helpers_and_tail_branches(self):
        functions = parse("""
            pub mod pricing {
                fn cut(x: i32) -> i32 { x / 3 }
                #[inline]
                pub fn net(price: i32, free: bool,) -> i32 {
                    if free { 0 }
                    else if price < 9 { return price; }
                    else { let off: i32 = cut(price); price - off }
                }
            }
            pub fn checkout(x: i32) -> i32 { pricing::net(x, false) }
        """, "src/lib.rs")
        self.assertEqual([f.name for f in functions], ["pricing__cut", "pricing__net", "checkout"])
        self.assertEqual([f.public for f in functions], [False, True, True])
        cut, net, checkout = functions
        self.assertEqual((net.origin, net.line), ("pricing::net", 5))
        self.assertEqual(net.params, [("price", "i32"), ("free", "bool")])
        self.assertBody(cut, "return x / 3")
        self.assertBody(net, """if free:
    return 0
elif price < 9:
    return price
else:
    off: i32 = pricing__cut(price)
    return price - off""")
        self.assertBody(checkout, "return pricing__net(x, False)")

    def test_shadowing_inside_and_outside_branch(self):
        fn = self.one("""fn tally(mut x: i32) -> i32 {
            let x_1 = x;
            if x < 0 { let x = -x; if x > 2 { return x; } }
            x += x_1;
            let x = x * 2;
            x
        }""")
        self.assertBody(fn, """x_1 = x
if x < 0:
    x_2 = -x
    if x_2 > 2:
        return x_2
x += x_1
x_3 = x * 2
return x_3""")

    def test_mutable_counters_and_range_endpoints(self):
        fn = self.one("""pub fn count(mut end: i32) -> i32 {
            while end > 100 { end /= 2; }
            let mut total = 0;
            for i in 1..=end {
                if i & 1 == 0 { continue; }
                if total > 100 { break; }
                total += i;
            }
            total
        }""")
        self.assertBody(fn, """while end > 100:
    end /= 2
total = 0
for i in range_inclusive(1, end):
    if i & 1 == 0:
        continue
    if total > 100:
        break
    total += i
return total""")

    def test_byte_slices_and_explicit_casts(self):
        fn = self.one("""pub fn checksum<'a>(data: &'a [u8]) -> u64 {
            if data.is_empty() { return 0; }
            let mut sum: u64 = 0;
            for i in 0..data.len() { sum += data[i] as u64; }
            sum
        }""")
        self.assertEqual(fn.params, [("data", "bytes")])
        self.assertEqual(fn.result, "u64")
        self.assertBody(fn, """if len(data) == 0:
    return 0
sum: u64 = 0
for i in range(0, len(data)):
    sum += u64(data[i])
return sum""")
        for pattern, source, read in (("&b", "data", "b"), ("b", "data.iter()", "*b"),
                                      ("b", "data.iter().copied()", "b")):
            with self.subTest(source=source):
                fn = self.one(f"""fn add(data: &[u8]) -> i32 {{
                    let mut n = 0;
                    for {pattern} in {source} {{ n += i32::from({read}); }}
                    n
                }}""")
                self.assertBody(fn, "n = 0\nfor b in data:\n    n += i32(b)\nreturn n")

    def test_byte_iterator_mapping_and_explicit_widening(self):
        for source in ("xs.iter().map(|&n| n as u32).sum()",
                       "xs.into_iter().map(|n| u32::from(*n)).sum::<u32>()",
                       "xs.iter().copied().map(u32::from).sum()",
                       "xs.iter().cloned().map(|n| { n as u32 }).sum()"):
            with self.subTest(source=source):
                fn = self.one(f"pub fn weight(xs: &[u8]) -> u32 {{ {source} }}")
                self.assertBody(fn, """total_1: u32 = 0
for item_1 in xs:
    total_1 += u32(item_1)
return total_1""")
                code = emit(fn, {}, {"weight": "weight"}, "rust")
                self.assertIn("let v_total_1: u32 = 0u32", code)
                self.assertEqual(code.count("for byte in v_xs"), 1)
                self.assertIn("(v_item_1).to_u32()", code)

    def test_iter_filters_apply_in_order_in_one_loop(self):
        fn = self.one(r"""pub fn accepted(xs: &[u8]) -> usize {
            xs.iter()
              .filter(|x| **x != b'\n')
              .copied()
              .filter(|n| *n > 2u8)
              .count() as usize
        }""")
        self.assertBody(fn, """total_1: u64 = 0
for item_1 in xs:
    if not item_1 != 10: continue
    if not item_1 > 2: continue
    total_1 += 1
return u64(total_1)""")
        code = emit(fn, {}, {"accepted": "accepted"}, "rust")
        self.assertEqual(code.count("for byte in v_xs"), 1)
        self.assertEqual(code.count("continue"), 2)
        self.assertLess(code.index("!= 10i32"), code.index("> 2i32"))
        self.assertLess(code.index("> 2i32"), code.index("+ 1u64"))
        count = self.one("fn count(xs: &[u8]) -> usize { xs.iter().count() }")
        self.assertBody(count, "return len(xs)")

    def test_byte_masks_and_ascii_ranges(self):
        fn = self.one(r"""fn letters(data: &[u8]) -> usize {
            data.iter().filter(|&&b| b & 0x80u8 == 0).filter(|&&b|
                match b { b'a'..=b'z' | b'A'..=b'Z' => true, _ => false }
            ).count()
        }""")
        code = emit(fn, {}, {"letters": "letters"}, "rust")
        self.assertEqual(code.count("for byte in v_data"), 1)
        for text in ("& 128i32", ">= 97i32", "<= 122i32", ">= 65i32", "<= 90i32"):
            self.assertIn(text, code)

    def test_fold_preserves_initial_value_captures_and_shadowing(self):
        fn = self.one("""fn cost(data: &[u8], total_1: i64, item_1: i64) -> i64 {
            let base = data.iter().filter(|&&b| b > 0).map(|&b| i64::from(b) + total_1).sum();
            data.iter().fold(base, |total_1, &b| total_1 + b as i64 + item_1)
        }""")
        code = emit(fn, {}, {"cost": "cost"}, "rust")
        self.assertIn("let v_total_3: i64 = v_base", code)
        self.assertIn("(v_item_2).to_i64() + v_total_1", code)
        self.assertIn("(v_total_3 + (v_item_3).to_i64()) + v_item_1", code)
        self.assertEqual(code.count("for byte"), 2)
        fn = self.one("""fn total(xs: &[u8]) -> u64 {
            xs.iter().fold(0, |acc, n| acc + *n as u64)
        }""")
        self.assertIn("let v_total_1: u64 = 0u64", emit(fn, {}, {"total": "total"}, "rust"))

    def test_boolean_reductions_stop_early_and_preserve_empty_result(self):
        for method, initial in (("any", "false"), ("all", "true")):
            fn = self.one(f"""fn check(data: &[u8], skip: bool) -> bool {{
                if skip {{ return false; }}
                data.iter().{method}(|&b| b == b' ')
            }}""")
            code = emit(fn, {}, {"check": "check"}, "rust")
            self.assertLess(code.index("return false"), code.index(f"bool = {initial}"))
            self.assertIn("!(v_item_1 == 32i32)" if method == "all" else "if (v_item_1 == 32i32)", code)
            self.assertIn("break", code)
            self.assertIn("return v_total_1", code)

    def test_unsupported_byte_pipelines_are_refused_locally(self):
        for expr in ("xs.iter().map(|n| n as u32).sum()",
                     "xs.iter().map(|&n| (n + 1) as u32).sum()",
                     "xs.iter().map(|&n| !n as u32).sum()",
                     "xs.iter().map(|&n| n as u32).sum::<u64>()",
                     "xs.iter().copied().sum()",
                     "xs.iter().copied().copied().count()",
                     "xs.iter().filter(|b| *b == 2).count()",
                     "xs.iter().filter(|&&b| b == 256u8).count()",
                     "xs.iter().fold(0u32, |s, &n| { s += n as u32; s })",
                     "false && xs.iter().any(|&n| n == 0)",
                     "xs.iter().map(|&x| x as u32).collect()",
                     "let n = xs.iter().map(|&x| x as u32).sum(); n + x"):
            with self.subTest(expr=expr):
                bad, ok = parse(f"""fn bad(xs: &[u8]) -> u32 {{ {expr} }}
                                    fn ok() -> u32 {{ 12 }}""", "lib.rs")
                self.assertTrue(bad.reason)
                self.assertEqual(bad.body, [])
                self.assertBody(ok, "return 12")

    def test_typed_literals_boolean_and_conditional_initializers(self):
        fn = self.one("""fn weight(x: i32, active: bool) -> f64 {
            let k = if !active || x < 0 { 0.25 } else { 1.0 };
            (x.abs().max(1) as f64) * k
        }""")
        self.assertBody(fn, "k = 0.25 if not active or x < 0 else 1.0\nreturn f64(max(abs(x), 1)) * k")
        mask = self.one("fn mask(x: u32) -> u32 { !x & 0xff_00u32 }")
        expr = mask.body[0].value
        self.assertIsInstance(expr.left.op, ast.Not)
        self.assertEqual((expr.right.kind, expr.right.value), ("u32", 0xff00))

    def test_unsuffixed_and_fixed_width_accumulators(self):
        fn = self.one("""fn count(data: &[u8]) -> usize {
            let mut count = 0;
            for &b in data { if b == 0 { count += 1; } }
            count
        }""")
        self.assertEqual(fn.result, "u64")
        self.assertIsNone(fn.body[0].value.kind)  # Inferred by the emitter from the return.
        fixed = self.one("fn fixed() -> u64 { let n = 2u32; n as u64 }")
        self.assertEqual(fixed.body[0].value.kind, "u32")

    def test_match_month_lengths_and_boolean_exhaustiveness(self):
        fn = self.one("""pub fn days(month: u32, leap: bool) -> u32 {
            match month {
                2 => match leap { true => 29, false => 28 },
                4 | 6 | 9 | 11 => { 30 }
                1..=12 => 31,
                _ => 0,
            }
        }""")
        self.assertBody(fn, """return ((29 if leap == True else 28) if month == 2 else
            30 if month == 4 or month == 6 or month == 9 or month == 11 else
            31 if month >= 1 and month <= 12 else 0)""")
        code = emit(fn, {}, {"days": "days"}, "rust")
        self.assertIn("v_month <= 12u32", code)
        self.assertIn("v_leap == true", code)

    def test_match_computed_subject_is_evaluated_once_in_place(self):
        rank, bucket = parse("""
            pub fn rank(x: i32, __1: i32) -> i32 {
                if x == 0 { return __1; }
                let n = match bucket(x) {
                    ..0 => 1, 0..5 | 8..=10 => 2, 20.. => 3, _ => 4
                };
                n + 1
            }
            fn bucket(x: i32) -> i32 { 100 / x }
        """, "lib.rs")
        self.assertBody(rank, """if x == 0:
    return __1
__2 = bucket(x)
n = (1 if __2 < 0 else 2 if (__2 >= 0 and __2 < 5) or (__2 >= 8 and __2 <= 10)
     else 3 if __2 >= 20 else 4)
return n + 1""")
        code = emit(rank, {"bucket": bucket}, {"rank": "rank", "bucket": "bucket"}, "rust")
        self.assertEqual(code.count("bucket("), 1)
        self.assertLess(code.index("return v___1"), code.index("bucket("))

    def test_match_byte_categories_and_forward_constants(self):
        count, other = parse("""
            pub mod ascii {
                pub fn count(data: &[u8]) -> u32 {
                    let mut n = 0;
                    for &b in data {
                        n += match b { ZERO..=NINE | super::SPACE => POINTS, _ => 0 };
                    }
                    n
                }
                const ZERO: u8 = 48;
                pub const NINE: u8 = 0x39u8;
                pub const POINTS: u32 = 2;
            }
            const SPACE: u8 = 32;
            const POINTS: u32 = 17;
            pub const fn other() -> u32 { POINTS + ascii::POINTS }
        """, "lib.rs")
        self.assertFalse(count.reason)
        self.assertFalse(other.reason)
        code = emit(count, {}, {count.name: "count"}, "rust")
        for expected in (">= 48i32", "<= 57i32", "== 32i32", "2u32"):
            self.assertIn(expected, code)
        self.assertEqual(other.body[0].value.left.value, 17)
        self.assertEqual(other.body[0].value.left.kind, "u32")
        self.assertEqual(other.body[0].value.right.value, 2)

    def test_match_signed_boundaries_and_byte_reads(self):
        fn = self.one("""pub fn category(data: &[u8]) -> i32 {
            match data[0] { 0x00u8 => 0, 0x80..=0xff => 2, _ => 1 }
        }""")
        self.assertEqual(sum(isinstance(n, ast.Subscript) for n in ast.walk(ast.Module(fn.body, []))), 1)
        signed = self.one("""pub fn sign(x: i32) -> i32 {
            match x { -2147483648..=-1 => NEGATIVE, 0 => 0, _ => 1 }
        }
        const NEGATIVE: i32 = -1;""")
        code = emit(signed, {}, {signed.name: "sign"}, "rust")
        self.assertIn("std.i32.MIN", code)
        self.assertIn("v_x <= -1i32", code)

    def test_match_narrow_arithmetic_and_typed_helpers(self):
        for subject in ("!data[0]", "data[0] << 1", "data[0] + 1"):
            with self.subTest(subject=subject):
                bad, = parse(f"""fn bad(data: &[u8]) -> bool {{
                    match {subject} {{ 0 => false, _ => true }}
                }}""", "lib.rs")
                self.assertIn("widen", bad.reason)
        classify, size = parse("""
            const EMPTY: usize = 0;
            fn classify(data: &[u8]) -> bool {
                match size(data) { EMPTY => false, _ => true }
            }
            fn size(data: &[u8]) -> usize { data.len() }
        """, "lib.rs")
        self.assertFalse(classify.reason)
        code = emit(classify, {"size": size}, {"classify": "classify", "size": "size"}, "rust")
        self.assertIn("== 0u64", code)

    def test_match_refuses_unsupported_patterns_and_effects_locally(self):
        for arm in ("value => 0, _ => 1", "0 if x < 0 => 1, _ => 2", "1 | _ => 1",
                    "1 => 1", "_ => 0, 1 => 1", "0 => { x = 4; x }, _ => 2",
                    "0 => { report!(); 1 }, _ => 2", "1 + 2 => 1, _ => 0",
                    "1..1 => 1, _ => 0", "4..=2 => 1, _ => 0", "1.0 => 1, _ => 0",
                    "true => 1, _ => 0", "1u32 => 1, _ => 0", "2147483648 => 1, _ => 0"):
            with self.subTest(arm=arm):
                bad, good = parse(f"""fn bad(mut x:i32)->i32 {{ match x {{ {arm} }} }}
                    fn ok() -> i32 {{ 7 }}""", "lib.rs")
                self.assertTrue(bad.reason)
                self.assertEqual(bad.body, [])
                self.assertBody(good, "return 7")
        for expr in ("match f { 1 => true, _ => false }", "match b { true => false }",
                     "match b { false..=true => true, _ => false }",
                     "b && match data[0] { 1 => true, _ => false }",
                     "match data[0] { 256 => true, _ => false }"):
            with self.subTest(expr=expr):
                bad, = parse(f"fn bad(f:f64,b:bool,data:&[u8])->bool {{ {expr} }}", "lib.rs")
                self.assertTrue(bad.reason)

    def test_ambiguous_or_computed_constants_stay_unresolved(self):
        for declaration in ("#[cfg(test)] const K: i32 = 4;", "const K: i32 = 1 + 3;",
                            "const K: i32 = 4; const K: i32 = 5;", "const K: u32 = -1;",
                            "const K: i32 = generate!();", "const K: i32 = 1u32;"):
            with self.subTest(declaration=declaration):
                value, pattern, good = parse(declaration + """
                    fn value() -> i32 { K }
                    fn pattern(x:i32) -> bool { match x { K => true, _ => false } }
                    fn good() -> i32 { 1 }
                """, "lib.rs")
                self.assertTrue(value.reason)
                self.assertTrue(pattern.reason)
                self.assertBody(good, "return 1")

    def test_narrow_results_are_only_widened_when_proven_safe(self):
        for kind, lower, upper in (("i8", -128, 127), ("i16", -32768, 32767),
                                   ("u8", 0, 255), ("u16", 0, 65535)):
            with self.subTest(kind=kind):
                fn = self.one(f"""pub fn limits(x: f64) -> {kind} {{
                    if x < 0.0 {{ return {lower}; }}
                    if x == 0.0 {{ 0 }} else {{ {upper} }}
                }}""")
                self.assertEqual(fn.result, kind[0] + "32")
                typed = self.one(f"fn cap() -> {kind} {{ {upper}_{kind} }}")
                self.assertEqual(typed.body[0].value.value, upper)
                for invalid in (str(lower - 1), str(upper + 1), f"x as {kind}", "1 + 2",
                                f"(1{kind} + 2{kind})", "1u32"):
                    bad, = parse(f"fn bad(x: i32) -> {kind} {{ {invalid} }}", "lib.rs")
                    self.assertTrue(bad.reason, invalid)
        byte = self.one("fn first(data: &[u8]) -> u8 { data[0] }")
        self.assertEqual(byte.result, "u32")
        self.assertBody(byte, "return data[0]")

    def test_narrow_helpers_require_widening_before_arithmetic(self):
        first, safe, unsafe = parse("""
            fn first(data: &[u8]) -> u8 { data[0] }
            fn more(data: &[u8]) -> u32 { (first(data) as u32) + 1 }
            fn mask(data: &[u8]) -> u32 { (!first(data)) as u32 }
        """, "lib.rs")
        self.assertEqual(first.result, "u32")
        self.assertBody(safe, "return u32(first(data)) + 1")
        self.assertIn("widen", unsafe.reason)

    def test_deep_function_does_not_hide_next_function(self):
        deep = "(" * 2000 + "x" + ")" * 2000
        bad, good = parse(f"fn deep(x:i32)->i32{{{deep}}} fn ok()->i32{{12}}", "lib.rs")
        self.assertIn("deep", bad.reason)
        self.assertBody(good, "return 12")

    def test_methods_and_casts_stay_distinct_from_named_helpers(self):
        fn = self.one("""fn report(data: &[u8]) -> i32 {
            len(data) + data.len() as i32 + std::cmp::max(1, 2)
        }""")
        expr = fn.body[0].value
        self.assertFalse(getattr(expr.left.left.func, "builtin", False))
        self.assertTrue(expr.left.right.func.builtin)
        self.assertTrue(expr.left.right.args[0].func.builtin)
        self.assertTrue(expr.right.func.builtin)

    def test_isolated_refusals_and_balanced_lexical_groups(self):
        functions = parse('''
            /* fn ghost() { /* nested */ } */
            const TEXT: &str = r#"fn invisible() { }"#;
            macro_rules! demo { () => { fn generated() { } } }
            extern "C" { fn imported(x: i32) -> i32; }
            fn generic<T>(x: T) -> T { x }
            fn edit(buf: &mut [u8]) -> i32 { 1 }
            #[cfg(feature = "optional")]
            fn conditional() -> i32 { 1 }
            impl Thing { fn member(&self) -> i32 { 2 } }
            fn side_effect(x: i32) -> i32 { println!("}"); x }
            pub fn visible() -> i32 { 3 }
        ''', "src/lib.rs")
        self.assertEqual([f.name for f in functions],
                         ["imported", "generic", "edit", "conditional", "Thing__member",
                          "side_effect", "visible"])
        for fn in functions[:-1]:
            self.assertTrue(fn.reason, fn.name)
            self.assertEqual(fn.body, [])
        self.assertBody(functions[-1], "return 3")

    def test_structs_and_enums_are_recorded_instead_of_silently_dropped(self):
        skipped = []
        functions = parse("""pub struct Point { x: i32, y: i32 }
enum Mode { Fast, Slow }
#[derive(Debug)]
struct Tag(u32);
pub mod inner {
    pub struct Pair(i32, i32);
    enum Unit;
    pub fn keep(x: i32) -> i32 { x + 1 }
}
fn call(p: Point) -> i32 { 0 }
""", "lib.rs", skipped=skipped)
        self.assertEqual([
            (item["kind"], item["name"], item["line"], item["reason"]) for item in skipped
        ], [
            ("struct", "Point", 1, "unsupported Rust struct"),
            ("enum", "Mode", 2, "unsupported Rust enum"),
            ("struct", "Tag", 4, "unsupported Rust attribute #[derive]"),
            ("struct", "inner::Pair", 6, "unsupported Rust struct"),
            ("enum", "inner::Unit", 7, "unsupported Rust enum"),
        ])
        self.assertEqual([(f.name, bool(f.reason)) for f in functions],
                         [("inner__keep", False), ("call", True)])
        self.assertIn("Point", functions[1].reason)
        plain = parse("pub struct Point { x: i32 }\nfn ok() -> i32 { 1 }", "lib.rs")
        self.assertEqual([f.name for f in plain], ["ok"])

    def test_assert_macros_become_blood_assertions(self):
        fn = self.one("""pub fn limits(x: i32, y: i32, flag: bool) -> i32 {
            assert!(x > 0, "x must be positive");
            assert!(x > 0,);
            assert_eq!(x, y + 1);
            assert_ne!(flag, false, "flag");
            debug_assert!(flag || x < 100);
            debug_assert_eq!(x, x);
            debug_assert_ne!(x, 0);
            x
        }""")
        self.assertBody(fn, """assert x > 0
assert x > 0
assert x == y + 1
assert flag != False
assert flag or x < 100
assert x == x
assert x != 0
return x""")
        code = emit(fn, {}, {"limits": "limits"}, "rust")
        self.assertIn("assert((v_x > 0i32)) // x must be positive", code)
        self.assertIn("assert((v_flag != false)) // flag", code)
        self.assertEqual(code.count("assert("), 7)
        self.assertNotIn("@export", code)

    def test_trap_macros_become_trapping_blood_statements_and_expressions(self):
        for macro, message in (("panic", '!("stop")'), ("todo", "!()"),
                               ("unreachable", '!("stop")'), ("unimplemented", "!()")):
            with self.subTest(macro=macro):
                stated = self.one(f"""fn f(x: i32) -> i32 {{
                    if x < 0 {{ {macro}{message}; }}
                    x
                }}""")
                self.assertBody(stated, "if x < 0:\n    assert False\nreturn x")
                code = emit(stated, {}, {"f": "f"}, "rust")
                self.assertIn("assert(false)", code)
                if '"stop"' in message:
                    self.assertIn("assert(false) // stop", code)
                tail = self.one(f"""fn g(x: i32) -> i32 {{
                    if x < 0 {{ {macro}{message} }} else {{ x }}
                }}""")
                self.assertBody(tail, """if x < 0:
    return __trap()
else:
    return x""")
                tail_code = emit(tail, {}, {"g": "g"}, "rust")
                self.assertIn("assert(false)", tail_code)
                self.assertIn("return (if true", tail_code)
        only = self.one('fn halt() -> i32 { panic!("stop"); }')
        self.assertEqual(emit(only, {}, {"halt": "halt"}, "rust").count("assert(false) // stop"), 1)
        both = self.one('fn pick(x: bool) -> bool { if x { todo!() } else { unimplemented!() } }')
        self.assertEqual(emit(both, {}, {"pick": "pick"}, "rust").count("assert(false)"), 2)

    def test_matches_macro_uses_scalar_patterns_and_single_evaluation(self):
        kinds, many, ranges, any, byte, flag = parse("""
            const LIMIT: i32 = 5;
            fn kinds(x: i32) -> bool { matches!(x, 1 | 2 | 3..=LIMIT) }
            fn many(x: i32) -> bool { matches!(x, ..=0 | 20..) }
            fn ranges(x: i32) -> bool { matches!(x, 0..5 | -3..=-1 | 9) }
            fn any(x: i32) -> bool { matches!(x, _ | 7) }
            fn byte(xs: &[u8]) -> bool { matches!(xs[0], b'a'..=b'z' | b'0'..=b'9') }
            fn flag(b: bool) -> bool { matches!(b, true) }
        """, "lib.rs")
        for fn in (kinds, many, ranges, any, byte, flag):
            self.assertFalse(fn.reason, fn.reason)
        self.assertBody(kinds, "return x == 1 or x == 2 or (x >= 3 and x <= 5)")
        self.assertBody(many, "return x <= 0 or x >= 20")
        self.assertBody(any, "return True")
        self.assertBody(flag, "return b == True")
        ranges_code = emit(ranges, {}, {"ranges": "ranges"}, "rust")
        for text in ("v_x >= 0i32", "v_x < 5i32", "v_x >= -3i32", "v_x <= -1i32", "v_x == 9i32"):
            self.assertIn(text, ranges_code)
        byte_code = emit(byte, {}, {"byte": "byte"}, "rust")
        for text in (">= 97i32", "<= 122i32", ">= 48i32", "<= 57i32"):
            self.assertIn(text, byte_code)
        computed, bucket = parse("""
            fn computed(x: i32) -> bool { matches!(bucket(x), 1 | 2..=4) }
            fn bucket(x: i32) -> i32 { 100 / x }
        """, "lib.rs")
        self.assertFalse(computed.reason, computed.reason)
        code = emit(computed, {"bucket": bucket}, {"computed": "computed", "bucket": "bucket"}, "rust")
        self.assertEqual(code.count("bucket("), 1)
        self.assertIn("let v___", code)
        self.assertIn(">= 2i32", code)
        self.assertIn("<= 4i32", code)
        path = self.one("fn path(x: i32) -> bool { std::matches!(x, 1) }")
        self.assertBody(path, "return x == 1")
        asserted = self.one("""fn checked(x: i32) -> i32 {
            assert!(matches!(x + 1, 2..=4), "range");
            assert_eq!(matches!(x + 1, 1 | 2), x <= 2);
            x
        }""")
        self.assertFalse(asserted.reason, asserted.reason)
        checked = emit(asserted, {}, {"checked": "checked"}, "rust")
        self.assertEqual(checked.count("(v_x + 1i32)"), 2)
        self.assertEqual(checked.count("assert("), 2)
        self.assertEqual(checked.count("let v___"), 2)
        self.assertIn(') // range', checked)
        self.assertIn("== 1i32", checked)
        self.assertIn("== 2i32", checked)
        self.assertIn("v_x <= 2i32", checked)

    def test_dbg_macro_returns_the_value_and_allows_statement_use(self):
        fn = self.one("""fn shout(x: i32) -> i32 {
            dbg!(x + 1);
            let y = dbg!(x * 2);
            dbg!(y,)
        }""")
        self.assertBody(fn, """dbg(x + 1)
y = dbg(x * 2)
return dbg(y)""")
        code = emit(fn, {}, {"shout": "shout"}, "rust")
        self.assertEqual(code.count("dbg("), 3)
        self.assertIn("let v_y: i32 = dbg((v_x * 2i32))", code)
        self.assertIn("return dbg(v_y)", code)
        inferred = self.one("fn wide(x: u64) -> u64 { dbg!(x + 1) }")
        wide = emit(inferred, {}, {"wide": "wide"}, "rust")
        self.assertIn("dbg((v_x + 1u64))", wide)
        path = self.one("fn path(x: i32) -> i32 { core::dbg!(x) }")
        self.assertIn("return dbg(v_x)", emit(path, {}, {"path": "path"}, "rust"))

    def test_macros_work_in_loops_branches_and_with_other_delimiters(self):
        fn = self.one("""fn scan(limit: i32) -> i32 {
            let mut i: i32 = 0;
            while i < limit {
                debug_assert!(i < 10, "bound");
                if i == 3 { dbg!{i}; }
                assert_ne!(i, 99);
                i = i + 1;
            }
            if limit < 0 { panic!["negative"]; }
            if matches!{i, 0 | 2..=5} { assert!{i % 2 == 0}; }
            i
        }""")
        self.assertFalse(fn.reason, fn.reason)
        code = emit(fn, {}, {"scan": "scan"}, "rust")
        self.assertIn("while (v_i < v_limit)", code)
        self.assertIn('assert((v_i < 10i32)) // bound', code)
        self.assertIn("if (v_i == 3i32)", code)
        self.assertIn("dbg(v_i)", code)
        self.assertIn("assert((v_i != 99i32))", code)
        self.assertIn('assert(false) // negative', code)
        self.assertIn("if ((v_i == 0i32) || ((v_i >= 2i32) && (v_i <= 5i32)))", code)
        self.assertIn("assert(((v_i % 2i32) == 0i32))", code)
        self.assertEqual(code.count("assert("), 4)
        self.assertIn("return v_i", code)

    def test_macro_refusals_are_local_and_descriptive(self):
        bad_bodies = (
            'println!("{}", x); x',
            'report!(); x',
            'vec![1]; x',
            'let y = assert!(x > 0); x',
            'assert!(x > 0, "x={}", x); x',
            'assert!(x > 0, 1); x',
            'assert!(x > 0, "ok" x); x',
            'assert! x > 0; x',
            'let y = assert_eq!(x, x); x',
            'panic!("bad {}", x)',
            'panic!(1)',
            'panic!("x", x)',
            'todo!("todo", x)',
            'dbg!()',
            'dbg!(x, x)',
            'dbg!(x, x,)',
            'matches!(x)',
            'matches!(x, 1, 2)',
            'matches!(y, 1)',
            'x > 0 && matches!(x + 1, 2..=4)',
            'matches!(x, 4..2)',
        )
        for body in bad_bodies:
            with self.subTest(body=body):
                bad, good = parse(f"""fn bad(x: i32) -> i32 {{ {body} }}
                    fn good() -> i32 {{ 7 }}""", "lib.rs")
                self.assertTrue(bad.reason, body)
                self.assertEqual(bad.body, [])
                self.assertBody(good, "return 7")
        for body in ("matches!(f, 1)", "matches!(b, 1)"):
            with self.subTest(body=body):
                bad, = parse(f"fn bad(f: f64, b: bool) -> bool {{ {body} }}", "lib.rs")
                self.assertTrue(bad.reason, body)
        for macro in ("println", "vec", "write", "foo::bar"):
            bad, = parse(f'fn bad(x: i32) -> i32 {{ {macro}!(x); x }}', "lib.rs")
            self.assertIn(f"unsupported Rust macro {macro}!", bad.reason)

    def test_reject_invalid_bindings_and_unsupported_operations(self):
        for body in ("let n = x; n += 2; n", "if x > 0 { let n = x; } n",
                     "break; x", "x.wrapping_add(2)", "let value = x; value(x)",
                     "x as bool", "let n = x; n; x"):
            with self.subTest(body=body):
                fn, = parse(f"fn bad(x: i32) -> i32 {{ {body} }}", "lib.rs")
                self.assertTrue(fn.reason)
        for source in ("fn broken() -> i32 { 1", "fn 5(x: i32) -> i32 { x }", "mod stray { ]"):
            with self.subTest(source=source), self.assertRaises(Problem):
                parse(source, "lib.rs")

    def test_iterator_take_skip_and_product(self):
        fn, = parse("""
        pub fn prod_window(data: &[u8]) -> i32 {
            data.iter().copied().skip(1).take(3).map(|b| (b as i32) + 1).product::<i32>()
        }
        """, "lib.rs")
        self.assertFalse(fn.reason, fn.reason)
        code = emit(fn, {}, {"prod_window": "prod_window"}, "rust")
        self.assertIn("let v_total_1: i32 = 1i32", code)
        self.assertIn("v_total_1 = (v_total_1 * ", code)
        self.assertIn("continue", code)
        self.assertIn("break", code)

    def test_tuple_destructuring_swap_evaluates_simultaneously(self):
        fn, = parse("""
        pub fn fib_step(n: i32) -> i32 {
            let (mut a, mut b): (i32, i32) = (0, 1);
            for _ in 0..n {
                let (na, nb) = (b, a + b);
                a = na;
                b = nb;
            }
            a
        }
        """, "lib.rs")
        self.assertFalse(fn.reason, fn.reason)
        code = emit(fn, {}, {"fib_step": "fib_step"}, "rust")
        self.assertIn("let v_tup_1: i32 = 0i32", code)
        self.assertIn("let v_na: i32 = v_tup_3", code)


if __name__ == "__main__":
    unittest.main()
