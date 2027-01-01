# HIR vs MIR Lowering Comparison on CLI Test Suite

Evaluated on the 3 fixed multi-module CLI apps in `examples/cli_suite/` using `nightly-2026-12-20` in `--network=none` Docker (`tf-sandbox-clean:latest`).

## Evidence Table

| App | Source fns / structs / enums | HIR JSON size | HIR already lowered | MIR dump files (total / optimized) | MIR dump size |
| --- | --- | ---: | ---: | --- | ---: |
| `text_grep` | 7 / 2 / 0 | 36.4 KB | 1 / 7 (`options::parse_args`) | 1,819 / 32 | 14 MB |
| `expr_calc` | 10 / 0 / 1 | 57.9 KB | 2 / 10 (`format::{format_result, format_error}`) | 2,166 / 40 | 19 MB |
| `rec_store` | 11 / 2 / 0 | 73.3 KB | 4 / 11 (`record::format_record`, `stats::{compute_stats, format_stats}`, `store::find_index`) | 2,152 / 43 | 21 MB |
| **Total** | **28 / 4 / 1** | **167.6 KB** | **7 / 28** | **6,137 / 115** | **54 MB** |

## Exact HIR Blockers Found (before changes)

1. Cross-module function calls inside the same crate (e.g. `matcher::lower_ascii`, `eval::parse_expr`, `store::find_index`) were lowered as standalone names without matching qualified module paths.
2. Small missing pure-logic std methods: `String::push(char)`, `i64::checked_{add,sub,mul,div,rem,neg}`, `str::split(char)`, `Vec::remove`.
3. CLI effects & I/O: `std::env::args`, `std::io::stdin`, `std::fs::{read_to_string, write}`, `std::process::exit`, `print!`/`println!`/`eprintln!`.

## Why HIR Won Over MIR

- **~320× smaller representation** (`167.6 KB` vs `54 MB` dump across the 3 apps).
- **Structured types & effects preserved:** `String`, `Vec<T>`, `Option<T>`, `Result<T, String>`, `format!`, `for` loops, and module-qualified calls remain intact, whereas MIR desugars them into drop flags, borrow-checker temporaries, `&str`/`&[u8]` fat pointers, and allocator calls.
- **Prior MIR spike (`5d25694`) confirmed** that even for tiny pure functions, MIR only helped unstructured CFG (`uninit let`, labeled `break`/`continue`, multi-exit loops) while blocking on `[T; N]`, `u128`, `&T`, `&[u8]`, `&str`, and I/O effects.
- **Existing verified foundation:** choosing HIR keeps 100% compatibility with existing Round 29 verified lowering and differential oracle/mutation tooling.

**Decision: Use HIR lowering** for `transfusion convert`.
