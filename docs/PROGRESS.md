# Rust-to-Blood Converter Progress

## Round 29 (PR #3 Merged, New-User Polish, Exact `format!` & `str::parse::<integer>()`)
- **PR #3 Gate:** Local CI passed (`376 tests`, `docker_skips=0`) and coverage matched Round 28 (`95/5348`, `11/195`, `2/258`, 0 lost). Marked PR #3 ready, merged into `main` (`3f41fe9`), branched `round29-format-parse-polish` from `main`.
- **New-user CLI test (3 crates: `utf8-width 0.1.9`, `fnv 1.0.7`, `semver 1.0.28`):** Reclassified `E0133` (`unsafe fn`) from `harness_blocker` to `unsupported_feature` in `src/transfusion/crate_port.py`; updated `src/transfusion/cli.py` to print example function names on blocked lines, note truncated reasons past 15, and emit clear `Next`/`Note` hints (including when `port` verifies `0` functions).
- **`format!` and `str::parse::<integer>()`:** Added strict `std::fmt::format` lowering (`Arguments::from_str` and plain `{}` `new_display` templates for `str`/int/`bool`; flags/debug/positional/floats stay blocked) and exact-parity `_parse_{int}` helpers (`i8`/`i16`/`i32`/`i64`/`isize`/`u8`/`u16`/`u32`/`u64`/`usize`, returning overflow immediately left-to-right to match Rust on `"+99999999999999999999a"`). Verified `150/150` differential edge cases against `rustc` and added `tests/test_round29_format_parse.py` (positive + negative).
- **Coverage delta (0 lost):** Primary `95/5348` (`31` exh, `0` gained, `0` lost), second `11/195` (`4` exh, `0` gained, `0` lost), dev `2/258` (`0` gained, `0` lost) — tracked crates calling `format!`/`parse` are co-blocked by other features (custom error types, format specifiers, I/O).
- **Docs & Demo:** Updated `scripts/update_readme_from_reports.py`, regenerated `README.md` (preserving held-out `6/87`, limits, `nazeeh111` credits, license notices), updated `CHANGELOG.md`, verified `scripts/demo_60s.py` (`5.1s`).

## Round 28 (Stages 0–7: Complete — PR #2 Merged, 76/76 Audit, +35 Verified, Speed, Usability, Held-Out 6/87, Docs & Assessment)
- **Stage 5 (Held-Out — one-shot, ZERO converter changes):**
  - Pinned 5 new pure-logic crates in `scripts/round28_held_out_coverage.py` ([round28_held_out.json](reports/round28_held_out.json)): **`6/87` verified (`6` exhaustive, `0` limited, `0` crashes)**: `utf8-width 0.1.9` **`6/7`** (all 6 exhaustive, 256/256 bytes each: `is_width_{0..4}`, `get_width`), `crc16 0.4.0` `0/9`, `base32 1.0.0` `0/23`, `wyhash 0.6.0` `0/47`, `levenshtein 1.0.5` `0/1`.
- **Stage 6 (Docs & Release Prep):**
  - Updated `scripts/update_readme_from_reports.py` and regenerated `README.md` directly from Round 28 JSON reports (primary, second, Round 25 dev, Round 27 dev, Round 28 held-out, Stage 1 audit, benchmarks).
  - Updated `CHANGELOG.md`, verified `scripts/demo_60s.py`, preserved `blood-anything` by `nazeeh111` credits and `LICENSE`/`CREDITS.md`/`THIRD_PARTY.md` notices.
  - Draft PR opened from `round28-correctness-blockers` to `main` (not merged, no release published).
- **Stage 7 (Assessment only):** Updated [docs/reports/next.md](reports/next.md) with Round 28 evidence base and recommended next step (stay focused on pure-logic cores + generate C-ABI/FFI shims for `unsafe`/crypto/DB/Win32/network).
- **Stage 4 (Usability):**
  - Added early `_check_docker_preflight` in `src/transfusion/crate_port.py` (after path/`Cargo.toml` checks) giving clear guidance for missing Docker CLI, stopped Docker daemon (with Windows `Docker Desktop` hint), and missing sandbox image (with exact `docker build` command).
  - Added `stderr` progress output (`[i/N] Analyzing <root>...` / `<v>/<t> verified (<elapsed>s)` / `(resumed)`) to `analyze`/`port` when not `--json`/`--agent`.
  - Added `@unittest.skipUnless(_has_sandbox(), ...)` skip guards to 5 test files (`test_rust_private_types.py`, `test_rust_stage1_audit.py`, `test_rust_stage3_traits.py`, `test_rust_stage4_coverage.py`, `test_stage5_whole_package.py`) so hosted CI without Docker skips cleanly while `scripts/run_local_ci.py` continues to enforce `docker_skips=0`.
  - Added `tests/test_stage4_usability.py` (4/4 pass).
  - Clean-clone new-user test passed in `18s` (isolated venv, `transfusion 0.1.0`, bad paths fail cleanly, `analyze` prints stderr progress, `port` emits byte-for-byte deterministic `blood check: ok` package `2062ed4a76522a09` / 774 B, `--resume` prints `(resumed)`).
  - Local CI: `376 tests`, `docker_skips=0`. Coverage: primary `95/5348`, second `11/195`, dev `2/258` (**0 lost**).
