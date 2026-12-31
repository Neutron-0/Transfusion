# Scope Analysis: Pure-Logic Target & Blockers (`round7.json` + Transitive IR)

**Branch:** `rust-converter`  
**Mode:** Analysis only (no converter features added).  
**Sources:** historical snapshot `round7.json` (in git history), fresh offline `rustc_ir` dumps for `Neutron-0/rewind` (2 IR files) and `Spine/git-alternative` (25 IR files), and source-level inspection of short-circuited generic/lifetime items.

---

## 1. Accounting Summary (All 4 Current Crates)

`round7.json` reports **5,330** production functions across 4 crates (**38 verified**, **5,292 blocked**):

| Crate | Verified | Blocked (IR analyzed) | Project-loading / not compiled | Total |
|---|---:|---:|---:|---:|
| `Neutron-0/rewind` | 8 | 238 | 28 (`cfg`/bench/example) | 274 |
| `Neutron-0/Rustrict` | 0 | 0 | 1,330 (Windows-only compile guard) | 1,330 |
| `Spine` | 30 | 723 (`git-alternative`) | 1,346 (`backend`: `sqlx 0.7.4` / `nightly-2026-12-20` `E0277`) + 202 (`cfg`/not compiled) | 2,301 |
| `Dex (src-tauri)` | 0 | 0 | 1,425 (`E0433`: `Win32` in `windows`) | 1,425 |
| **Total** | **38** | **961** | **4,331** | **5,330** |

> **Note:** `round7.json` lists **214** `"not compiled in Linux --lib/--bins target (cfg/bench/example)"` items across the workspace (the difference vs. the 230 above comes from 16 items deduplicated between lib/bin IR files). Total IR items inspected: **999** (38 verified + 961 blocked).

---

## 2. Classification of Blocked Functions (Transitive Closure)

For each of the **961** blocked IR functions/methods, we walked its receiver type, parameter/return types, reachable structs/enums, and called helper functions/methods, then inspected the Rust source for items short-circuited by `rustc_ir` (e.g., `AsRef<Path>`, `lifetime`-parameterized impls):

| Classification | Count | Breakdown |
|---|---:|---|
| **Pure logic (blocked, convertible in principle)** | **134** | `Neutron-0/rewind`: **14**, `Spine/git-alternative`: **120** |
| **Non-pure (IR-analyzed)** | **823** | `Neutron-0/rewind`: **224**, `Spine/git-alternative`: **599** |
| **Unclear (IR-analyzed)** | **4** | `spine_artifact::LfsPointer.new`, `spine_cluster::FencingToken.new`, `spine_core::ObjectId.from_bytes`, `spine_migration::GitOid.from_bytes` |
| **Not IR-analyzed (project loading)** | **4,101** | `Rustrict` 1,330 (OS/Windows), `Dex` 1,425 (OS/Win32), `Spine/backend` 1,346 (upstream `sqlx` `E0277`) |
| **Not compiled on Linux `--lib/--bins`** | **214** | `cfg`/bench/example targets |

Multi-label non-pure reasons among the **823** non-pure IR functions (including the **32** `trait_bound:AsRef` functions verified from source as `AsRef<Path>` filesystem helpers):

- `fs` (`Path`, `PathBuf`, `std::fs`, `std::io`, `Read`/`Write`, `ObjectStore`, `AsRef<Path>`, DB/journal/repo types): **640**
- `external_crate` (`serde_json`, `ed25519_dalek`, `sha2`, `blake3`, `regex`, `chrono`, `uuid`, `rusqlite`, `anyhow`, etc.): **350**
- `os` (`std::env`, `std::process`, `std::thread`, `SystemTime`/`Instant`, `Mutex`/`RwLock`/`Arc`, `OsStr`): **192**
- `async` (`async fn`, `.await`, `Future`, `tokio`): **62**
- `network` (`std::net`, `reqwest`, `hyper`, RPC/client types): **29**

### Realistic Pure-Logic Target

- **Currently verified:** **38**
- **Blocked pure logic (IR-verified):** **134**
- **Realistic target across current Linux-loadable crates:** **172** (`38 + 134` out of 999 IR items; **17.2%** of IR functions, **3.2%** of all 5,330 functions).

*(Top remaining blockers across the 134 pure functions: `Vec` 74, slice `&[T]` 38, `private_fn` 25, `Set` 15, `str` ops 14, `Map` 11, `trait_bound:Into` 6, tuples/struct types 3–2 each, literals/stmts 2 each.)*

