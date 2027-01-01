# Hybrid Port & MIR Lowering Spike

## 1. Hybrid Blood + Rust CLI Port (`examples/hybrid_cli_app`)

- **Pipeline:** `src/transfusion/hybrid_port.py` + `scripts/build_hybrid_port.py` + `scripts/verify_hybrid_cli.py`
- **Entry point:** Held by Blood (`main.blood` -> `pub fn main() -> u8`)
- **Differential CLI parity (`--network=none` Docker):** **`39/39` matched, `0` mismatches** (stdout, stderr, exit codes, and report file bytes) across valid, boundary, empty, binary (`\x00`), oversized (`> 65536 B`), missing-file, bad-output-dir, overflow-int, out-of-range, and unknown-command inputs.
- **C-ABI safety gate tests:** `tests/test_hybrid_port.py` (`3/3` passed) — rejects `unsafe fn`, `async fn`, generics, raw pointers (`*const`/`*mut`), lifetimes, `dyn`/`impl Trait`, `String`, `Vec`, `Option`, `Result`, and slice returns.
- **Bridged Rust wrappers:** Guarded with `std::panic::catch_unwind` and explicitly labeled **NOT converted**.

| Category | Converted? | Functions | Non-empty Lines | Items |
| --- | --- | ---: | ---: | --- |
| **Native Blood** (verified by Transfusion oracle) | **Yes** | **7** | **47** | `scoring::{is_valid_limit, clamp_score, classify_score, checksum_step, is_binary_header, count_ascii_digits}`, `io_ops::format_owned_summary` |
| **Bridged Rust** (C ABI `extern "C"` + `catch_unwind`) | **No (stayed in Rust)** | **4** | **41** | `io_ops::{read_file_into, emit_report_file, print_line, print_err}` |
| **Blocked unsafe ABI** (neither converted nor bridged) | **No** | **3** | **10** | `io_ops::read_metadata_result` (`Result<String, io::Error>` return), `io_ops::raw_ptr_peek` (`unsafe fn` + `*const u8`), `generic_tag` (generic/trait-bounded) |
| **Entry point replaced by Blood** | Replaced by Blood `main.blood` | 2 orig fns | 112 orig lines (156 Blood lines) | `main::{run, main}` |

## 2. Throwaway MIR Lowering Spike (`%TEMP%\tf_mir_spike`)

Extracted actual `rustc` `optimized_mir` JSON (`27,758 B`) for 10 currently blocked function patterns using `nightly-2026-12-20` in `--network=none` Docker, lowered pure CFG basic blocks to Blood `while true { match _bb { ... } }` state machines, and differentially tested against `rustc`.

- **Verified:** **`4/10`** (`24/24` cases matched `rustc` identically):
  - `uninit_let_branch` (6 basic blocks) — unlocked by CFG-based MIR + `wrapping_mul` intrinsic
  - `labeled_break_search` (15 bbs) — unlocked because `break 'outer` lowers to `Goto`
  - `labeled_continue_sum` (16 bbs) — unlocked because `continue 'outer` lowers to `Goto`
  - `multi_exit_collatz` (15 bbs) — unlocked by unstructured CFG state machine + `(u64, bool)` checked-overflow split
- **Blocked (`6/10`) and exact stopper:**
  - `const_table_mix` (2 bbs): unsupported local type `[u32; 4]`
  - `u128_mul_hi` (3 bbs): unsupported local type `u128`
  - `range_guard_classify` (14 bbs): unsupported local type `&i32` (MIR ref created by `match` binding)
  - `slice_xor_fold` (7 bbs): unsupported local type `&[u8]`
  - `raw_ptr_read` (2 bbs): `unsafe fn` blocked (raw pointer / UB risk)
  - `external_io_len` (13 bbs): unsupported local type `&str` (plus `std::fs::read` external effect call)

**Takeaway:** MIR lowering cleanly unlocks control-flow blockers (`uninitialized let`, labeled `break`/`continue`, multi-exit loops) without special cases, provided `(T, bool)` checked-overflow tuples and `wrapping_*` intrinsics are mapped. The remaining blockers are type/effect boundaries (`[T; N]`, `u128`, `&T`/`&[T]`/`&str`, `unsafe`, I/O).
