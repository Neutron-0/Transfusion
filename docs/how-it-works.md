# How Transfusion Works

Transfusion converts supported Rust (and other supported languages) into [Blood](https://github.com/anomalyco/blood) **deterministically without AI**, and verifies that the generated Blood matches the original code before accepting a port.

## 1. Compiler-Backed Parsing (`rustc_ir.rs`)
- For Cargo crates and workspaces, Transfusion runs a small `rustc_driver` extractor ([rustc_ir.rs](../src/transfusion/rustc_ir.rs)) inside an isolated `--network=none` Docker container ([Dockerfile.sandbox](../docker/Dockerfile.sandbox)).
- The Rust compiler resolves all types, struct fields, enum variants, constants, closures, and method targets into a clean JSON IR, leaving no guesswork.
- The source crate is copied to a disposable directory inside the sandbox; your original repository is never modified.

## 2. Deterministic Lowering (`rust_ir.py`)
- Python ([rust_ir.py](../src/transfusion/rust_ir.py)) translates each supported pure-logic item into Blood `0.0.25` syntax:
  - Fixed-width integers, floats, booleans, tuples, named and tuple `struct`s, `enum`s, and exhaustive `match`.
  - Inherent `impl` methods (`&self` -> `me`), private helper functions, and local `const` / associated `const` items.
  - Control flow: `if`, `if let`, `let ... else`, `while`, `loop`, `for` over ranges (`a..b`, `a..=b`) and slices/`Vec`.
  - Closures and iterator pipelines (`map`, `filter`, `fold`, `any`, `all`, `find`, `sum`, `count`, `collect`).
  - `Option` and `Result` combinators (`map`, `and_then`, `filter`, `unwrap_or`, `or`, `ok_or`, `ok`, `err`, `map_err`) and `?`.
  - Unicode-identical string operations (`len`, `is_empty`, `starts_with`, `ends_with`, `contains`, `strip_prefix`, `strip_suffix`, `trim_ascii`, `as_bytes`), `Vec`/slice operations, and `impl Into<String>` / `From` widening.
- Anything whose semantics cannot be preserved (such as `str::trim()` on Unicode whitespace, `BTreeMap` ordering, `&mut` returns, `async`/`unsafe`, `Path`/OS/DB/network/FFI calls, or unsupported trait bounds) is **blocked** with the exact reason.

## 3. Isolated Sandbox & Differential Verification
- Both the Rust oracle (`cargo run --offline`) and Blood (`blood check && blood test`) run inside `docker run --rm --network=none`.
- **Finite domains** (such as `bool`, `u8`, `i8`, and small enums) are tested **exhaustively** on every possible value.
- **Non-finite domains** are tested on at least **64 valid cases** combining edge values, constants from the IR, and seeded random inputs (including nested structs, enums, tuples, `Option`, `Result`, `Vec`, `Map`, and `Set` built via public constructors only).
- A function is marked **verified** only if it compiles cleanly and matches Rust on every tested case.

## 4. `analyze`, `port`, Caching & Resume
- `transfusion analyze <crate>` reports which functions convert and verify, and groups blocked functions by `project_loading`, `harness_blocker`, and `unsupported_feature`.
- `transfusion port <crate> --out DIR` writes one `blood check`-verified Blood package (`package.blood`, `<crate>.blood`) plus `report.json` without touching the source crate.
- Build/evaluation caches (keyed on source bytes, pinned toolchain, Docker image ID, and converter hash) and `--resume` partial results keep repeated runs fast and deterministic.