---

## 3. Top 3 Pure-Logic Feature Sets (Exact Unlock Counts)

Derived by requiring **every** transitive blocker of a function (excluding `receiver_blocked:X` when its field blockers are already enumerated) to be covered:

### 1. Core Collections (`Vec<T>`, slices `&[T]`, `HashMap`/`BTreeMap`, `HashSet`/`BTreeSet`)
- **Unlocks:** **45** standalone (cumulative: **45**)
- **5 examples:**
  1. `rewind::DoctorReport.format_human`
  2. `rewind::Manifest.as_map`
  3. `rewind::Manifest.file_count`
  4. `rewind::Manifest.find_entry`
  5. `rewind::Manifest.new`

### 2. String Operations (`&str` return expressions, `trim`, `chars`, `starts_with`, `strip_prefix`, `to_string`, etc.)
- **Unlocks:** **4** standalone (**+7** marginal on top of Collections; cumulative: **52**)
- **5 examples (newly unlocked over Collections):**
  1. `spine_artifact::LfsPointer.encode`
  2. `spine_cli::ops_credentials::mask_token`
  3. `spine_cluster::BranchProtectionRule.matches`
  4. `spine_merge::merge_3way_text`
  5. `spine_migration::GitOid.to_hex`

### 3. Pure Trait Bounds (`Into`, `MetaSized`, `From`) — *or* Private Helper Lowering
- **Pure trait bounds (`Into` / `MetaSized` / `From`):** **7** standalone (cumulative with 1+2: **59**)
  1. `rewind::ClaudeHookOutcome.allow`
  2. `rewind::ClaudeHookOutcome.block_prompt`
  3. `rewind::ClaudeHookOutcome.warning`
  4. `rewind::HookOutcome.allow`
  5. `rewind::HookOutcome.block_prompt`
- *(Alternative #3 by marginal gain on top of Collections + Strings: **Private helpers / internal lowering**, **0** standalone but **+14** marginal → cumulative **66**; e.g., `spine_diff::find_middle_snake`, `spine_diff::myers_diff_slice`, `spine_merge::diff_ops_to_hunks`, `spine_workflow::JobDag.detect_cycles`, `spine_workflow::WorkflowParser.strip_quotes`.)*

Combined (Collections + Strings + Private helpers + `Into`/`MetaSized`/`From`): **73 / 134** blocked pure functions (**54.5%** of pure-logic target).

---

## 4. Recommended Second Test Set (5 Small Public Pure-Logic Rust Crates)

Pinned to exact current stable versions from `crates.io` (all **0 required runtime dependencies**, no OS/filesystem/network/async; do **not** replace the current four crates):

| Crate | Pinned Version | Required Deps | Repository | Pure-Logic Focus |
|---|---:|---|---|---|
| `adler2` | `2.0.1` | none (optional: `rustc-std-workspace-core`) | https://github.com/oyvindln/adler2 | Adler-32 checksum, integer/slice loops |
| `fnv` | `1.0.7` | none | https://github.com/servo/rust-fnv | FNV-1a hash function, pure bitwise `u64` math |
| `strsim` | `0.11.1` | none | https://github.com/rapidfuzz/strsim-rs | Hamming, Levenshtein, OSA, Jaro string metrics |
| `hex` | `0.4.3` | none (optional: `serde`) | https://github.com/KokaKiwi/rust-hex | Hex encoding/decoding, byte/string conversions |
| `semver` | `1.0.28` | none (optional: `serde`, `serde_core`) | https://github.com/dtolnay/semver | SemVer parser/comparator, pure structs & enums |

---

## 5. Methodology & Limitations

- All 27 IR JSON files (`rewind`: 2, `Spine/git-alternative`: 25) were extracted offline (`--network=none`) via the existing `rustc_ir.rs` wrapper under pinned `nightly-2026-12-20`.
- Per-function full blocker lists (including transitive types/helpers/methods and raw `rustc_ir` reasons) were recorded and cross-checked with source-file scanning for short-circuited items; the 32 `AsRef<Path>` functions were manually audited and moved from `pure_logic` to `non_pure (fs)`.
- `Neutron-0/Rustrict`, `Dex (src-tauri)`, and `Spine/github-alternative/backend` fail before IR generation; some helper functions inside those crates may be pure internally, so **134** is the verified lower-bound pure-logic backlog among Linux-compilable crates.
