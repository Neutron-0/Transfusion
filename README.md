<p align="center">
  <a href="#demonstration"><img src="docs/assets/logo.svg" width="104" height="104" alt="Transfusion logo: Code in, Blood out"></a>
</p>

<h1 align="center">TRANSFUSION</h1>

<p align="center"><strong>Code in. Blood out.</strong></p>

<p align="center">
  Translate your existing code into <a href="https://github.com/anomalyco/blood">Blood</a>. Verify its behavior against the original. Measure whether the migration is worth making.
</p>

<p align="center"><strong>Translate. Verify. Measure.</strong></p>

<p align="center">
  <a href="https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml"><img src="https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml/badge.svg?branch=main&amp;event=push" alt="Migration checks on main"></a>
  <a href="docs/install.md"><img src="docs/assets/compiler.svg" alt="Tested with Blood 0.0.25"></a>
  <a href="evidence/upstream.tap"><img src="docs/assets/pixelmatch.svg" alt="Pixelmatch upstream suite, 26 of 26 on native and Wasm"></a>
  <a href="LICENSE"><img src="docs/assets/license.svg" alt="MIT license"></a>
</p>

<p align="center">
  <img src="docs/assets/hero.svg" width="100%" alt="Transfusion pipeline: Translate, Verify, Measure">
</p>

