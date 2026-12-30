# How Transfusion Works

Transfusion converts supported Rust (and other supported languages) into [Blood](https://github.com/anomalyco/blood) **deterministically without AI**, and verifies that the generated Blood matches the original code before accepting a port.

## 1. Compiler-Backed Parsing (`rustc_ir.rs`)
- For Cargo crates and workspaces, Transfusion runs a small `rustc_driver` extractor ([rustc_ir.rs](../src/transfusion/rustc_ir.rs)) inside an isolated `--network=none` Docker container ([Dockerfile.sandbox](../docker/Dockerfile.sandbox)).
- The Rust compiler resolves types, struct fields, enum variants, constants, closures, manual `impl Default` and `impl Hasher` trait methods, range patterns, match guards, `let` destructuring, loop/break/continue labels, and method targets into JSON IR.
- The source crate is copied to a disposable directory inside the sandbox; your original repository is never modified.

## 2. Deterministic Lowering (`rust_ir.py`)
- Python ([rust_ir.py](../src/transfusion/rust_ir.py)) translates each supported pure-logic item into Blood `0.0.25` syntax:
  - Fixed-width integers (`usize`/`isize` mapped to `u64`/`i64`), bounds-checked mixed-width shifts (matching `-C overflow-checks=yes` `shift_out_of_bounds`), integer bitwise NOT (`~`), floats (`NaN`, `±inf`, `-0.0`), booleans, tuples, named and tuple `struct`s, `enum`s, exhaustive `match` with range (`if`-guard) patterns and match guards.
  - Inherent `impl` methods (`&self` → `me`, `&mut self` → `mut me`), manual `impl Default` and `impl Hasher` methods, private helper functions, and local/associated `const` items.
  - Control flow: `if`, `if let`, `let ... else`, `while`, `loop`, `for` over ranges (`a..b`, `a..=b`), slices/`Vec`, `chars()`, and `.enumerate()` tuple destructuring.
  - Closures and iterator pipelines (`map`, `filter`, `fold`, `any`, `all`, `find`, `sum`, `count`, `collect`), `Option`/`Result` combinators, and `?`.
  - Unicode-identical `str` and `char` operations (`starts_with`, `ends_with`, `contains`, `strip_prefix`, `strip_suffix`, `trim_ascii`, `as_bytes`, `is_ascii`, `eq_ignore_ascii_case`, `chars().count()`, exact 25-codepoint `char::is_whitespace` table dumped from `rustc`, `String::with_capacity`, `push_str`, `to_owned`, `clear`, `int`/`bool::to_string`).
- Anything whose semantics cannot be preserved (such as `str::trim()`, `BTreeMap`/`BTreeSet`, `VecDeque`, labeled `break`/`continue`, raw pointers/`unsafe`, `async`, and OS/filesystem/network/DB/FFI calls) is **blocked** with the exact reason.

## 3. Isolated Sandbox & Differential Verification
- Both the Rust oracle (`-C overflow-checks=yes`) and Blood (`blood check && blood test`) run inside `docker run --rm --network=none`.
- **Private-field types**: when a struct has private fields lacking public getters, Transfusion places a `#[cfg(test)]` oracle module inside the disposable crate copy (with read-only `pub(crate)` submodule field observers, restored in `finally`). Values are built **only** through public constructors (`__ctor__` recipes), never arbitrary raw field values. Multi-step `&mut self` call sequences verify both return values and internal field state after every call.
- **Finite domains** (e.g., `bool`, `u8`, `i8`, small enums) are tested **exhaustively**.
- **Non-finite domains** require at least **64 valid cases** combining edge values, IR int/string/byte constants (including UTF-8 encodings of string constants and large byte-slice boundaries via compact RLE builders), and seeded random inputs. `f64` checks use `!=` for `NaN` and `.to_bits()` to distinguish `-0.0` from `+0.0`.
- **Audit**: Stage 1 mutation testing (`scripts/audit_mutations.py`) killed **97/97 mutants** (0 survived) across all 53 baseline verified functions, and the 60-seed differential fuzzer (`scripts/diff_fuzz_rust.py`) matched **748 values + 132 traps** with **0 mismatches**.

## 4. Whole-Package `port`, Caching & Resume
- `transfusion analyze <crate>` reports convertible/verified functions and groups blocked functions by `project_loading`, `harness_blocker`, and `unsupported_feature`.
- `transfusion port <crate> --out DIR` writes one deterministic, `blood check`-clean Blood package (`package.blood`, `<crate>.blood`) plus `report.json` without touching the source crate.
- Build/evaluation caches (keyed on source bytes, pinned toolchain, Docker image ID, and converter hash) and `--resume` keep repeated runs fast and deterministic.
