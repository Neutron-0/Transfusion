<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo.svg" width="380" alt="TRANSFUSION">
  </picture>
</h1>

<p align="center">
  Converts a subset of Rust command-line apps to Blood and checks the result.
</p>

<p align="center">
  <a href="https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml"><img src="https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml/badge.svg?branch=main&amp;event=push" alt="Migration checks"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-202328?style=flat-square" alt="MIT license"></a>
</p>

[Demo](#demo) · [Install](#install) · [Quick start](#quick-start) · [Results](#results) · [Limits](#limits) · [Credits](#credits) · [Docs](llms.txt)

---

## What it is

**Transfusion** translates supported Python, JavaScript, TypeScript, Rust, Go, C, and C++ code into [Blood](https://github.com/anomalyco/blood) (`0.0.25`) packages, verifies outputs differentially against the original (shrinking mismatches to minimal counterexamples), and benchmarks native and WebAssembly builds.

For Rust Cargo crates, it pairs deterministic `rustc_driver` HIR/typeck extraction ([rustc_ir.rs](src/transfusion/rustc_ir.rs)) with sandboxed `rustc` oracle recording and `blood check && blood test` inside `--network=none` Docker ([how it works](docs/how-it-works.md)). No AI is used, and source crates are never modified.

> [!WARNING]
> **Blood (`0.0.25`) is early pre-alpha.** Upstream notes ownership-checker gaps and unaudited crypto/TLS. **Do not use Blood in production.**

---

## Demo

- **60-second Rust-to-Blood demo** (converts `adimsaenko/eip55-checksum` end-to-end with `transfusion convert` and verifies the Blood build):
  ```sh
  python scripts/demo_60s.py
  ```
- **All-Blood CLI converter demo** (converts `text_wc` end-to-end and prints a structured blocker with `file:line`, reason, and suggested Rust rewrite):
  ```sh
  python scripts/demo_convert.py
  ```
- **Offline Pixelmatch replay**: run `transfusion demo` or open [`src/transfusion/demo.html`](src/transfusion/demo.html) to compare JavaScript against broken and fixed Blood Wasm builds (768 bytes matched, [26 upstream tests](evidence/upstream.tap), [scope](examples/pixelmatch/SCOPE.md)).
- **Videos** (remote GitHub assets): [Transfusion introduction](https://github.com/user-attachments/assets/f17c84d0-4df0-4e56-808c-46f45574318b) · [Official Blood introduction](https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681) (hosted by Anomaly Blood).

![Captured translation command, source, generated Blood and compiler typecheck](docs/assets/terminal.svg)

---

## Install

Requires Python 3.11+ (Windows, macOS, Linux). Native compilation requires [Blood 0.0.25 and Clang](docs/install.md#compile-ports); Rust crate verification uses `--network=none` Docker (`docker/Dockerfile.sandbox`).

```sh
uv tool install git+https://github.com/Neutron-0/transfusion.git
transfusion doctor
```

From a local checkout: `./bin/transfusion doctor` (POSIX) or `.\bin\transfusion.cmd doctor` (Windows PowerShell). Legacy `mnemo` commands and `.mnemo/` state remain supported (`transfusion migrate`).

---

## Quick start

**Whole-program std-only Rust CLI to all-Blood** (no Rust, bridge, or AI in output; runs in `--network=none` Docker):

```sh
transfusion convert path/to/cli-crate --out ./blood-app
# Blocked items print file:line, exact reason, and a suggested Rust rewrite.
```

**Rust Cargo crate** (read-only on source, verified in `--network=none` Docker):

```sh
transfusion analyze path/to/crate
transfusion port path/to/crate --out ./ported-blood
```

**Single file** (Python, JS/TS, Rust, Go, C/C++):

```sh
transfusion translate maths.py draft
transfusion verify draft
```

Useful extras: `transfusion go -- python3 workload.py` (profile & rank), `transfusion compare --cases inputs.jsonl -- ./orig ::: ./cand`, `transfusion http-compare --original 8000 --candidate 8001 --path /health`, `transfusion status --agent`, `transfusion mcp`. See [workflow guide](docs/workflow.md) and [agent contract](docs/agents.md).

---

## Results

### Pinned Crate Verification Coverage (Production Functions, `#[test]` Excluded)

Totals are generated from JSON reports by `scripts/update_readme_from_reports.py`. Every discovered function is verified against the original crate in `--network=none` Docker (in-crate `#[cfg(test)]` oracle with constructor recipes for private-field types):

**Primary set** ([docs/reports/round29_primary.json](docs/reports/round29_primary.json)): **95 verified**, **31 exhaustive**, **0 tested-limited**, **0 lost**.

| Crate | Pinned SHA | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
| `Neutron-0/rewind` | `81bc546` | `19 / 274` | `7` | `0` |
| `Neutron-0/Rustrict` | `6cf518e` | `0 / 1330` | `0` | `0` |
| `Spine` | `9e1672a` | `76 / 2301` | `24` | `0` |
| `Dex (src-tauri)` | `a337167` | `0 / 1443` | `0` | `0` |

**Second set** ([docs/reports/round29_second_set.json](docs/reports/round29_second_set.json)): **11 / 195 verified**, **4 exhaustive**, **0 tested-limited**.

| Crate | Verified / Total | Exhaustive | Limited |
| --- | ---: | ---: | ---: |
| `adler2 2.0.1` | `5 / 16` | `2` | `0` |
| `fnv 1.0.7` | `4 / 4` | `1` | `0` |
| `strsim 0.11.1` | `2 / 39` | `1` | `0` |
| `hex 0.4.3` | `0 / 25` | `0` | `0` |
| `semver 1.0.28` | `0 / 111` | `0` | `0` |

**Development set (former Round 25 held-out)** ([docs/reports/round29_dev_set.json](docs/reports/round29_dev_set.json)): **2 / 258 verified**, **0 exhaustive**, **0 tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
| `crc32fast 1.4.2` | `a97769d94dda` | `0 / 47` | `0` | `0` |
| `siphasher 1.0.1` | `56199f7ddabf` | `1 / 126` | `0` | `0` |
| `percent-encoding 2.3.1` | `e3148f504620` | `0 / 21` | `0` | `0` |
| `itoa 1.0.14` | `d75a2a4b1b19` | `0 / 6` | `0` | `0` |
| `fastrand 2.3.0` | `37909eebbb50` | `1 / 58` | `0` | `0` |

**Development set (former Round 27 held-out)** ([docs/reports/round27_new_held_out.json](docs/reports/round27_new_held_out.json)): **3 / 506 verified**, **2 exhaustive**, **0 tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
| `seahash 4.1.0` | `1c107b6f4780` | `3 / 37` | `2` | `0` |
| `unicode-width 0.2.0` | `1fc81956842c` | `0 / 40` | `0` | `0` |
| `subtle 2.6.1` | `13c2bddecc57` | `0 / 41` | `0` | `0` |
| `twox-hash 2.1.0` | `e7b17f197b30` | `0 / 231` | `0` | `0` |
| `byteorder 1.5.0` | `1fd0f2584146` | `0 / 157` | `0` | `0` |

**Held-out set (Round 28 Stage 5 one-shot, 5 new crates, converter not modified)** ([docs/reports/round28_held_out.json](docs/reports/round28_held_out.json)): **6 / 87 verified**, **6 exhaustive**, **0 tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Status |
| --- | --- | ---: | ---: | --- |
| `crc16 0.4.0` | `338089f42c42` | `0 / 9` | `0` | `completed` |
| `base32 1.0.0` | `54ba7e3f7e6b` | `0 / 23` | `0` | `completed` |
| `utf8-width 0.1.9` | `159a7cadce54` | `6 / 7` | `6` | `completed` |
| `wyhash 0.6.0` | `ca4d373340c4` | `0 / 47` | `0` | `completed` |
| `levenshtein 1.0.5` | `db13adb97ab5` | `0 / 1` | `0` | `completed` |

**Stage 1 audit** ([stage1_mutation_audit.json](docs/reports/stage1_mutation_audit.json), [stage1_fuzz_report.json](docs/reports/stage1_fuzz_report.json)): **136/136 mutants killed** (`survived=0` on 76 verified functions); **1371 fuzz values + 165 traps matched**, **0 mismatches** across 110 seeds.

### Verified Code Benchmarks: Rust vs. Blood `0.0.25` (`--network=none`, 7 paired runs)

Measured by `scripts/rust_vs_blood_bench.py` ([docs/reports/benchmarks_rust_vs_blood.json](docs/reports/benchmarks_rust_vs_blood.json)) comparing `rustc -O` vs. `blood build --release` inside `--network=none` Docker (including cases where Blood is slower):

| Benchmark | Iterations | Rust median | Blood median | Blood / Rust |
| --- | ---: | ---: | ---: | ---: |
| `is_binary_content_4k` | 50,000 | 40.60 ms | 28.38 ms | `0.70×` (Blood faster) |
| `from_u8_algo` | 5,000,000 | 7.28 ms | 2.13 ms | `0.29×` (Blood faster) |
| `sum_range_1000` | 200,000 | 0.70 ms | 39.41 ms | `56.26×` (Blood slower) |
| `slice_prefix_64` | 500,000 | 1.29 ms | 2.02 ms | `1.57×` (Blood slower) |
| `shift_pack_32` | 5,000,000 | 7.58 ms | 1.78 ms | `0.24×` (Blood faster) |

### Rust vs. Blood `0.0.25` Microbenchmarks (`--network=none`, `2 × 20` runs)

Full table and raw data: [docs/benchmarks-draft.md](docs/benchmarks-draft.md) · [benches/results.json](benches/results.json) · [docs/REPORT.md](docs/REPORT.md).

### Multi-language & Edit-Distance Evidence

- **Upstream translation**: [17 functions](docs/evidence.md#automatic-translation-of-upstream-functions) matched **4,886 calls** on native and Wasm.
- **Standalone Python command**: **27.82× faster on Linux** and **8.17× faster on macOS** (repeat: 29.19× and 7.40×; [application.json](evidence/application.json)).
- **Automatic Python edit distance** (384 chars × 16, native): **6.27× on Linux** and **4.89× on macOS** ([docs/evidence.md](docs/evidence.md#automatic-unicode-edit-distance)).
- **Handwritten Blood edit distance** (first / repeat, median of 11 pairs; [hosted.json](evidence/hosted.json), [repeat.json](evidence/repeat.json)):

| Workload | Target | Linux x64 | macOS arm64 |
| --- | --- | ---: | ---: |
| Python, 8 chars × 1 | Native | 0.64× / 0.66× | 0.69× / 0.69× |
| Python, 128 chars × 32 | Native | 2.07× / 1.98× | 2.00× / 1.78× |
| Python, 384 chars × 16 | Native | **6.94× / 6.97×** | **6.31× / 5.61×** |
| JavaScript (`leven`), 100,000 short | Native | 0.36× / 0.35× | 0.45× / 0.44× |
| JavaScript (`leven`), 100,000 short | Wasm | 0.26× / 0.25× | 0.37× / 0.37× |

---

## Limits

- **Whole-program CLI converter (`convert`)**: converts `std`-only synchronous Rust CLI crates using `env::args().skip(1)`, `io::stdin().read_to_string`, `fs::read_to_string`, `fs::write`, `println!`/`eprintln!`, and `process::exit` / `ExitCode` into standalone Blood packages (`5/5` internal apps, `100/100` whole-program differential fuzz cases matched: [cli_fuzz_report.json](docs/reports/cli_fuzz_report.json)). Real-world outside apps: **`4/15` dev** (`eip55-checksum`, `abidec-rs`, `keccak-selector`, `eip55-sum`; [outside_dev15_final_r2.json](docs/reports/outside_dev15_final_r2.json)) and **`0/5` on new apps** (one-shot, unchanged; [outside_held_out_final_r2.json](docs/reports/outside_held_out_final_r2.json)). Example: `transfusion convert .cache/outside_dev/adimsaenko__eip55-checksum --out ./eip55-blood` builds cleanly with `blood check`. What's unsupported: `Option<&mut T>` / returning `&mut T` (`Blood 0.0.25` has no `&mut` return type), `unsafe`/`extern "C"`, `async`, OS `Seek`/`sync_all`/`ReadDir`, unmonomorphized lifetime/trait-bound generics (`IntoIterator`, `BufRead`, `Iterator`), `u128` outside mini-std helpers, `BTreeMap`/`BTreeSet` in arbitrary generic types, and unsupported `format!` specifiers. Blocked items report `file:line`, reason, and a suggested Rust rewrite.
- **Rust-to-Blood (`analyze`/`port`)**: works on fixed-width scalars, tuples, structs, enums, exhaustive `match`, inherent `impl`s, loops/closures/iterators, `Option`/`Result`/`?`, Unicode-identical `str` ops (including exact `str::trim()`), `Vec`/slices, `HashMap`/`HashSet` order-independent ops, and `impl Into<String>` / `From` widening. Blocked with reason: `BTreeMap`/`BTreeSet`, `&mut` returns, interior mutability, pointer comparisons, labeled `break`/`continue`, `async`/`unsafe`/`extern`, unsupported trait bounds (`AsRef`, `Display`, `Iterator`), Windows-only Win32 crates, and OS/fs/net/DB/FFI calls. See [scope](docs/reports/scope.md) and [future scope](docs/reports/next.md).
- **Single-file 7-language mode**: static typed subsets only (no classes/exceptions in Python, no closures/async/DOM in JS/TS, no goroutines/interfaces/maps in Go, no pointer aliasing/templates in C/C++, loopback `GET`/`HEAD` only for `http-compare`).
- **Verification scope**: passing checks cover only sampled/exhaustive inputs, saved regressions, and declared effects; commands execute with your user permissions ([SECURITY.md](SECURITY.md)).

---

## Credits

Based on [blood-anything](https://github.com/nazeeh111/blood-anything) by [nazeeh111](https://github.com/nazeeh111) (common ancestry with `Neutron-0/mnemo`). Licensed under the [MIT License](LICENSE). Bundled third-party code, fonts, and Blood runtime notices retain their own terms in [THIRD_PARTY.md](THIRD_PARTY.md) and [demo/blood-notices/](demo/blood-notices/). Full ancestry and inspirations: [CREDITS.md](CREDITS.md).

[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Audit](docs/INDEPENDENT_AUDIT.md) · [Issues](https://github.com/Neutron-0/transfusion/issues)