[Install](#installation) · [Quick Start](#quick-translation-example) · [Verification](#behavioral-verification-example) · [Languages](#supported-language-matrix) · [Agents](#agent-integration) · [Benchmarks](#benchmark-results) · [Windows](#native-windows-installation) · [Docs](llms.txt)

---

## Demonstration

<p align="center">
  <a href="docs/demo-video.md">
    <img src="docs/assets/transfusion-demo.png" width="100%" alt="Transfusion real CLI capture: Rust source translated to Blood, controlled mismatch exposed, repaired and verified">
  </a>
</p>

[Demo production notes & MP4 build](docs/demo-video.md) · [Interactive offline Pixelmatch replay](src/transfusion/demo.html)

### Interactive offline Pixelmatch replay

**Both programs return 38. One writes 76 wrong bytes.** [Pixelmatch](https://github.com/mapbox/pixelmatch) counts changed pixels and paints them red. We deliberately swapped red and blue in the Blood port.

[![JavaScript paints a red 38. The broken Blood port paints a blue 38. Both return 38.](docs/assets/cover.svg)](src/transfusion/demo.html)

Run `transfusion demo` or open [`src/transfusion/demo.html`](src/transfusion/demo.html) offline to run JavaScript and both Blood Wasm builds in your browser:

1. Inspect `output[72]`. The broken port wrote **0** instead of **255**.
2. Click **Isolate one pixel**. A [25-byte input](examples/pixelmatch/regressions/mn-29be3e1594568fb0.json) still triggers the bug.
3. Click **Apply fix**, then **Full image**. All **768 bytes** match.

The repaired native and Wasm builds each passed [26 upstream tests](evidence/upstream.tap). [Reproduce the bug](docs/evidence.md#the-wrong-image) · [Port scope](examples/pixelmatch/SCOPE.md)

## What Transfusion does

**Transfusion** converts supported Python, JavaScript, TypeScript, Rust, Go, C, and C++ functions into editable [Blood](https://github.com/anomalyco/blood), proves behavioral equivalence against the original via differential testing and failure shrinking, and measures paired native/WebAssembly speedups with statistical confidence intervals. Correctness is proven, not assumed.

On [17 functions from seven open-source projects](docs/evidence.md#automatic-translation-of-upstream-functions), native and WebAssembly builds each matched **4,886 calls** to the originals.

## Installation

Use [uv](https://github.com/astral-sh/uv) with Python 3.11+ on Windows, macOS, or Linux:

```sh
uv tool install git+https://github.com/Neutron-0/transfusion.git
transfusion doctor
```

From a local checkout, run `./bin/transfusion` (POSIX) or `.\bin\transfusion.cmd` (Windows PowerShell). Legacy `mnemo` commands and `.mnemo` project state remain supported via compatibility aliases and `transfusion migrate`. [Full installation and toolchain guide](docs/install.md)

## Quick translation example

Paste into a shell in an empty directory (no Blood compiler needed for static translation):

```sh
cat > maths.py <<'PY'
def gcd(a: int, b: int) -> int:
    while b != 0:
        a, b = b, a % b
    return abs(a)
PY
transfusion translate maths.py draft
cat draft/port/port.blood
```

Python’s `-21 % 14` returns `7`. The generated loop uses `std.i64.rem_floor` to preserve exact Python semantics.

## Behavioral verification example

Install [Blood 0.0.25 and Clang](docs/install.md#compile-ports) to verify 32 generated inputs against the trusted original (add `--target both` for WebAssembly):

```sh
transfusion verify draft
printf '%s' '{"function":"gcd","inputs":[[54,24],[-21,14],[0,0]]}' |
  transfusion run --plan draft/transfusion.json --mode shadow
```

Expect `[6,7,0]`. Shadow mode returns the original answer and reports any mismatch, revoking the pass until repaired. You can also compare any two executables directly:

```sh
transfusion compare --cases inputs.jsonl -- ./original ::: ./candidate
```

[Call from Python](docs/translation.md#call-a-verified-port-from-python) · [Call from Node](docs/translation.md#call-from-node) · [Translate a Python CLI](docs/translation.md#translate-a-python-command) · [Switch and roll back](docs/bridges.md#switch-and-roll-back)

## Supported-language matrix

Pass a file, directory, or `Cargo.toml`. Select specific functions with `-f NAME`. Blocked functions become non-exported trapping `TODO` stubs so partial packages still compile, and unsupported Rust structs/enums are listed as `skipped` in `translation.json`. Add `--strict` to fail on partial output.

| Start with | Supported subset |
| --- | --- |
| Python | Unicode strings, integer lists, loops, local helpers |
| JavaScript, TypeScript | Arithmetic, branches, byte reductions, named imports |
| Rust | Fixed-width scalars, slice reads, byte iterators (`filter`, `skip`, `take`, `map`, `sum`, `product`, `fold`, `count`, `any`, `all`), scalar macros |
| Go | Fixed-width scalars, slice reads, loops, local functions |
| C, C++ | Free functions, typed locals, counted loops |
| Any executable | Differential comparison of stdin, stdout, stderr, exit codes, and file effects |
| HTTP endpoints | Loopback `GET`/`HEAD` differential comparison (`transfusion.http_compare`) |

Our [seven-language test](scripts/translations.py) translated 21 functions into one package; all 608 inputs matched across 19 exports on native and Wasm. See [both Python edit-distance functions](docs/evidence.md#automatic-unicode-edit-distance) and the [Go standard-library replay](evidence/go-stdlib.json). [Competitive feature matrix](docs/FEATURE_MATRIX.md)

## Agent integration

```sh
transfusion skill all     # installs project-local skills for codex, claude, opencode
transfusion status --agent
```

`--agent` returns compact JSON with artifact paths, skipped items, regression paths, and a safe `next` command. For pasted snippets, use [MCP](docs/agents.md#optional-mcp-server) (`transfusion mcp`) or pipe stdin:

```sh
printf 'def fee(n): return 3 * n + 7\n' |
  transfusion translate - --language python --agent
```

[Agent quickstart](docs/agents.md) · [Machine contract](docs/agents.md#machine-contract) · [Portable skill](src/transfusion/skills/transfusion/SKILL.md)

## Benchmark results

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

## Architecture

| Component | Purpose |
| --- | --- |
| `src/transfusion/translate*.py` | Static 7-language lowering, dependency discovery, Rust scalar/macro/iterator frontend, Blood emitter |
| `src/transfusion/session.py`, `cases.py` | Sealed recording, differential verification, failure shrinking, `tf-*` / `mn-*` regression replay |
| `src/transfusion/process.py`, `bench.py` | Bounded cross-platform process runner (POSIX `wait4` / Windows `ctypes` metrics) and paired benchmarks |
| `src/transfusion/build.py`, `bindings.py` | Native & Wasm Blood compilation, C/Python/Node-API bridges, `abi.json` artifact verification |
| `src/transfusion/agent.py`, `mcp.py`, `status.py` | Compact `--agent` JSON contract, read-only resume, stdio MCP server |
| `src/transfusion/http_compare.py` | Loopback HTTP differential comparator for `GET`/`HEAD` routes |

[Workflow guide](docs/workflow.md) · [Independent engineering audit](docs/INDEPENDENT_AUDIT.md) · [Design notes](docs/research.md)

## Native Windows installation

Transfusion runs natively in Windows PowerShell (Python 3.11+, Node 24/26):

```powershell
.\bin\transfusion.cmd --version
.\bin\transfusion.cmd doctor
python -m unittest discover -s tests
```

- `blood.exe` 0.0.25 supports `blood check` on generated Blood packages on Windows.
- Native binary compilation on Windows requires Clang and the Windows SDK/MSVC linker; without them, static translation, `blood check`, Node/Wasm adapters, profiling, and command/HTTP differential testing all work natively.
- Existing `.mnemo/` and `mnemo.json` projects can be resumed directly or upgraded with `transfusion migrate`.

## Security and limitations

Commands execute with your user permissions. Review recorded baselines for sensitive data before sharing. Blood is pre-alpha (`0.0.25`); a passing verification covers only the sampled inputs, regressions, and declared file effects. [Security policy](SECURITY.md)

## Credits and license

Transfusion is released under the [MIT License](LICENSE). Bundled third-party sources, fonts, and upstream test inputs keep their own terms in [THIRD_PARTY.md](THIRD_PARTY.md). Project ancestry and design inspirations are documented in [CREDITS.md](CREDITS.md).

[MIT](LICENSE) · [THIRD_PARTY.md](THIRD_PARTY.md) · [CREDITS.md](CREDITS.md) · [Contributing](CONTRIBUTING.md) · [Report a bug](https://github.com/Neutron-0/transfusion/issues)
