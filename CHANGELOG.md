# Changes

## Unreleased

- **Round 28 (Deterministic Rust-to-Blood converter):**
  - Merged PR #2 (`1deeac0`) into `main` after Docker CI (`363 tests`, `0` Docker skips) and coverage verification.
  - **Correctness (Stage 1):** Extended differential fuzzer to 11 families (`ints`, `loops`, `shifts`, `strings_basic`, `option_match`, `structs`, `enums`, `traits`, `strings_ext`, `collections`, `mut_ref`): 109/110 programs verified, 1,371 value matches, 165 trap/panic matches, 0 mismatches. Fixed identity integer/usize/isize casts (seeds `3067`, `3089`, `3102`) and added `extract_ir_shift_widths` shift-boundary probes so mutation auditing killed 136/136 mutants across all 76 baseline verified functions (0 survived, 0 unmutated).
  - **Coverage (Stage 2):** Primary `61/5348` → **`95/5348`** (`rewind` `13 → 19/274`, `Spine` `48 → 76/2301`, `31` exhaustive, `0` lost); second `11/195`; dev `1 → 2/258` (`siphasher 1.0.1::Hash128.as_u64`); Round 27 dev `3/506`. Added qualified `String`/`&str` harness literals, exact `_str_replace`/`_str_trim_end_matches`/`_str_trim_start_matches`/`_str_lines`/`_str_find`, `char::is_control`, `char` `strip_prefix`/`strip_suffix`, signed `saturating_sub`, `Vec::retain`/`extend`, integer endian & rotate methods, concrete owned non-`Copy` `move` parameters, module-qualified enum paths, `[u8]` slice returns/assertions, Blood keyword `region` → `r#region`, and oracle `__ctor__`/`Option`/`Result`/associated-fn fixes.
  - **Speed (Stage 3):** Constant in-range shift folding (`shift_pack_32` `1.987 ms → 1.785 ms`, `0.24×`) and 4-way parallel Blood verification in `crate_port.py` (uncached `rewind` `149.1s → 117.2s`, `-21.4%`), keeping `@overflow(trap)` enabled.
  - **Usability (Stage 4):** Early Docker preflight with actionable Windows `Docker Desktop` / build-command hints, `stderr` progress output on `analyze`/`port`, hosted CI Docker skip guards on 5 test files, and clean-clone venv verification (`transfusion 0.1.0`, deterministic single package, `--resume`).
  - **Held-out (Stage 5):** One-shot evaluation on 5 new pinned pure-logic crates with zero converter changes: **`6/87`** verified (`utf8-width 0.1.9` **`6/7` exhaustive**; `crc16`, `base32`, `wyhash`, `levenshtein` `0`, `0` crashes).
- Emit blocked selections as non-exported `assert(false) // TODO(Transfusion): ...` Blood stubs so partial packages still pass `blood check`; `--strict` exit behavior is unchanged. Record unsupported Rust structs and enums under `skipped` instead of dropping them silently.
- Translate the scalar Rust macro subset: `assert!`/`assert_eq!`/`assert_ne!`, `debug_assert*`, `matches!`, `dbg!`, and `panic!`/`todo!`/`unreachable!`/`unimplemented!`. Literal messages are preserved as comments; formatted messages and unknown macros are refused locally.

## 0.1.0

- Return compact agent results and inspect a migration without executing it. Preview source from stdin or the local MCP tool.
- Install and check Codex, Claude Code and OpenCode skills together. Test additional unseen argument rows after a repair.

- Translate files, directories and Cargo workspace sources to editable Blood across seven languages.
- Replay a shared native and Wasm build through generated callers and report unsupported functions.
- Draft a measured function and its helpers on the first `go` run. Check the edited draft with `verify DIRECTORY`.
- Translate Python integer commands into native and WASI programs. Load verified libraries in Python and Node.
- Translate Python code-point loops and local integer lists, tested on both Levenshtein implementations from TheAlgorithms/Python.
- Track imported helpers and compiler-reported local headers. Preserve the failing function during batch reduction.
- Profile Python and Node workloads and rank individual functions and caller groups.
- Compare byte or JSON behavior, including application errors, explicit mutations and declared file effects.
- Generate bounded inputs, shrink a discrepancy and replay the regression on subsequent builds.
- Lift a limited class of integer functions to editable Blood with tests from the original.
- Build native and WebAssembly artifacts and exercise checked foreign callers.
- Audit paired measurements and replay the same case set under two compilers.
- Reproduce the Pixelmatch color-channel error, the distance experiments and the 150,000-call boundary trial.

See [evidence](docs/evidence.md) for the
tested environment, scope and measurement conditions.