- **Stage 3 (Speed):**
  - **Benchmarks (`scripts/rust_vs_blood_bench.py`, [benchmarks_rust_vs_blood.json](reports/benchmarks_rust_vs_blood.json)):**
    - `is_binary_content_4k`: `0.70×` (`28.38 ms` vs `40.60 ms`, Blood faster)
    - `from_u8_algo`: `0.29×` (`2.13 ms` vs `7.28 ms`, Blood faster)
    - `shift_pack_32`: `1.987 ms` (`0.26×`) → **`1.785 ms` (`0.24×`, ~10% faster)** via constant in-range shift folding in `src/transfusion/rust_ir.py` (removes dead `if _sh < 0 || _sh >= bits` branch for integer literals `0 <= k < bits`; dynamic & out-of-range shifts keep full trap guard).
    - `slice_prefix_64`: `1.57×` (`2.02 ms` vs `1.29 ms`)
    - `sum_range_1000`: `56.26×` (`39.41 ms` vs `0.70 ms`; Blood default `@overflow(trap)` blocks LLVM closed-form folding — kept enabled for trap parity).
  - **Coverage profiling (`Neutron-0/rewind`):** Baseline uncached `149.1s` (`docker=146.9s` / 63 containers, `oracle=69.8s`, `blood=22.6s`). Parallelized independent per-function `_verify_blood_package` calls with `ThreadPoolExecutor(max_workers=4)` in `src/transfusion/crate_port.py` (deterministic output order preserved): `149.1s` → **`117.2s` (-21.4%)**.
  - Local CI: `372 tests`, `docker_skips=0`. Coverage: primary `95/5348`, second `11/195`, dev `2/258` (**0 lost**).
