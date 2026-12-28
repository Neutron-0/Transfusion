# Independent Engineering Audit

**Repository:** `Neutron-0/transfusion`  
**HEAD:** `890d885` (`main`)  
**Audit Date:** 2026-12-29  
**Host Toolchain (Windows 11):** Python 3.12.10, Node v26.15.1, `blood 0.0.25 (#02fef4fd, store vintage #e480e909)`, `rustc 1.101.0`, `gcc` (MinGW). No `clang`, `wasm-ld`, or `ffmpeg` installed natively on host; Docker `r2b-e2e:latest` provides Ubuntu 24.04 + `blood 0.0.25` + `clang 18.1.3`.

> Note: A prior audit of the pre-rebrand `Neutron-0/mnemo` baseline (`5bc57cf`) was superseded by the Transfusion overhaul (`47bf3f6`–`890d885`). All findings below reflect the current `890d885` codebase.

## Verification Baseline

| Check | Result | Scope & Evidence |
|---|---|---|
| `python -m unittest discover -s tests` (Windows 11) | **282 ran, 0 failed, 0 errors, 10 skipped** | Skips: unprivileged Windows symlinks, missing `clang`/`cc`/`wasm-ld` |
| `python scripts/audit.py` | **Passed** | All sealed Linux/macOS evidence bundles internally consistent |
| `python scripts/check_docs.py` | **Passed** | 209 local links, 33 demo elements, SVGs, version `0.1.0` |
| `node scripts/check_demo.mjs` | **Passed** | Full 16×12 and reduced 1×1 Pixelmatch Wasm replay |
| `blood check` on `examples/pixelmatch/port` & `examples/distance/port` | **Passed (`ok: check`)** | Executed via `blood.exe 0.0.25` on Windows 11 |
| GitHub Actions `verify-windows` (`52360639504`) | **Passed** | CLI, unit suite, audit, docs, demo on `windows-latest` |
| GitHub Actions `verify (ubuntu-24.04)` (`52360639504`) | **Failed -> Fixed in `338cc13`** | `bin/transfusion` lacked `100755` executable bit (`EACCES` in `test_node_port.py`); fixed via `git update-index --chmod=+x` |

---

## Findings by Severity

### High

1. **Windows Native Blood Linking Requires External Clang + Windows SDK**
   - **Status**: Environment limitation. `blood.exe 0.0.25` passes `blood check` on Windows, and the Python/Node/Wasm test suite passes natively, but `blood build` / native shared-library compilation on Windows requires `clang.exe` and Windows SDK/MSVC libraries.
   - **Impact**: Native `transfusion verify` on Windows cannot compile Blood libraries unless `clang` + Windows SDK are installed. `verify-windows` in CI validates CLI, static translation, differential command/HTTP verification, and offline Wasm replay.

2. **Rust Frontend Remains a Bounded Subset (`src/transfusion/translate_rust.py`)**
   - **Status**: Partially implemented. Supports fixed-width scalars, `&[u8]` slices, `for` ranges, `match` ranges, scalar macros (`assert*`, `matches!`, `dbg!`, `panic!`/`todo!`/`unreachable!`), tuple `let` destructuring, and byte iterator chains (`filter`, `skip`, `take`, `map`, `sum`, `product`, `fold`, `count`, `any`, `all`). Structs, enums, traits, generics, and `Option`/`Result` remain unsupported (reported explicitly as `skipped` or `TODO` stubs).

### Medium

3. **Demo Film Production Dependency**
   - **Status**: `scripts/produce_demo_video.py` previously captured Python comparison output instead of compiling and executing generated Blood, and `ffmpeg` is absent on the host.
   - **Action**: Upgrade the demo pipeline to compile and execute real generated Blood (via `r2b-e2e` / `blood` + `clang`) and produce a genuine multi-scene animated demonstration.

4. **README Official Blood Introduction Section**
   - **Status**: Current `README.md` jumps straight into Transfusion without a dedicated `What is Blood?` section, Blood maturity warning, or embedded official Blood introduction video.
   - **Action**: Restructure `README.md` to introduce Blood first with the remote official video (`https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681`) and upstream pre-alpha warning.

### Low

5. **HTTP Differential Server CLI Coverage**
   - **Status**: `transfusion http-compare` now wires `compare_once` into the CLI and `tests/test_http_compare.py` tests `GET`, `HEAD`, status/body diffs, malformed `Content-Encoding`, and `HttpDiffServer` canary rollback. Live proxy mode (`HttpDiffServer`) is exposed as a Python API (`transfusion.http_compare`) rather than a daemon CLI flag.

---

## Security & Process-Isolation Notes

- Differential execution runs each input in a fresh subprocess with bounded `LIMIT` (16 MiB) and timeouts (`process.py`).
- Skill installation (`command.py`) rejects symlinks at every path component on both POSIX (`O_NOFOLLOW`) and Windows (`is_symlink()`).
- HTTP comparison (`http_compare.py`) is strictly loopback-only (`127.0.0.1`), `GET`/`HEAD`-only, and rejects query strings, path traversal, and `Content-Encoding != identity`.
