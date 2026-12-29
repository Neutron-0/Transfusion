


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

[What is Transfusion?](#what-is-transfusion) Â· [What is Blood?](#what-is-blood) Â· [Demo](#transfusion-demonstration) Â· [Install](#installation) Â· [Quick start](#quick-start) Â· [Benchmarks](#benchmarks) Â· [Docs](llms.txt)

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
2. **Verify**: Compiles and executes generated Blood against the original implementation on generated edge cases, saved regressions, and fresh inputsâ€”shrinking any mismatch to a minimal counterexample.
3. **Measure**: Benchmarks paired native and WebAssembly runs with statistical confidence intervals so you only migrate hot paths that actually win.

The [verification path](docs/assets/hero-pipeline.svg) shows how the original and generated programs are compared. On [17 functions from seven open-source projects](docs/evidence.md#automatic-translation-of-upstream-functions), native and WebAssembly builds each matched **4,886 calls** to the originals.

---

## Transfusion demonstration

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/hero-mobile.svg">
  <img src="docs/assets/hero.svg" width="100%" alt="Captured Python source and generated Blood code">
</picture>

[Production guide](docs/demo-video.md) Â· [Generated voice provenance](docs/design/transfusion-film-v3.2-voice-provenance.md) Â· [Film QA](docs/design/review/transfusion-film-v3.2-final-audio-qa.md) Â· [Blood VM evidence](docs/assets/film-v3-vm-evidence.json)

The film follows a Python square function through translation, Blood VM execution, sampled comparison, a controlled defect, reduction and repair. Transfusion's reducer isolates input 1 from a failing input of 16. The [captured VM tests](docs/assets/film-v3-vm-evidence.json) record the results.

![Captured translation command, source, generated Blood and compiler typecheck](docs/assets/terminal.svg)

[Raw local capture](docs/assets/terminal-capture.json) Â· [Capture instructions](docs/demo-video.md#reproduce)

### Interactive offline Pixelmatch replay

**Both programs return 38. One writes 76 wrong bytes.** [Pixelmatch](https://github.com/mapbox/pixelmatch) counts changed pixels and paints them red; we deliberately swapped red and blue in the Blood port.

[![JavaScript paints a red 38. The broken Blood port paints a blue 38. Both return 38.](docs/assets/cover.svg)](src/transfusion/demo.html)

Run `transfusion demo` or open [`src/transfusion/demo.html`](src/transfusion/demo.html) offline to run JavaScript and both Blood Wasm builds in your browser:

1. Inspect `output[72]` (wrote **0** instead of **255**).
2. Click **Isolate one pixel** to see the [25-byte regression](examples/pixelmatch/regressions/mn-29be3e1594568fb0.json).
3. Click **Apply fix**, then **Full image** â€” all **768 bytes** match, and the repaired native/Wasm builds pass [26 upstream tests](evidence/upstream.tap). [Reproduce](docs/evidence.md#the-wrong-image) Â· [Port scope](examples/pixelmatch/SCOPE.md)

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

Pythonâ€™s `-21 % 14` returns `7`; the generated Blood loop uses `std.i64.rem_floor` to preserve exact Python semantics.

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

[Call from Python](docs/translation.md#call-a-verified-port-from-python) Â· [Call from Node](docs/translation.md#call-from-node) Â· [Translate a Python CLI](docs/translation.md#translate-a-python-command) Â· [Switch and roll back](docs/bridges.md#switch-and-roll-back)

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

`--agent` returns compact JSON with artifact paths, skipped items, regression paths, and a safe `next` command. For pasted snippets, use [MCP](docs/agents.md#optional-mcp-server) (`transfusion mcp`) or pipe stdin. [Agent quickstart](docs/agents.md) Â· [Machine contract](docs/agents.md#machine-contract) Â· [Portable skill](src/transfusion/skills/transfusion/SKILL.md)

---

## Benchmarks

Profile a workload from your project root (`transfusion go -- python3 workload.py`) to rank boundary candidates in `.transfusion/TASK.md`.

In [this Python command](examples/boundary/tasks.py), moving the loop and its helper together cut **150,000 calls** into Blood to **one**, yet Python still won due to boundary/startup overhead. Translating the [whole command](examples/boundary/standalone/port.blood) removed Python startup, printed the same `133085076`, and ran **27.82Ã— faster on Linux** and **8.17Ã— faster on macOS** (repeat: 29.19Ã— and 7.40Ã—).

The [automatic translation](docs/evidence.md#automatic-unicode-edit-distance) of Python edit distance reached **6.27Ã— on Linux** and **4.89Ã— on macOS** for 384 characters Ã— 16 calls on native builds.

Handwritten [Blood edit-distance library](examples/distance/port/edit.blood) (**first run / repeat**, median of 11 paired runs):

| Caller and workload | Target | Linux x64 | macOS arm64 |
| --- | --- | ---: | ---: |
| [Python](examples/distance/upstream/levenshtein_distance.py), 8 characters once | Native | 0.64Ã— / 0.66Ã— | 0.69Ã— / 0.69Ã— |
| Python, 128 characters Ã— 32 calls | Native | 2.07Ã— / 1.98Ã— | 2.00Ã— / 1.78Ã— |
| Python, 384 characters Ã— 16 calls | Native | **6.94Ã— / 6.97Ã—** | **6.31Ã— / 5.61Ã—** |
| [JavaScript](examples/distance/upstream/leven.mjs), 100,000 short comparisons | Native | 0.36Ã— / 0.35Ã— | 0.45Ã— / 0.44Ã— |
| Same JavaScript workload | Wasm | 0.26Ã— / 0.25Ã— | 0.37Ã— / 0.37Ã— |

![Median speedups and intervals for 16 calls. At 256 characters on macOS the median reached 2.13Ã—, but the interval crossed the threshold.](docs/assets/hosted.svg)

[Hosts and intervals](docs/evidence.md#hosted-results) Â· [462 timing pairs](evidence/repeat.json) Â· [Raw timings](evidence/application.json)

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

[Workflow guide](docs/workflow.md) Â· [Independent engineering audit](docs/INDEPENDENT_AUDIT.md) Â· [Design notes](docs/research.md)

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

Transfusion is released under the [MIT License](LICENSE). Bundled third-party sources, fonts, and upstream test inputs keep their own terms in [THIRD_PARTY.md](THIRD_PARTY.md). Project ancestry, external inspirations, and upstream media attribution are documented in [CREDITS.md](CREDITS.md).

[MIT](LICENSE) Â· [THIRD_PARTY.md](THIRD_PARTY.md) Â· [CREDITS.md](CREDITS.md) Â· [Contributing](CONTRIBUTING.md) Â· [Report a bug](https://github.com/Neutron-0/transfusion/issues)