- **Stage 2 (Blockers — Round 27 held-out promoted to dev):**
  - Promoted `seahash`, `unicode-width`, `subtle`, `twox-hash`, `byteorder` into `scripts/rank_all_blockers.py` (`docs/reports/round28_all_blockers.json`).
  - Fix 0 (`11cc545`): accept qualified `std::string::String` / `alloc::string::String` / `&str` in `port.py` harness literals (`+6` primary: `VerificationReport.is_healthy`, `LfsTrackingRules.track_pattern`, `PlacementPlan.contains_node`, `SpineUrl.requires_tls`, `EventFilter.matches_branch`, `StatusReport.is_clean`).
  - Fix 1 (`727804d`): exact `_str_replace` (probed Blood's `.replace` differs on `""`), `_str_trim_end_matches`, `_str_trim_start_matches`, and `_str_lines` incl. `.enumerate()` (`+1` primary: `is_workflow_file`).
  - Fix 2 (`a37b04b`): preserve `orig_arg_types` on `__ctor__` recipes, use `parse_option_type`/`parse_result_type` inner `orig_ty` in `_crate_rust_literal`, and distinguish static associated functions from `&self` methods in oracle and Blood call sites (`+1` primary: `StreamChunker.new`; cleared `harness_blocker` on 6 more).
  - Fix 3 (`92489cd`): mark concrete owned non-`Copy` parameters (`Option<str>`, `Vec<T>`, `str`, non-`Copy` structs) as `move` in `moved_flags` (`+11` primary: `ClaudeHookOutcome.allow`, `HookOutcome.allow`, `Manifest.new`, `LfsPointer.new`, `BoundedVecWriter.{into_inner, is_empty, len}`, `FencingToken.new`, `Commit.{new, new_simple}`, `AuthTranscript.new`).
  - Fix 4 (`06e6fdb`): byte-level `_str_trim_end_matches`/`_str_trim_start_matches` (fixing UTF-8 char-boundary trap caught by `SyncClient.new`), strip module prefix on enum `ctor`/`struct_lit` paths, and emit `[u8]` for `&[u8]` return types (`+4` primary: `SyncClient.new`, `DurabilityPolicy.verify_satisfaction`, `EnrollmentToken.validate`, `OwnershipEpoch.validate`).
  - Fix 5 (`58888e9`): escape Blood reserved keyword `region` → `r#region`, index `[u8]` slices directly in assertions instead of `.get_cloned`, and annotate `let` bindings for `.None`/`.Some`/`.Ok`/`.Err` in `mut_ref_params` tests (`+6` primary: `FailureDomain.default`, `LfsTrackingRules.set_threshold`, `PktLine.as_bytes`, `pkt_line::{encode_delim, encode_end, encode_flush}`).
  - Fix 6 (`9bc4ee0`): integer endian & bit-rotate methods (`to_le`, `from_le`, `to_be`, `from_be`, `swap_bytes`, `rotate_left`, `rotate_right`) (`+1` dev: `siphasher 1.0.1::Hash128.as_u64`).
  - Fix 7 (`15283fe`): `char` literal args for `strip_prefix`/`strip_suffix`, signed `saturating_sub`, and `Vec::retain` (`+3` primary: `LfsTrackingRules.untrack_pattern`, `BranchProtectionRule.matches`, `evaluate_node_health`).
  - Fix 8 (`bf9f454`): `char::is_control()` (verified exact `[(0, 31), (127, 159)]` vs `rustc`), byte-safe `str::find`, `Vec::extend`, and non-cyclic nested type depth `5` (`+2` rewind: `PromotionPlan.{has_conflicts, is_empty}`).
  - **Stage 2 Coverage (`0` lost across all sets, total `76 → 111` verified):**
    - Primary: `61/5348` → **`95/5348`** (`31` exhaustive, `0` limited): `rewind` `13 → 19/274`, `Spine` `48 → 76/2301`, `Rustrict` `0/1330`, `Dex` `0/1443`.
    - Second: **`11/195`** (`4` exhaustive, `0` limited).
    - Dev: `1/258` → **`2/258`** (`siphasher 1.0.1::Hash128.as_u64`, `fastrand 2.3.0::Rng.with_seed`).
    - Round 27 held-out (now dev): **`3/506`** (`2` exhaustive, `0` limited).
  - Local CI: `371 tests`, `docker_skips=0`.
  - Reports: [round28_primary.json](reports/round28_primary.json), [round28_second_set.json](reports/round28_second_set.json), [round28_dev_set.json](reports/round28_dev_set.json), [round28_all_blockers.json](reports/round28_all_blockers.json).
- **Stage 0 (Merge Gate):** Confirmed Docker `29.10.2` and `tf-sandbox-clean:latest`. Ran `scripts/run_local_ci.py` (`363 tests`, `docker_skips=0`) and coverage across primary (`61/5348`), second (`11/195`), and dev (`1/258`) — 0 lost. Updated remote URL to `Neutron-0/Transfusion`, marked PR #2 ready and merged into `main` (`1deeac0`), branched `round28-correctness-blockers` from `main`, and replaced `docs/ROADMAP.md` with the Round 28 prompt. (Note: GitHub Actions `ubuntu-24.04`/`macos-15` failed on PR #2 due to missing Docker skip guards; `verify-windows` passed.)
- **Stage 1 (Correctness):**
  - Extended `scripts/diff_fuzz_rust.py` from 5 to 11 families (`ints`, `loops`, `shifts`, `strings_basic`, `option_match`, `structs`, `enums`, `traits`, `strings_ext`, `collections`, `mut_ref`) with JSON oracle comparison for return values, mutated `&mut` state, and panic/trap kinds.
  - **Bug 1 found & fixed (fuzzer seeds `3067`, `3089`, `3102`):** identity integer casts (`u64 as u64`, `usize as u64`, `isize as i64`) in `src/transfusion/rust_ir.py` emitted `.to_u64()`/`.to_i64()` which Blood rejects. Normalized `usize`/`isize` in `cast`, `bin` shifts, and `assign_op` shifts and omitted identity casts. Regression test: `test_identity_int_and_usize_casts_lower_cleanly`.
  - Final 110-seed extended fuzz (`3000..3109`): **109/110 programs verified** (1 compile-time shift overflow `12u8 >> 15u8` rejected by `rustc`), **1,371 value matches, 165 trap/panic matches, 0 mismatches**.
  - Extended `scripts/audit_mutations.py` to cover **all 76 verified functions** across primary (`61`), second (`11`), dev (`1`), and Round 27 held-out/now-dev (`3`), plus delegating constructor wrappers (`Adler32.new`, `SeaHasher.new`) and dead shift-guard filtering.
  - **Bug 2 found & fixed (mutation audit):** `crate_port.py` clipped random ints to `[-100, 100]`, so `Adler32.from_checksum` / `Adler32.checksum` never tested bits ≥ 16 and let `16 -> 15` mutants survive. Added `extract_ir_shift_widths` in `src/transfusion/port.py` and wired it into `crate_port.py` to emit `(1<<s)-1, 1<<s, (1<<s)+1` shift boundary probes. Regression test: `test_shift_width_boundaries_generated_beyond_default_range`.
  - Final mutation audit: **76/76 verified (`base_fail=0`), 136/136 mutants killed, 0 survived, 0 compile errors, 0 unmutated**.
  - Local CI: `365 tests`, `docker_skips=0`. Coverage check: primary `61/5348`, second `11/195`, dev `1/258` (**0 lost**).
  - Reports: [stage1_fuzz_report.json](reports/stage1_fuzz_report.json), [stage1_mutation_audit.json](reports/stage1_mutation_audit.json).

## Round 27 (Crash Fixes, All-Blocker Ranking, Benchmark Profiling & New Held-Out Set)
- **Crash fix & guards (`01ee4f6`):** Fixed `NameError: name 'known_types' is not defined` in `_collect_moved_locals` (and the same copy-paste bug in `_mentions_any_type_param`, caught by AST scan). Added unexpected-exception guards in `rust_ir.py` and `crate_port.py` so unexpected per-item errors block that item with its reason (`internal_error`) and continue rather than crashing the tool. Regression tests in `tests/test_rust_crash_guards.py` (4/4 pass).
- **Dex pinned (`25631f3`):** `scripts/crate_coverage.py` now pins `Dex` to clean commit `a337167` (`1443` prod fns, `368` tests) via `git archive` snapshot without modifying `C:\vault\Dex`.
- **All-blocker ranking & 3 generic fixes (re-ranked after each):**
  - Fix 1 (`f0e645f`): match `impl Into<String>` / `impl AsRef<[u8]>` trait bounds by `param.index` instead of first matching name (fixes duplicate `"impl Into<String>"` parameters). Unlocked **+3** on `Neutron-0/rewind` (`ClaudeHookOutcome.{block_prompt, warning}`, `HookOutcome.warning`).
  - Fix 2 (`33bb1c4`): skip compile-time local `use` items (`hir::ItemKind::Use(..)`) inside function bodies (local `static` stays blocked). Unlocked **+1** exhaustive on `Spine` (`NodeStatus.can_transition_to`).
  - Fix 3 (`537d315`): exact Unicode `str::trim()` via `_str_trim` using the `rustc`-dumped 25-codepoint `White_Space` table (verified differentially against `rustc` on `\u{00A0}`, `\u{3000}`, `\u{0085}`, `\u{2003}`, `\u{FEFF}`, `\u{200B}`). Cleared `method:trim` across 39 functions; `LfsTrackingRules.track_pattern` then hit a separate harness blocker (`unsupported Blood literal type: std::string::String`).
- **Benchmark profiling (`366549a`):**
  - `sum_range_1000` (`57.86×`, `39.55 ms` vs `0.68 ms`): **Blood semantics/compiler**, not our lowering. Default `@overflow(trap)` blocks LLVM closed-form folding; with `@overflow(wrap)` Blood runs in `0.333 ms` (vs Rust `0.252 ms`), and with `black_box` blocking Rust closed-form the loop runs in `38.10 ms` (Rust) vs `36.95 ms` (Blood). Kept default checked overflow for trap parity.
  - `slice_prefix_64` (`4.49×` → **`1.45×`**, `6.23 ms` → **`1.91 ms`**): **our lowering**. Replaced byte-by-byte `while` loop with Blood native slice equality `a[0u64..n] == b` (and `a[(an - n)..an] == b` for `ends_with`), which compiles to SIMD `bcmp`.
  - Updated `scripts/rust_vs_blood_bench.py` to use a compiled Rust timer inside `tf-sandbox-clean:latest` (no `python3` required in image).
- **Coverage before → after (0 lost):**
  - **Primary set:** `57/5373` → **`61/5348`** (`27` exhaustive, `0` limited): `rewind` `10 → 13/274`, `Spine` `47 → 48/2301`, `Rustrict` `0/1330`, `Dex` `0/1443` (pinned clean `a337167`).
  - **Second set:** `11/195` → **`11/195`** (`4` exhaustive, `0` limited).
  - **Dev set (former Round 25 held-out):** `0` (4 done + 1 crash) → **`1/258`** (`fastrand 2.3.0::Rng.with_seed`, `0` crashes).
- **New held-out set (one-shot, 5 new pinned crates, NO converter changes):** **`3/506` verified** (`2` exhaustive, `0` limited, `0` crashes): `seahash 4.1.0` `3/37` (`SeaHasher.{default, new, with_seeds}`), `unicode-width 0.2.0` `0/40`, `subtle 2.6.1` `0/41`, `twox-hash 2.1.0` `0/231`, `byteorder 1.5.0` `0/157`.
- **Reports:** [round27_primary.json](reports/round27_primary.json), [round27_second_set.json](reports/round27_second_set.json), [round27_dev_set.json](reports/round27_dev_set.json), [round27_new_held_out.json](reports/round27_new_held_out.json), [round27_all_blockers.json](reports/round27_all_blockers.json), [benchmarks_rust_vs_blood.json](reports/benchmarks_rust_vs_blood.json).

## Round 26 (Stages 7 & 8: Evidence, Release & Assessment)
- **Stage 7 (Evidence & Release):**
  - Re-ran Rust (`rustc -O`) vs. Blood (`blood build --release`) benchmarks inside `--network=none` Docker (`scripts/rust_vs_blood_bench.py`, [benchmarks_rust_vs_blood.json](reports/benchmarks_rust_vs_blood.json)): `is_binary_content_4k` `0.66×`, `from_u8_algo` `0.26×`, `sum_range_1000` `51.58×` (slower), `slice_prefix_64` `4.49×` (slower).
  - Added `scripts/update_readme_from_reports.py` to generate README coverage (primary, second set, held-out set), Stage 1 audit, and benchmark tables directly from JSON reports.
  - Updated [docs/how-it-works.md](how-it-works.md) and verified `scripts/demo_60s.py` (`7.2s`).
  - Credits to `blood-anything` by `nazeeh111`, MIT license, and `THIRD_PARTY.md` / `CREDITS.md` notices preserved.
  - Draft PR opened from `rust-converter` to `main` (not merged).
- **Stage 8 (Assessment only):** Updated [docs/reports/next.md](reports/next.md) covering feasibility, design, risks, and unrealistic targets for Windows-only crates, `async`, filesystem effects, network effects, external crates, and FFI bridges.

## Round 25 (Stage 6: One-Shot Held-Out Evaluation)
- **Held-out set (5 new pinned crates, converter NOT modified):** **0 verified** (0 exhaustive, 0 limited; 4 completed at `0/200`, 1 crashed).
  - `crc32fast 1.4.2`: `0/47`
  - `siphasher 1.0.1`: `0/126`
  - `percent-encoding 2.3.1`: `0/21`
  - `itoa 1.0.14`: `0/6`
  - `fastrand 2.3.0`: **crashed** (`NameError: name 'known_types' is not defined` at `src/transfusion/rust_ir.py:441` inside `_collect_moved_locals`, a pre-existing bug where `_lower_expr` code for `try_op`/`closure`/`method_call` sits inside `_collect_moved_locals`).
- **Rule compliance:** Did NOT modify the converter for held-out crates or rerun them; recorded verbatim in `round25_held_out.json` (archived in git history).

## Round 24 (Stage 5: Whole Package)
- **Primary crates:** 57 verified (`Neutron-0/rewind` 10/274, `Spine` 47/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1468), 26 exhaustive, 0 tested-limited, 0 lost (converter source unchanged from Round 23).
- **Second test set:** 11/195 verified (`fnv 1.0.7` 4/4, `adler2 2.0.1` 5/16, `strsim 0.11.1` 2/39, `hex 0.4.3` 0/25, `semver 1.0.28` 0/111), 4 exhaustive, 0 tested-limited.
- **Whole-package verification:**
  - `port_crate` emits single `blood check`-clean, byte-for-byte deterministic Blood packages across all 4 tested real crates: `fnv` (`4/4`, 774 B), `adler2` (`5/16`, 736 B), `rewind` (`10/274`, 5997 B), `Spine/git-alternative` (`47/955`, 12223 B).
  - Added `tests/test_stage5_whole_package.py` (2/2 passed in `3.17s`): exercises `fnv` (`default` + `write` + `finish` + `with_key` against FNV-1a vectors) and `adler2` (`new` + `default` + `from_checksum` + `checksum` + `finish`) together as single compiled Blood packages, checks determinism, `--resume`, and SHA-256 source-tree immutability.
  - Clean-clone install test passed in an isolated venv (`transfusion 0.1.0`, `transfusion port fnv-1.0.7` -> `4/4, blood check: ok`); `docker build --check -f docker/Dockerfile.sandbox .` passed with 0 warnings.
- **Reports:** `round23_stage4.json` (archived in git history), `round23_stage4_second_set.json` (archived in git history)

## Round 23 (Stage 4: General Rust Coverage)
- **Primary crates:** **57 verified** (`Neutron-0/rewind` 10/274, `Spine` 47/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1468 at `a337167-dirty`), **26 exhaustive**, 0 tested-limited, **0 lost**.
- **Second test set:** **11/195 verified** (`fnv 1.0.7` 4/4, `adler2 2.0.1` 5/16, `strsim 0.11.1` 2/39, `hex 0.4.3` 0/25, `semver 1.0.28` 0/111), 4 exhaustive, 0 tested-limited.
- **Blood probes & changes:**
  - Probed Blood: `Box<T>` recursive enums compile and run natively; `str` has no `+` or `.push_str` (uses `s.push(more)` and `std.text.show(x)`); no `'outer:` loop labels; no built-in `VecDeque` or ordered `BTreeMap`.
  - Soundness fix: `src/transfusion/rustc_ir.rs` now emits loop/break/continue labels, and `src/transfusion/rust_ir.py` explicitly rejects labeled `break`/`continue` instead of silently lowering `break 'outer` to an inner `break`.
  - Added `String::with_capacity`, `str::push_str` (`s.push`), `str::to_owned`, `String::clear`, and `int`/`bool::to_string` (`std.text.show`).
  - Kept `VecDeque` and `BTreeMap`/`BTreeSet` honestly blocked.
  - Added `tests/test_rust_stage4_coverage.py` (positive string building/formatting + negative labeled-break/`VecDeque`/`BTreeMap` blocking).
- **Reports:** `round23_stage4.json` (archived in git history), `round23_stage4_second_set.json` (archived in git history)

## Round 22 (Stage 3: Unlock the Second Set)
- **Primary crates:** **57 verified** (`Neutron-0/rewind` 10/274, `Spine` **47**/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1443), **26 exhaustive**, 0 tested-limited, **0 lost**.
  - Unlocked (+3): `Spine/git-alternative::spine_config::RepositoryConfig.default`, `spine_migration::AttributionPolicy.default`, `spine_migration::ExtractionLimits.default`.
- **Second test set:** **11/195 verified** (`fnv 1.0.7` **4/4 = 100%**, `adler2 2.0.1` **5/16**, `strsim 0.11.1` **2/39**, `hex 0.4.3` 0/25, `semver 1.0.28` 0/111), **4 exhaustive**, 0 tested-limited, **0 `harness_blocker`s**.
  - Unlocked (+8): `fnv::{FnvHasher.default, FnvHasher.finish, FnvHasher.write}`, `adler2::{Adler32.new, Adler32.default, Adler32.finish}`, `strsim::{osa_distance, RowId.default}`.
- **Changes:**
  - `src/transfusion/rustc_ir.rs`: extract manual `impl Default` and `impl Hasher` trait impl methods (with `"trait"` tag for trait-qualified oracle calls); extract `PatKind::Range` (byte/char/int), `PatKind::Tuple`, `let` destructuring (`let_pat`), match guards, and skip local `const` item statements.
  - `src/transfusion/rust_ir.py`: normalize `usize`/`isize` in `_check_ty`; fix enum check in `_lower_pat` to use `parts[-2]` and support tuple/tuple-struct destructuring; lower `PatKind::Range` to Blood `if` guards and emit match guards; lower `Default::default()` to `T.default()` when custom `impl Default` exists; lower `for (i, x) in iter.enumerate()`, `chars().count()`, `slice.split_at()`, `std::cmp::min`/`max`, `int::from(bool)`, `std::vec::from_elem_global` (`vec![x; n]`), `std::mem::swap`, `char::MAX`, and exact 25-codepoint `char::is_whitespace` (dumped from `rustc`).
  - `src/transfusion/crate_port.py`: trait-qualified oracle calls (`<crate::T as Trait>::method(...)`); exclude trait methods from `_find_public_field_getters` so in-crate observation handles `FnvHasher`; pull `T.default` into `_slice_ir_for_target` when `Default::default()` is called.
  - Added `tests/test_rust_stage3_traits.py` (custom `Default`+`Hasher` in-crate verification, byte range patterns, match guards, `char::is_whitespace` positive + negative NBSP test, `split_at`).
  - Remaining raw pointers / `NonNull` / `unsafe` in `semver` stay blocked.
- **Reports:** `round22_stage3.json` (archived in git history), `round22_stage3c_second_set.json` (archived in git history)

## Round 21 (Stage 2: Private-Field Types)
- **Primary crates:** 54 verified (`Neutron-0/rewind` 10/274, `Spine` 44/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1443), 23 exhaustive, 0 tested-limited, 0 lost.
  - Unlocked: `Spine/git-alternative::spine_cluster::BoundedVecWriter.new` (+1 primary verified).
- **Second test set:** **3/195 verified** (`adler2 2.0.1` **2/16**, `fnv 1.0.7` **1/4**, `strsim 0.11.1` 0/39, `hex 0.4.3` 0/25, `semver 1.0.28` 0/111), **0 `harness_blocker`s remaining** (down from 3).
  - Unlocked: `adler2::Adler32.from_checksum`, `adler2::Adler32.checksum`, `fnv::FnvHasher.with_key`.
- **Changes:**
  - In-crate oracle harness in `src/transfusion/crate_port.py`: when private-field observation is needed (return values or `&mut` params lacking public getters), injects `#[cfg(test)] mod _tf_oracle_mod` into the disposable copy's `lib.rs` (handling `[lib] path` and root `lib.rs` like `fnv`) plus read-only `#[cfg(test)] pub(crate) fn _tf_fields_<S>` submodule observers, all restored verbatim in `finally`.
  - Constructor-recipe value building (`__ctor__` in `src/transfusion/port.py`, `_find_public_value_ctors` and recursive constructor slicing in `src/transfusion/crate_port.py`): private-field values are built exclusively through public constructors that preserve invariants, never arbitrary field values.
  - Added `verify_mut_method_sequences(...)` to execute multi-step `&mut self` call sequences from valid constructors and compare every return value plus every private field after each step.
  - Added `tests/test_rust_private_types.py` (positive + opaque no-ctor negative + private-field mutation negative + submodule observer restore).
- **Reports:** `round21_stage2.json` (archived in git history), `round21_stage2_second_set.json` (archived in git history)

## Round 20 (Stage 1: Audit Correctness)
- **Primary crates:** 53 verified (`Neutron-0/rewind` 10/274, `Spine` 43/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1443), 23 exhaustive, 0 tested-limited, 0 lost.
- **Second test set:** 0/195 (`adler2` 0/16, `fnv` 0/4, `strsim` 0/39, `hex` 0/25, `semver` 0/111). `Adler32.new` now accurately reports `unsupported custom impl Default for Adler32` instead of silently zero-initializing.
- **Dex count delta (1425 → 1443, tests 367 → 368):** `Dex` commit `ac6d88e` (`feat(conversations): add SQLite conversation persistence, IPC, and store sync`) added 18 production functions (10 in `src-tauri/src/commands/conversations.rs`, 8 in `src-tauri/src/storage/db.rs`) and 1 `#[test]` function (`conversation_crud_and_messages_round_trip`). Round 19 ran while those edits were uncommitted (so it logged HEAD `81d3ed9`). `scripts/crate_coverage.py` now appends `-dirty` when a crate repo has uncommitted changes.
- **Mutation audit (`scripts/audit_mutations.py`):**
  - Initial run found 7 surviving mutants across `is_binary_content`/`is_binary` (`8000` → `7999`), `FileMode.from_u32` (octal constants clipped to `[-100, 100]`), `GitTreeEntry.is_*` (missing string literal extraction), and `LfsPointer.is_lfs_pointer_bytes` (missing UTF-8 encoding of string literals for `&[u8]` inputs).
  - Fixed generally in `src/transfusion/port.py` and `src/transfusion/crate_port.py`: added `extract_ir_str_constants`/`extract_ir_bytes_constants`, clipped `near_c` against type bounds `[lo, hi]`, added `_MAX_BYTE_SLICE_CONST = 16384` with compact RLE `Vec<u8>` builders (hoisted to avoid Blood `view_escapes`), and encoded `str_consts` as UTF-8 `&[u8]` boundary inputs.
  - Final audit: **53/53 verified (`base_fail=0`), 97/97 mutants killed, 0 survived, 0 compile errors, 0 unmutated**.
- **Edge-case probe & differential fuzzer (`scripts/diff_fuzz_rust.py`):**
  - Found and fixed mixed-width shift RHS truncation (`1u8 << 256u64` → bounds-checked shift trapping `shift_out_of_bounds`), integer unary `!` lowering to Blood `~`, `f64` `NaN`/`inf`/`-inf`/`-0.0` literals and `.to_bits()`/`!=` oracle equality, `custom_default_types` blocking manual `impl Default` while allowing `#[derive(Default)]` (`!tcx.is_automatically_derived`), and method `mut_param`/`mut_shadows`.
  - Final 60-seed differential fuzz (`2026..2085`): **748 value matches, 132 trap/panic matches, 0 compile errors, 0 mismatches**.
- **Local CI:** `scripts/run_local_ci.py` passed (`347 tests`, `docker_skips=0`, including new `tests/test_rust_stage1_audit.py`).
- **Reports:** `round20_stage1.json` (archived in git history), `round20_stage1_second_set.json` (archived in git history), [stage1_mutation_audit.json](reports/stage1_mutation_audit.json), [stage1_fuzz_report.json](reports/stage1_fuzz_report.json)

## Round 19 (Priorities 1–3: `&mut`, `Default`, `Array`/`Repeat`, `char`/Byte Literals, `chars()`, `AsRef<[u8]>`, Endian Bytes)
- **Primary crates:** 53 verified (`Neutron-0/rewind` 10/274, `Spine` 43/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1443), 23 exhaustive, 0 tested-limited, 0 lost.
- **Unlocked:** `Spine/git-alternative::spine_artifact::{LfsPointer.is_lfs_pointer_bytes, LfsTrackingRules.new}`, `spine_migration::{GitOid.zero, GitOid.is_zero}`, and 1 more `Spine` function (+5 verified).
- **Changes:**
  - **Priority 1:** `&mut self` and `&mut T` parameter lowering (`mut` params + oracle mutated-state comparison), `Default::default()` lowering, `ExprKind::Array` and `ExprKind::Repeat`.
  - **Priority 2:** Byte (`b'A'`), byte-string (`b"..."`), and `char` literals, `str::chars()` UTF-8 decoder (`_str_chars`), `str::is_ascii()`, `str::eq_ignore_ascii_case()`, `char::is_ascii_*`.
  - **Priority 3:** `T: AsRef<[u8]>` monomorphization, `to_le_bytes`/`to_be_bytes`, `Vec::<T>::new`, `PatKind::Ref`, and `@overflow(wrap)` `wrapping_*` across all integer types.
- **Reports:** `round19.json` (archived in git history), `round19_second_set.json` (archived in git history)

## Round 18 (Phase 7: Future Scope Assessment)
- **Primary crates:** 48 verified (`Neutron-0/rewind` 10/274, `Spine` 38/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 21 exhaustive, 0 tested-limited, 0 lost.
- **Assessment:** Wrote [docs/reports/next.md](reports/next.md) covering requirements and realistic boundaries for Windows-only crates, `async`, filesystem, network, and external crates (assessment only, no code built).
- **Report:** `round18.json` (archived in git history)

## Round 17 (Phase 6: Evidence and Docs)
- **Primary crates:** 48 verified (`Neutron-0/rewind` 10/274, `Spine` 38/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 21 exhaustive, 0 tested-limited, 0 lost.
- **Evidence & Docs:**
  - Ran Rust (`rustc -O`) vs. Blood (`blood build --release`) benchmarks on verified functions in `--network=none` Docker (`scripts/rust_vs_blood_bench.py`, `docs/reports/benchmarks_rust_vs_blood.json`), reporting both faster (`0.70×`, `0.31×`) and slower (`45.02×`, `4.62×`) results.
  - Updated [README.md](../README.md) with `analyze`/`port` quick start, what works, limits, report-backed coverage tables, benchmark table, `blood-anything` (`nazeeh111`) credit, and license notices.
  - Updated [docs/how-it-works.md](how-it-works.md) in plain language.
  - Added 60-second live demo script (`scripts/demo_60s.py`, runs in 6.2s: analyze, convert, verify, and one blocked function).
- **Report:** `round17.json` (archived in git history)

## Round 16 (Phase 5: Usable Tool)
- **Primary crates:** 48 verified (`Neutron-0/rewind` 10/274, `Spine` 38/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 21 exhaustive, 0 tested-limited, 0 lost.
- **CLI & Packaging:**
  - Added `transfusion analyze <crate>` (`--no-cache`, `--partial-dir`, `--resume`, `--json`, `--agent`) reporting verified/convertible functions and blocked functions grouped by `project_loading`, `harness_blocker`, and `unsupported_feature`.
  - Extended `transfusion port <crate> --out DIR` (`--resume`, `--partial-dir`, `--no-cache`) to emit one `blood check`-verified Blood package (`package.blood`, `<crate>.blood`) plus `report.json` without ever touching the source crate.
  - Verified clean-clone install in an isolated temporary venv (`git clone`, `pip install --no-deps`, `transfusion --version`, `transfusion analyze`, `transfusion port`).
- **Report:** `round16.json` (archived in git history)

## Round 15 (Phase 4: Second Test Set)
- **Primary crates:** 48 verified (`Neutron-0/rewind` 10/274, `Spine` 38/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 21 exhaustive, 0 tested-limited, 0 lost.
- **Second test set (reported separately):** `adler2 2.0.1` (0/16), `fnv 1.0.7` (0/4), `strsim 0.11.1` (0/39), `hex 0.4.3` (0/25), `semver 1.0.28` (0/111).
  - Real generic blockers surfaced by the second test set: `&mut self` (`Adler32.write_slice`), `Default::default` (`Adler32.new`, `Default` generic impls), `str::chars()` (`strsim`), `AsRef`/`FromIterator`/`BufRead`/`Iterator`/`Hash` trait bounds, `NonZero<usize>` / `*mut u8` (`semver`), and private-field structs without public getters (`Adler32`, `FnvHasher`).
- **Generic fixes applied:**
  - Added temporary `[[bin]]` `_tf_oracle` manifest injection (restored in `finally`) in `src/transfusion/crate_port.py` for crates with `autobins = false` (such as `adler2`).
  - Added tuple types, tuple literals (`ExprKind::Tup`), and tuple field destructuring (`t.0`), plus integer-to-`f64` casts (`to_f64()`).
- **Reports:** `round15.json` (archived in git history), `round15_second_set.json` (archived in git history)

## Round 14 (Phase 3: Pure Logic)
- **State:** 48 verified (`Neutron-0/rewind` 10/274, `Spine` 38/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 21 exhaustive, 0 tested-limited, 0 lost.
- **Unlocked:** `Neutron-0/rewind::rewind::Manifest.total_size` and 1 additional `Spine` function (+2 verified).
- **Changes (3a-3g):**
  - **3a:** Local `const` / `assoc const` inline lowering, private associated helper calls, `std::hint::must_use`.
  - **3b:** `for` loops (`Range`, overflow-safe `RangeInclusive`, `Vec`/`&[T]`/`[T; N]`), `while`, `if let`, `let ... else`, `let _ = ...`.
  - **3c:** Closures (`PatKind::Ref` chains) and iterator pipelines (`map`, `filter`, `fold`, `any`, `all`, `find`, `sum`, `count`, `collect`).
  - **3d:** `Option` and `Result` combinators (`is_some`, `is_none`, `unwrap_or`, `unwrap_or_else`, `map`, `and_then`, `filter`, `or`, `or_else`, `ok_or`, `ok_or_else`, `is_ok`, `is_err`, `ok`, `err`, `map_err`) and `?` (`TryDesugar`), plus shared-ref `*`.
  - **3e:** Unicode-identical string ops (`starts_with`, `ends_with`, `contains`, `strip_prefix`, `strip_suffix`, `trim_ascii`, `as_bytes`, `as_str`, `to_string`, `String::new`). Blood's `.trim()` was proven ASCII-only (`\u{00A0}` differs from Rust), so `str::trim()` remains blocked.
  - **3f:** `Vec::with_capacity`, `pop`, `last`, `extend_from_slice`, `clone`, slice `starts_with`/`ends_with`. Blood's `Map.keys()` was proven insertion/hash-ordered rather than sorted, so `BTreeMap`/`BTreeSet` remain blocked.
  - **3g:** `impl Into<String>` / `T: Into<String>`, `From::from` / `.into()` on strings and widening integers, `MetaSized` skip.
- **Report:** `round14.json` (archived in git history)

## Round 13 (Phase 2: Test Harness)
- **State:** 46 verified (`Neutron-0/rewind` 9/274, `Spine` 37/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 20 exhaustive, 0 tested-limited, 0 lost.
- **Unlocked:** `Spine/git-alternative::spine_core::{ObjectId.from_bytes, Commit.primary_parent, Commit.merge_parent}` and `spine_migration::GitOid.from_bytes` (+4 verified).
- **Changes:**
  - Fixed `_find_public_field_getters` in `src/transfusion/crate_port.py` to recognize `addr_of` (`&self.0`) getters such as `ObjectId.as_bytes` and `GitOid.as_bytes`.
  - Fixed `_crate_rust_literal` to cast `u64`/`i64` literals via `as _` for `usize`/`isize` struct fields, and to reject non-tuple structs with private fields unless a public constructor exists.
  - Added tuple (`parse_tuple_type`) and `Map<K, V>` / `Set<T>` input generation and Blood/Rust oracle comparison across `rust_ir.py`, `port.py`, and `crate_port.py`.
  - Separated `harness_blocker` from `unsupported_feature` and `project_loading` in `grouped_errors`.
- **Report:** `round13.json` (archived in git history)

## Round 12 (Phase 1: Speed and Reliability)
- **State:** 42 verified (`Neutron-0/rewind` 9/274, `Spine` 33/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 20 exhaustive, 0 tested-limited, 0 lost.
- **Changes:**
  - Added safe deterministic caching in `src/transfusion/crate_port.py` (`eval_cache_key` keyed on crate label, stage-root source/manifest bytes, `PINNED_TOOLCHAIN`, Docker image ID, and converter source hash), plus per-function Rust oracle and Blood verification caches.
  - Added parallel crate-root evaluation (`--jobs`), partial per-crate-root saving (`--partial-dir`), `--resume`, and `--no-cache` in `scripts/crate_coverage.py`.
- **Measurements:**
  - Parallel uncached coverage: **561.4s** (down from ~17 min sequential).
  - Cached coverage: **8.9s**; `--resume` with 1 invalidated crate: **1.7s**.
  - Verified byte-for-byte equality across `round11.json`, `round12.json` (uncached parallel), cached run, and resumed run.
- **Report:** `round12.json` (archived in git history)
