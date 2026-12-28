<p align="center">
  <a href="#try-the-offline-demo"><img src="docs/assets/logo.svg" width="104" height="104" alt="Mnemo logo: a memory pulse forming an M"></a>
</p>

<h1 align="center">Mnemo</h1>

<p align="center"><strong>Translate code to Blood. Check it against the original.</strong></p>

<p align="center">
  <a href="https://github.com/Neutron-0/mnemo/actions/workflows/ci.yml"><img src="https://github.com/Neutron-0/mnemo/actions/workflows/ci.yml/badge.svg?branch=main&amp;event=push" alt="Migration checks on main"></a>
  <a href="docs/install.md"><img src="docs/assets/compiler.svg" alt="Tested with Blood 0.0.25"></a>
  <a href="evidence/upstream.tap"><img src="docs/assets/pixelmatch.svg" alt="Pixelmatch upstream suite, 26 of 26 on native and Wasm"></a>
  <a href="LICENSE"><img src="docs/assets/license.svg" alt="MIT license"></a>
</p>

**Mnemo** gives coding agents a local translator for [Blood](https://github.com/anomalyco/blood). Turn supported Python, JavaScript, TypeScript, Rust, Go, C and C++ functions into editable Blood. Compare behavior and speed with the original. No AI account required.

```sh
mnemo translate src blood-port --agent
```

On [17 functions from seven open-source projects](docs/evidence.md#automatic-translation-of-upstream-functions), native and WebAssembly builds each matched **4,886 calls** to the originals.

[Install](#install) · [Agents](#bring-your-coding-agent) · [First port](#migrate-a-function) · [Demo](#try-the-offline-demo) · [Benchmarks](#is-blood-faster) · [Docs](llms.txt)

## Install

Use [uv](https://github.com/astral-sh/uv) with Python 3.11+ on macOS or Linux.

```sh
uv tool install git+https://github.com/Neutron-0/mnemo.git
mnemo doctor
```

From a checkout, use `./bin/mnemo`. [Packages and toolchain](docs/install.md)

## Bring your coding agent

```sh
mnemo skill codex       # or claude, opencode, all
mnemo status --agent
```

> Translate the hot function in src/score.py to Blood. Keep my edits. Test real inputs and edge cases. Show me the smallest failure or the evidence, and how to roll back.

`--agent` returns compact JSON with paths, skipped work and a suggested next command. `status` checks saved work without running it. For a pasted function, use [MCP](docs/agents.md#optional-mcp-server) or pipe source directly.

```sh
printf 'def fee(n): return 3 * n + 7\n' |
  mnemo translate - --language python --agent
```

[Agent quickstart](docs/agents.md) · [Machine contract](docs/agents.md#machine-contract) · [Portable skill](src/mnemo/skills/mnemo/SKILL.md)

## Migrate a function

Paste into a shell in an empty directory. No compiler needed.

```sh
cat > maths.py <<'PY'
def gcd(a: int, b: int) -> int:
    while b != 0:
        a, b = b, a % b
    return abs(a)
PY
mnemo translate maths.py draft
cat draft/port/port.blood
```

Python’s `-21 % 14` returns `7`. The generated loop uses `std.i64.rem_floor` to preserve that behavior.

Install [Blood 0.0.25 and Clang](docs/install.md#compile-ports) to check 32 generated inputs. Only verify trusted code. The check executes the original module. Add `--target both` with the Wasm toolchain.

```sh
mnemo verify draft
printf '%s' '{"function":"gcd","inputs":[[54,24],[-21,14],[0,0]]}' |
  mnemo run --plan draft/mnemo.json --mode shadow
```

Expect `[6,7,0]`. Shadow mode returns Python’s answer and reports differences. A mismatch blocks the port until it passes again.

[Call from Python](docs/translation.md#call-a-verified-port-from-python) · [Call from Node](docs/translation.md#call-from-node) · [Build an integer CLI from Python](docs/translation.md#translate-a-python-command) · [Switch and roll back](docs/bridges.md#switch-and-roll-back)

## Which languages work?

Pass a file, directory or `Cargo.toml`. Select a function and its helpers with `-f NAME`. The [report](docs/translation.md) explains why functions were skipped: blocked functions become non-exported trapping `TODO` stubs so partial packages still compile, and unsupported Rust structs and enums are listed as `skipped`. Add `--strict` to fail on partial output.

| Start with | What to try |
| --- | --- |
| Python | Unicode strings, integer lists, loops and local helpers |
| JavaScript, TypeScript | Arithmetic, branches, byte reductions and named imports |
| Rust, Go | Fixed-width scalars, slice reads, loops, local functions and Rust scalar macros |
| C, C++ | Free functions, typed locals and counted loops |
| Any executable | Compare stdin, stdout, errors and declared file effects |

Our [seven-language test](scripts/translations.py) translated 21 functions into one package. All 608 inputs matched across 19 exports on native and Wasm. See [both Python edit-distance functions](docs/evidence.md#automatic-unicode-edit-distance) translated without edits, and the [Go standard-library replay](evidence/go-stdlib.json).

## Try the offline demo

**Both programs return 38. One writes 76 wrong bytes.** [Pixelmatch](https://github.com/mapbox/pixelmatch) counts changed pixels and paints them red. We deliberately swapped red and blue in the Blood port.

[![JavaScript paints a red 38. The broken Blood port paints a blue 38. Both return 38.](docs/assets/cover.svg)](src/mnemo/demo.html)

Run `mnemo demo` or [download the HTML](src/mnemo/demo.html) via **Download raw file**. Open it to run JavaScript and both Blood Wasm builds offline.

1. Inspect `output[72]`. The port wrote **0** instead of **255**.
2. Click **Isolate one pixel**. A [25-byte input](examples/pixelmatch/regressions/mn-29be3e1594568fb0.json) still triggers the bug.
3. Click **Apply fix**, then **Full image**. All **768 bytes** match.

The repaired native and Wasm builds each passed [26 upstream tests](evidence/upstream.tap). [Reproduce the bug](docs/evidence.md#the-wrong-image) · [Port scope](examples/pixelmatch/SCOPE.md)

## Where should I start?

Profile a representative workload from your project root.

```sh
mnemo go -- python3 workload.py
```

Open `.mnemo/TASK.md` for the ranking. For a supported candidate, review the code in `.mnemo/draft/port/` and run `mnemo verify .mnemo/draft` on trusted sources. Your original stays in use.

In [this Python command](examples/boundary/tasks.py), moving the loop and its helper together cut **150,000 calls** into Blood to **one**. Python still won. Translating the [whole command](examples/boundary/standalone/port.blood) also removed Python startup. The generated executable printed the same `133085076` and ran **27.82× faster on Linux** and **8.17× faster on macOS**. The [repeat](evidence/automatic.json) measured 29.19× and 7.40×.

[Reproduce the 11 paired runs](docs/evidence.md#a-whole-command-generated-by-go) · [Raw timings](evidence/application.json) · [Ranking](docs/workflow.md#why-would-i-move-two-functions-together)

## Is Blood faster?

The [automatic translation](docs/evidence.md#automatic-unicode-edit-distance) of Python edit distance reached **6.27× on Linux** and **4.89× on macOS** for 384 characters × 16 calls on native builds. On Linux, Python won the shortest case.

We also tested a [handwritten Blood library](examples/distance/port/edit.blood) with Python and JavaScript. Each cell shows **first run / repeat**. Each median covers 11 process pairs, including startup, conversion and calls into Blood. **2×** means half the time. **Below 1×** favors the original.

| Caller and workload | Target | Linux x64 | macOS arm64 |
| --- | --- | ---: | ---: |
| [Python](examples/distance/upstream/levenshtein_distance.py), 8 characters once | Native | 0.64× / 0.66× | 0.69× / 0.69× |
| Python, 128 characters × 32 calls | Native | 2.07× / 1.98× | 2.00× / 1.78× |
| Python, 384 characters × 16 calls | Native | **6.94× / 6.97×** | **6.31× / 5.61×** |
| [JavaScript](examples/distance/upstream/leven.mjs), 100,000 short comparisons | Native | 0.36× / 0.35× | 0.45× / 0.44× |
| Same JavaScript workload | Wasm | 0.26× / 0.25× | 0.37× / 0.37× |

**When did Blood win?** At 16 Python calls per run, the full interval first cleared 1.10× at 128 characters on Linux and 384 on macOS in the repeat.

![Median speedups and intervals for 16 calls. At 256 characters on macOS the median reached 2.13×, but the interval crossed the threshold.](docs/assets/hosted.svg)

[Hosts and intervals](docs/evidence.md#hosted-results) · [462 timing pairs](evidence/repeat.json) · [Reproduce](docs/evidence.md#repeat-on-github-actions)

## Compare programs from any language

Feed two executables the same [JSON Lines cases](docs/protocol.md). Each reads a request from stdin and prints a JSON value. Include changed buffers in that value so the verifier can see them.

```sh
mnemo compare --cases inputs.jsonl -- ./original ::: ./candidate
```

## Commands

| In a configured project | Command |
| --- | --- |
| Record the original | `mnemo record` |
| Replay inputs and regressions | `mnemo verify` |
| Measure time and memory | `mnemo bench --pairs 11` |
| Check saved evidence | `mnemo audit` |

[Full workflow](docs/workflow.md) · [Complete CLI example](examples/cli)

## Security and privacy

Commands run with your permissions. Review recordings for private data before sharing. Blood is pre-alpha. A pass covers only the inputs and effects you checked. [Security policy](SECURITY.md)

## License

Mnemo is released under the [MIT License](LICENSE). Bundled third-party sources and assets keep their own terms in [Credits](THIRD_PARTY.md). See [design notes](docs/research.md) for the constraints and limits behind the implementation.

[MIT](LICENSE) · [Credits](THIRD_PARTY.md) · [Contributing](CONTRIBUTING.md) · [Report a bug](https://github.com/Neutron-0/mnemo/issues)
