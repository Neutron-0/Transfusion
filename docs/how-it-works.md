# How Transfusion Works

Transfusion converts supported Rust (and other supported languages) into Blood **without AI** and verifies that the converted Blood produces the exact same outputs as the original code.

## 1. Parsing (Compiler-Backed for Rust)
- For simple scalar functions, Transfusion uses its built-in static parser.
- For richer Rust (`struct`, `enum`, `match`, `impl` methods, `&[u8]` slices, loops, `String` fields), Transfusion runs a small `rustc_driver` extractor ([rustc_ir.rs](../src/transfusion/rustc_ir.rs)) inside an isolated Docker container.
- The Rust compiler resolves all types, struct fields, enum variants, and method targets before handing a clean JSON representation to Python ([rust_ir.py](../src/transfusion/rust_ir.py)).

## 2. Lowering (Strict & Honest)
- Python lowers each supported item into Blood `0.0.25` syntax:
  - Rust inherent `impl T { fn m(&self) }` becomes `pub fn T.m(me: T)` (since `self` is a keyword in Blood and parameters borrow by default).
  - Tuple structs become named-field structs (`f0`, `f1`, ...).
  - `String` fields become Blood `str` (omitting `Copy` from `@derive`).
  - Plain `&self.field` `&str` getters return `.clone()` (with a note that cloning adds allocations).
- Anything whose behavior cannot be preserved (such as `&mut` returns, pointer comparisons, string slicing/mutation, `Vec`/`Option`/`Result` lowering, generics, `async`/`unsafe`, or OS/DB/FFI calls) is **blocked** with the exact compiler or lowering reason.

## 3. The Sandbox (`--network=none`)
- Untrusted original code and generated Blood code never run on your host machine.
- Both `rustc` (the oracle) and `blood` run inside `docker run --rm --network=none` ([Dockerfile.sandbox](../docker/Dockerfile.sandbox)), with only a temporary directory mounted as `/work`.

## 4. Verification
- Transfusion first compiles and runs the original Rust function in the sandbox on edge cases and generated inputs to record expected outputs.
- It then runs `blood check && blood test` on the generated Blood package in the sandbox against every recorded case.
- A function is marked **verified** only if it compiles cleanly and matches the original Rust on every tested input. Any mismatch or unsupported construct is **blocked**.
