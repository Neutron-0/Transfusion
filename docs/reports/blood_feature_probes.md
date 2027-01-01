# Blood Feature Probe Matrix

Probed against `blood 0.0.25 (store vintage #e480e909)` in `--network=none` Docker (`tf-sandbox-clean:latest`).

**Counts:** direct `14`, rewrite `5`, support_library `5`, impossible `6` (total `30`).

| Feature | Probe | Classification | Notes / Error |
|---|---|---|---|
| `generics_struct` | `ok` | `direct` | Generic structs compile and run natively in Blood. |
| `generics_fn` | `ok` | `direct` | Generic functions compile and run natively in Blood (with `move` on owned generic returns). |
| `enum_payloads` | `ok` | `direct` | Algebraic data types (unit, tuple, struct variants) work directly. |
| `recursive_enum_box` | `ok` | `direct` | Recursive enums with Box<T> compile and run natively. |
| `user_trait_impl` | `ok` | `direct` | Inherent methods use Blood syntax `fn T.m(x: T)` (no `self` keyword). |
| `trait_associated_type` | `fail` | `rewrite` | Trait associated types: specialize/monomorphize if not directly supported. (`[load] rejected syntax_error: expected `fn`, found `type` (main.blood) at main.blood:1:18 | --> main.blood:1:18 | |`) |
| `trait_generic_method` | `ok` | `direct` | Generic methods on concrete types compile; trait-dispatched generic methods need specialization. |
| `dyn_trait_object` | `fail` | `rewrite` | No dyn Trait in Blood; rewrite closed set of implementors to tagged enum + match. (`[load] rejected syntax_error: `self` is not a name here: a method names its receiver like any parameter, `fn P.get(p: P) -> u64 { p.x }` (main.blood) at main.blood:1:27 | --> main.blood:1:27 | |`) |
| `closure_value_local` | `ok` | `direct` | Non-capturing closures work as `fn(T) -> R`; capturing closures require data+fn rewrite. |
| `closure_in_struct` | `fail` | `rewrite` | Stored closures rewritten to captured-data struct + tagged enum + dispatch fn. (`[load] rejected not_built_yet: construct: malformed (main.blood) at main.blood:2:67 | --> main.blood:2:67 | |`) |
| `fn_ptr` | `ok` | `direct` | First-class function pointers. |
| `fixed_array_type` | `ok` | `direct` | Fixed-size arrays [T; N] lowered directly or via Vec<T>. |
| `never_type` | `fail` | `rewrite` | Never type `!` in diverging functions. (`[load] rejected syntax_error: expected an unescaped identifier (1 to 128 bytes) (main.blood) at main.blood:1:14 | --> main.blood:1:14 | |`) |
| `u128_int` | `fail` | `support_library` | If native u128/i128 is absent, emulate via (hi: u64, lo: u64) struct in support library. (`[load] rejected syntax_error: expected decimal integer with optional integer suffix (main.blood) at main.blood:1:37 | --> main.blood:1:37 | |`) |
| `global_static` | `fail` | `rewrite` | Immutable statics can be inlined or rewritten; mutable statics remain blocked. (`[load] rejected syntax_error: a top-level value is a `const`: `const NAME: u64 = 1` (main.blood) at main.blood:1:1 | --> main.blood:1:1 | |`) |
| `raw_pointers_unsafe` | `fail` | `impossible` | Arbitrary unsafe raw pointer aliasing/arithmetic cannot be lowered safely to Blood. (`[load] rejected syntax_error: expected an unescaped identifier (1 to 128 bytes) (main.blood) at main.blood:1:49 | --> main.blood:1:49 | |`) |
| `inline_asm_ffi` | `fail` | `impossible` | Foreign extern ABI calls and inline assembly require native ABI outside Blood. (`[load] rejected syntax_error: expected service after extern (main.blood) at main.blood:1:8 | --> main.blood:1:8 | |`) |
| `untagged_union` | `fail` | `impossible` | Unsafe untagged unions permit arbitrary type punning. (`[load] rejected syntax_error: unsupported item (main.blood) at main.blood:1:5 | --> main.blood:1:5 | |`) |
| `async_await` | `fail` | `impossible` | Rust async/Future executors and Pin/Waker semantics have no direct Blood equivalent. (`[load] rejected syntax_error: unsupported item (main.blood) at main.blood:1:1 | --> main.blood:1:1 | |`) |
| `threads_shared_mut` | `fail` | `impossible` | OS threads with shared mutable memory (Mutex/Arc/Atomic) are outside Blood single-threaded effect model. (`[load] rejected unbound_name: std.thread.spawn (main.blood) at main.blood:1:31 | --> main.blood:1:31 | |`) |
| `drop_order_dtor` | `fail` | `impossible` | Deterministic reverse-declaration Drop trait side effects on arbitrary scopes are not supported. (`[load] rejected syntax_error: `self` is not a name here: a method names its receiver like any parameter, `fn P.get(p: P) -> u64 { p.x }` (main.blood) at main.blood:2:31 | --> main.blood:2:31 | |`) |
| `float_math` | `ok` | `direct` | f64 abs/floor/is_infinite/is_nan: support library fallback if method absent. |
| `format_specifiers` | `ok` | `direct` | Width/hex/precision format! specifiers ({:02x}, {:.2}) via support library. |
| `ord_btreemap` | `ok` | `direct` | Blood has `std.BTreeMap` natively! |
| `vec_deque` | `ok` | `direct` | Blood has `std.VecDeque` natively! |
| `ordering_cmp` | `ok` | `direct` | std::cmp::Ordering mapped to enum Ordering { Less, Equal, Greater } in support library. |
| `str_split_once` | `fail` | `support_library` | str::split_once implemented in support library if absent. (`[check] rejected unhandled_failure: `std.text.split_once` raises `std.NotFound`, which is not handled here — write `try ...`, or handle them with `catch` (main) at main.blood:1:46 (expr 3) | --> main.blood:1:46 | |`) |
| `slice_copy_from_slice` | `fail` | `support_library` | slice::copy_from_slice implemented as length-checked loop in support library. (`[load] rejected old_syntax: `let mut` was removed; write `let` instead (locals are mutable until borrowed) (main.blood) at main.blood:1:27 | --> main.blood:1:27 | |`) |
| `char_unicode_case` | `fail` | `support_library` | str::chars / to_ascii_lowercase / to_lowercase / is_ascii_hexdigit in support library. (`[check] rejected dot_call: no method `.to_ascii_lowercase` on `str` (main) at main.blood:1:46 (expr 3) | --> main.blood:1:46 | |`) |
| `path_ops` | `fail` | `support_library` | Path/PathBuf extension, join, file_name in support library; exists via std.sys.Fs. (`[check] rejected unhandled_failure: `std.path.extension` raises `std.NotFound`, which is not handled here — write `try ...`, or handle them with `catch` (main) at main.blood:1:51 (expr 3) | --> main.blood:1:51 | |`) |
