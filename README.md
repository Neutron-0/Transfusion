


<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo.svg" width="440" alt="TRANSFUSION">
  </picture>
</h1>

<p align="center">
  Translate supported functions to Blood and check their behavior against the original.
</p>

<p align="center">
  <a href="https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml"><img src="https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml/badge.svg?branch=main&amp;event=push" alt="Migration checks"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-202328?style=flat-square" alt="MIT license"></a>
</p>

[What is Transfusion?](#what-is-transfusion) · [What is Blood?](#what-is-blood) · [Demo](#transfusion-demonstration) · [Install](#installation) · [Quick start](#quick-start) · [Benchmarks](#benchmarks) · [Docs](llms.txt)

---

## What is Blood?

[Blood](https://github.com/anomalyco/blood) is a general-purpose systems programming language that compiles to native code and WebAssembly. Verified against the official upstream repository:

- **Compile-time memory safety**: Checks ownership at compile time with no garbage collector and no lifetime parameters.
- **Explicit algebraic effects**: Functions declare the services they use (such as file system or stdio via `needs { ... }`), and tests can swap handlers cleanly with `provide`.
- **Incremental checks & built-in verification**: `blood check` and `blood test` cache unchanged work, alongside property-based testing and finite model checking.
- **Structured concurrency & small Wasm**: Scoped tasks and compact WebAssembly output.

### Official Blood introduction video

> Upstream asset hosted by [Anomaly Blood](https://github.com/anomalyco/blood). Transfusion does not own, modify, or mirror this video.

https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681

Fallback link: [Watch the official Blood introduction video on GitHub](https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681)

> [!WARNING]
> **Blood (`0.0.25`) is early pre-alpha and will change significantly, with no backward compatibility before 1.0.**
> Upstream notes that the ownership checker has known gaps and that cryptography and TLS are unaudited. **Do not use Blood in production.**

---

## What is Transfusion?

**Blood** is the target programming language. **Transfusion** is the migration and verification toolkit that gets your existing code there safely:

1. **Translate**: Converts supported Python, JavaScript, TypeScript, Rust, Go, C, and C++ functions into readable, editable Blood packages without executing untrusted source code.
2. **Verify**: Compiles and executes generated Blood against the original implementation on generated edge cases, saved regressions, and fresh inputs—shrinking any mismatch to a minimal counterexample.
3. **Measure**: Benchmarks paired native and WebAssembly runs with statistical confidence intervals so you only migrate hot paths that actually win.

The [verification path](docs/assets/hero-pipeline.svg) shows how the original and generated programs are compared. On [17 functions from seven open-source projects](docs/evidence.md#automatic-translation-of-upstream-functions), native and WebAssembly builds each matched **4,886 calls** to the originals.

---

## Transfusion demonstration

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/hero-mobile.svg">
  <img src="docs/assets/hero.svg" width="100%" alt="Captured Python source and generated Blood code">
</picture>

[Production guide](docs/demo-video.md) · [Generated voice provenance](docs/design/transfusion-film-v3.2-voice-provenance.md) · [Film QA](docs/design/review/transfusion-film-v3.2-final-audio-qa.md) · [Blood VM evidence](docs/assets/film-v3-vm-evidence.json)

The film follows a Python square function through translation, Blood VM execution, sampled comparison, a controlled defect, reduction and repair. Transfusion's reducer isolates input 1 from a failing input of 16. The [captured VM tests](docs/assets/film-v3-vm-evidence.json) record the results.

![Captured translation command, source, generated Blood and compiler typecheck](docs/assets/terminal.svg)

[Raw local capture](docs/assets/terminal-capture.json) · [Capture instructions](docs/demo-video.md#reproduce)

### Interactive offline Pixelmatch replay

**Both programs return 38. One writes 76 wrong bytes.** [Pixelmatch](https://github.com/mapbox/pixelmatch) counts changed pixels and paints them red; we deliberately swapped red and blue in the Blood port.

[![JavaScript paints a red 38. The broken Blood port paints a blue 38. Both return 38.](docs/assets/cover.svg)](src/transfusion/demo.html)

Run `transfusion demo` or open [`src/transfusion/demo.html`](src/transfusion/demo.html) offline to run JavaScript and both Blood Wasm builds in your browser:

1. Inspect `output[72]` (wrote **0** instead of **255**).
2. Click **Isolate one pixel** to see the [25-byte regression](examples/pixelmatch/regressions/mn-29be3e1594568fb0.json).
3. Click **Apply fix**, then **Full image** — all **768 bytes** match, and the repaired native/Wasm builds pass [26 upstream tests](evidence/upstream.tap). [Reproduce](docs/evidence.md#the-wrong-image) · [Port scope](examples/pixelmatch/SCOPE.md)

### Transfusion introduction

https://github.com/user-attachments/assets/f17c84d0-4df0-4e56-808c-46f45574318b

---

## Installation

Use [uv](https://github.com/astral-sh/uv) with Python 3.11+ on Windows, macOS, or Linux:

```sh
uv tool install git+https://github.com/Neutron-0/transfusion.git
transfusion doctor
```

From a local checkout:

- **POSIX (macOS / Linux):** `./bin/transfusion doctor`
- **Windows (PowerShell):** `.\bin\transfusion.cmd doctor`

Existing `mnemo` commands and `.mnemo/` state remain supported via compatibility aliases and `transfusion migrate`. [Full installation and toolchain guide](docs/install.md)

---

## Quick start

### PowerShell (Windows)

```powershell
@'
def gcd(a: int, b: int) -> int:
    while b != 0:
        a, b = b, a % b
    return abs(a)
'@ | Set-Content maths.py -Encoding UTF8

.\bin\transfusion.cmd translate maths.py draft
Get-Content draft\port\port.blood
```

### POSIX Shell (macOS / Linux)

```sh
cat > maths.py <<'PY'
def gcd(a: int, b: int) -> int:
    while b != 0:
        a, b = b, a % b
    return abs(a)
PY
./bin/transfusion translate maths.py draft
cat draft/port/port.blood
```

Python’s `-21 % 14` returns `7`; the generated Blood loop uses `std.i64.rem_floor` to preserve exact Python semantics.

---

## Verification capabilities

With [Blood 0.0.25 and Clang](docs/install.md#compile-ports) installed, verify generated Blood against the trusted original (add `--target both` for WebAssembly):

```sh
transfusion verify draft
```

Shadow mode returns the original answer and reports any difference, revoking the pass until repaired. You can also compare any two executables or loopback HTTP endpoints directly:

```sh
transfusion compare --cases inputs.jsonl -- ./original ::: ./candidate
transfusion http-compare --original 8000 --candidate 8001 --path /health
```

[Call from Python](docs/translation.md#call-a-verified-port-from-python) · [Call from Node](docs/translation.md#call-from-node) · [Translate a Python CLI](docs/translation.md#translate-a-python-command) · [Switch and roll back](docs/bridges.md#switch-and-roll-back)

---

## Supported language subsets

Pass a file, directory, or `Cargo.toml`. Select specific functions with `-f NAME`. Blocked functions become non-exported trapping `TODO` stubs so partial packages still compile; unsupported Rust structs and enums are reported as `skipped` in `translation.json`. Add `--strict` to fail on partial output.

| Language / Mode | Supported subset | Honest limitations |
| --- | --- | --- |
| **Python** | Unicode strings, integer lists, loops, local helpers | No classes, exceptions, or dynamic typing |
| **JavaScript / TypeScript** | Arithmetic, branches, byte reductions, named imports | No closures over heap state or async/DOM |
| **Rust** | Fixed-width scalars, `&[u8]` slices, `for` ranges, tuple `let`, byte iterators (`filter`, `skip`, `take`, `map`, `sum`, `product`, `fold`, `count`, `any`, `all`), scalar macros (`assert*`, `matches!`, `dbg!`, `panic!`) | Structs, enums, traits, generics, `Option`/`Result`, and `format!`/`println!` are not lowered (reported as `skipped` or `TODO` stubs) |
| **Go** | Fixed-width scalars, slice reads, loops, local functions | No goroutines, interfaces, or maps |
| **C / C++** | Free functions, typed locals, counted loops | No arbitrary pointer aliasing or templates |
| **Executables & HTTP** | Differential comparison of stdin/stdout/stderr/exit/file effects, plus loopback HTTP `GET`/`HEAD` (`http-compare`) | Side-effect-free `GET`/`HEAD` only for HTTP; no `Content-Encoding` |

Our [seven-language test](scripts/translations.py) translated 21 functions into one package; all 608 inputs matched across 19 exports on native and Wasm. See [both Python edit-distance functions](docs/evidence.md#automatic-unicode-edit-distance) and the [Go standard-library replay](evidence/go-stdlib.json). [Competitive feature matrix](docs/FEATURE_MATRIX.md)

---

## Agent and MCP integration

```sh
transfusion skill all     # installs project-local skills for codex, claude, opencode
transfusion status --agent
```

`--agent` returns compact JSON with artifact paths, skipped items, regression paths, and a safe `next` command. For pasted snippets, use [MCP](docs/agents.md#optional-mcp-server) (`transfusion mcp`) or pipe stdin. [Agent quickstart](docs/agents.md) · [Machine contract](docs/agents.md#machine-contract) · [Portable skill](src/transfusion/skills/transfusion/SKILL.md)

---

## Benchmarks

Profile a workload from your project root (`transfusion go -- python3 workload.py`) to rank boundary candidates in `.transfusion/TASK.md`.

In [this Python command](examples/boundary/tasks.py), moving the loop and its helper together cut **150,000 calls** into Blood to **one**, yet Python still won due to boundary/startup overhead. Translating the [whole command](examples/boundary/standalone/port.blood) removed Python startup, printed the same `133085076`, and ran **27.82× faster on Linux** and **8.17× faster on macOS** (repeat: 29.19× and 7.40×).

The [automatic translation](docs/evidence.md#automatic-unicode-edit-distance) of Python edit distance reached **6.27× on Linux** and **4.89× on macOS** for 384 characters × 16 calls on native builds.

Handwritten [Blood edit-distance library](examples/distance/port/edit.blood) (**first run / repeat**, median of 11 paired runs):

| Caller and workload | Target | Linux x64 | macOS arm64 |
| --- | --- | ---: | ---: |
| [Python](examples/distance/upstream/levenshtein_distance.py), 8 characters once | Native | 0.64× / 0.66× | 0.69× / 0.69× |
| Python, 128 characters × 32 calls | Native | 2.07× / 1.98× | 2.00× / 1.78× |
| Python, 384 characters × 16 calls | Native | **6.94× / 6.97×** | **6.31× / 5.61×** |
| [JavaScript](examples/distance/upstream/leven.mjs), 100,000 short comparisons | Native | 0.36× / 0.35× | 0.45× / 0.44× |
| Same JavaScript workload | Wasm | 0.26× / 0.25× | 0.37× / 0.37× |

![Median speedups and intervals for 16 calls. At 256 characters on macOS the median reached 2.13×, but the interval crossed the threshold.](docs/assets/hosted.svg)

[Hosts and intervals](docs/evidence.md#hosted-results) · [462 timing pairs](evidence/repeat.json) · [Raw timings](evidence/application.json)

---

## Rust-to-Blood (`transfusion analyze` & `transfusion port`, `--network=none` Sandbox)

For Rust Cargo crates, Transfusion pairs deterministic `rustc_driver` HIR/typeck extraction ([rustc_ir.rs](src/transfusion/rustc_ir.rs)) with sandboxed `rustc` oracle recording and `blood check && blood test` verification inside `--network=none` Docker ([how it works](docs/how-it-works.md)). No AI is used, and the source crate is never modified.

```bash
transfusion analyze path/to/crate
transfusion port path/to/crate --out ./ported-blood
# 60-second live demo (analyze, convert, verify, and one blocked function):
python scripts/demo_60s.py
```

- **What works**: fixed-width scalars, tuples, named and tuple `struct`s, `enum`s, exhaustive `match`, inherent `impl` methods, private helpers and constants, `for`/`while`/`loop`/`if let`/`let else`/ranges, closures and iterators (`map`, `filter`, `fold`, `any`, `all`, `find`, `sum`, `count`, `collect`), `Option`/`Result` combinators and `?`, Unicode-identical `str` ops (`starts_with`, `ends_with`, `contains`, `strip_prefix`, `strip_suffix`, `trim_ascii`, `as_bytes`), `Vec`/slice ops, `HashMap`/`HashSet` order-independent ops, and `impl Into<String>` / `From` widening.
- **Limits (blocked with reason)**: `str::trim()` (Blood's `.trim()` is ASCII-only on `\u{00A0}`), `BTreeMap`/`BTreeSet` (Blood `Map` is not sorted), `&mut` returns, interior mutability, pointer comparisons, `async`/`unsafe`/`extern`, unsupported trait bounds (`AsRef`, `Default`, `Display`, `Iterator`), and OS/filesystem/network/DB/FFI calls.

### Pinned Crate Verification Coverage (Production Functions, `#[test]` Excluded)

Totals are generated from JSON reports by `scripts/update_readme_from_reports.py`. Every discovered function is verified against the original crate in `--network=none` Docker (in-crate `#[cfg(test)]` oracle with constructor recipes for private-field types):

**Primary set** ([docs/reports/round27_primary.json](docs/reports/round27_primary.json)): **61 verified**, **27 exhaustive**, **0 tested-limited**, **0 lost**.

| Crate | Pinned SHA | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
| `Neutron-0/rewind` | `81bc546` | `13 / 274` | `7` | `0` |
| `Neutron-0/Rustrict` | `6cf518e` | `0 / 1330` | `0` | `0` |
| `Spine` | `9e1672a` | `48 / 2301` | `20` | `0` |
| `Dex (src-tauri)` | `a337167` | `0 / 1443` | `0` | `0` |

**Second set** ([docs/reports/round27_second_set.json](docs/reports/round27_second_set.json)): **11 / 195 verified**, **4 exhaustive**, **0 tested-limited**.

| Crate | Verified / Total | Exhaustive | Limited |
| --- | ---: | ---: | ---: |
| `adler2 2.0.1` | `5 / 16` | `2` | `0` |
| `fnv 1.0.7` | `4 / 4` | `1` | `0` |
| `strsim 0.11.1` | `2 / 39` | `1` | `0` |
| `hex 0.4.3` | `0 / 25` | `0` | `0` |
| `semver 1.0.28` | `0 / 111` | `0` | `0` |

**Development set (former Round 25 held-out)** ([docs/reports/round27_dev_set.json](docs/reports/round27_dev_set.json)): **1 / 258 verified**, **0 exhaustive**, **0 tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
| `crc32fast 1.4.2` | `a97769d94dda` | `0 / 47` | `0` | `0` |
| `siphasher 1.0.1` | `56199f7ddabf` | `0 / 126` | `0` | `0` |
| `percent-encoding 2.3.1` | `e3148f504620` | `0 / 21` | `0` | `0` |
| `itoa 1.0.14` | `d75a2a4b1b19` | `0 / 6` | `0` | `0` |
| `fastrand 2.3.0` | `37909eebbb50` | `1 / 58` | `0` | `0` |

**Held-out set (Round 27 one-shot, 5 new crates, converter not modified)** ([docs/reports/round27_new_held_out.json](docs/reports/round27_new_held_out.json)): **3 / 506 verified**, **2 exhaustive**, **0 tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Status |
| --- | --- | ---: | ---: | --- |
| `seahash 4.1.0` | `1c107b6f4780` | `3 / 37` | `2` | `completed` |
| `unicode-width 0.2.0` | `1fc81956842c` | `0 / 40` | `0` | `completed` |
| `subtle 2.6.1` | `13c2bddecc57` | `0 / 41` | `0` | `completed` |
| `twox-hash 2.1.0` | `e7b17f197b30` | `0 / 231` | `0` | `completed` |
| `byteorder 1.5.0` | `1fd0f2584146` | `0 / 157` | `0` | `completed` |

**Stage 1 audit** ([stage1_mutation_audit.json](docs/reports/stage1_mutation_audit.json), [stage1_fuzz_report.json](docs/reports/stage1_fuzz_report.json)): **97/97 mutants killed** (`survived=0` on 53 verified functions); **748 fuzz values + 132 traps matched**, **0 mismatches** across 60 seeds.

### Verified Code Benchmarks: Rust vs. Blood `0.0.25` (`--network=none`, 7 paired runs)

Measured by `scripts/rust_vs_blood_bench.py` ([docs/reports/benchmarks_rust_vs_blood.json](docs/reports/benchmarks_rust_vs_blood.json)) comparing `rustc -O` vs. `blood build --release` inside `--network=none` Docker (including cases where Blood is slower):

| Benchmark | Iterations | Rust median | Blood median | Blood / Rust |
| --- | ---: | ---: | ---: | ---: |
| `is_binary_content_4k` | 50,000 | 41.23 ms | 28.88 ms | `0.70×` (Blood faster) |
| `from_u8_algo` | 5,000,000 | 7.35 ms | 1.88 ms | `0.26×` (Blood faster) |
| `sum_range_1000` | 200,000 | 0.68 ms | 39.55 ms | `57.86×` (Blood slower) |
| `slice_prefix_64` | 500,000 | 1.31 ms | 1.91 ms | `1.45×` (Blood slower) |

### Rust vs. Blood `0.0.25` Microbenchmarks (`--network=none`, `2 × 20` runs)

CPU: `Intel(R) Core(TM) i7-14700F` (`16` vCPUs). `rustc 1.103.0-nightly` (`-C opt-level=3 -C overflow-checks=yes`) vs. `blood 0.0.25` (`--release --opt 3`), both stripped with `strip --strip-all`. Full table and raw JSON: [docs/benchmarks-draft.md](docs/benchmarks-draft.md) · [benches/results.json](benches/results.json).

| Microbenchmark | Rust median (IQR) | Blood median (IQR) | Ratio (R/B) | Verdict |
| --- | ---: | ---: | ---: | --- |
| `empty` (startup) | 2.38 ms (0.25) | 1.70 ms (0.33) | 1.40× | `blood_faster` |
| `gcd` | 601.88 ms (5.58) | 600.61 ms (8.09) | 1.00× | `tie` |
| `collatz` | 747.56 ms (2.35) | 699.07 ms (5.56) | 1.07× | `blood_faster` |
| `prime_count` | 608.70 ms (5.23) | 607.64 ms (3.14) | 1.00× | `tie` |
| `fixed_point` | 591.49 ms (4.83) | 607.72 ms (3.84) | 0.97× | **`blood_slower`** |
| `struct_sim` | 574.25 ms (3.20) | 578.45 ms (5.52) | 0.99× | `tie` |
| `enum_fsm` | 552.09 ms (4.79) | 1464.65 ms (7.72) | 0.38× | **`blood_slower`** |

*(Blood is slower on `enum_fsm` because `0.0.25` passes 16-byte enums by `ptr` stack slot with `memcpy` and does not inline `next_state`; see [docs/REPORT.md](docs/REPORT.md).)*

---

## Architecture

| Component | Purpose |
| --- | --- |
| `src/transfusion/translate*.py` | Static 7-language lowering, dependency discovery, Rust scalar/macro/iterator frontend, Blood emitter |
| `src/transfusion/session.py`, `cases.py` | Sealed recording, differential verification, failure shrinking, `tf-*` / `mn-*` regression replay |
| `src/transfusion/process.py`, `bench.py` | Bounded cross-platform process runner (POSIX `wait4` / Windows `ctypes` metrics) and paired benchmarks |
| `src/transfusion/build.py`, `bindings.py` | Native & Wasm Blood compilation, C/Python/Node-API bridges, `abi.json` artifact verification |
| `src/transfusion/agent.py`, `mcp.py`, `status.py` | Compact `--agent` JSON contract, read-only resume, stdio MCP server |
| `src/transfusion/http_compare.py` | Loopback HTTP differential comparator and canary proxy for `GET`/`HEAD` routes |

[Workflow guide](docs/workflow.md) · [Independent engineering audit](docs/INDEPENDENT_AUDIT.md) · [Design notes](docs/research.md)

---

## Windows

Transfusion runs natively in Windows PowerShell (Python 3.11+, Node 24/26):

```powershell
.\bin\transfusion.cmd --version
.\bin\transfusion.cmd doctor
python -m unittest discover -s tests
```

- `blood.exe 0.0.25` supports `blood check` on generated Blood packages on Windows.
- Native binary compilation on Windows requires Clang and the Windows SDK/MSVC linker; without them, static translation, `blood check`, Node/Wasm adapters, profiling, and command/HTTP differential testing all work natively.
- Existing `.mnemo/` and `mnemo.json` projects can be resumed directly or upgraded with `.\bin\transfusion.cmd migrate`.

---

## Security and limitations

Commands execute with your user permissions. Review recorded baselines for sensitive data before sharing. Blood is pre-alpha (`0.0.25`); a passing verification covers only the sampled inputs, regressions, and declared file effects. [Security policy](SECURITY.md)

---

## Credits and third-party acknowledgements

Based on [blood-anything](https://github.com/nazeeh111/blood-anything) by [nazeeh111](https://github.com/nazeeh111). Transfusion is released under the [MIT License](LICENSE). Bundled third-party sources, fonts, and upstream test inputs keep their own terms in [THIRD_PARTY.md](THIRD_PARTY.md). Project ancestry, external inspirations, and upstream media attribution are documented in [CREDITS.md](CREDITS.md).

[MIT](LICENSE) · [THIRD_PARTY.md](THIRD_PARTY.md) · [CREDITS.md](CREDITS.md) · [Contributing](CONTRIBUTING.md) · [Report a bug](https://github.com/Neutron-0/transfusion/issues)
