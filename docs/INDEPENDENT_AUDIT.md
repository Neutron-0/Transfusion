# Independent Engineering Audit

Audit of the `Neutron-0/mnemo` codebase (`5bc57cf`) prior to the Transfusion overhaul and rebrand. Every finding below is grounded in direct inspection of `src/mnemo/`, `tests/`, `scripts/`, `.github/workflows/ci.yml`, and native Windows execution (`python -m unittest discover -s tests` on Python 3.12.10, Node v26.15.1).

## Summary of Findings by Severity

| Severity | Count | Key Themes |
|---|---:|---|
| **Critical** | 2 | Broken native Windows execution (`process.py`, `command.py`, `bin/mnemo`); failing test suite on Windows (73/277 non-passes) |
| **High** | 4 | POSIX path/separator assumptions in Node/Python bridges (`port.mjs`); silent/incomplete Rust construct coverage; symlink-only test assumptions; missing Windows CI |
| **Medium** | 4 | Duplicate/overlapping translation helpers; hardcoded `/bin/sh` & `/bin/cat` in tests and `release.py`; subprocess resource warnings (`ResourceWarning`); `mnemo` namespace/state coupling |
| **Low** | 3 | Missing demo video & release automation; README buries core value proposition; `docs/install.md` explicitly excludes Windows |

---

## Critical Findings

### C1. Native Windows Process Execution Is Broken (`src/mnemo/process.py`)
- **Evidence**: `process.py:20` calls `os.killpg(pid, signal.SIGKILL)`, `process.py:66` calls `os.wait4(child.pid, 0)`, and `process.py:79` reads `usage.ru_maxrss` and `usage.ru_utime`. None of `os.killpg`, `os.wait4`, or `os.waitstatus_to_exitcode` exist on Windows.
- **Impact**: Every `spawn()`, `checked()`, `record`, `verify`, `bench`, and `go` invocation fails on native Windows with `AttributeError`.
- **Fix**: Introduce a platform-clean process runner in `process.py` using `subprocess.Popen` + `communicate(timeout=...)` (or threaded stream readers with `LIMIT` enforcement) and `proc.kill()` / `taskkill /T /F` on Windows, while preserving `os.wait4` + `ru_maxrss` on POSIX.

### C2. Skill Installer Fails on Windows (`src/mnemo/command.py`)
- **Evidence**: `command.py:291` uses `os.O_DIRECTORY | os.O_NOFOLLOW` and `dir_fd=parent` to traverse target skill directories safely. `os.O_DIRECTORY` does not exist on Windows.
- **Impact**: `mnemo skill <client>` crashes with `AttributeError: module 'os' has no attribute 'O_DIRECTORY'` on Windows (3 failing tests in `tests/test_skill_install.py`).
- **Fix**: Implement a Windows-safe traversal helper that checks `not p.is_symlink()` at each path component without relying on `os.O_DIRECTORY` / `dir_fd` when `os.name == "nt"`.

---

## High Findings

### H1. Windows Path Separator Mismatch in Node Bridge (`src/mnemo/runtime/port.mjs`)
- **Evidence**: `port.mjs:99` computes `const specName = join(dirname(original[1]), "spec.json");` using `node:path`'s platform `join`. On Windows, `original[1]` is `"caller/call.mjs"`, so `join` produces `"caller\\spec.json"`, which fails `equal(sources, ["caller/spec.json"])` (`test_node_port.py` fails 3 tests).
- **Fix**: Use `posix.join` and `posix.dirname` from `node:path/posix` for manifest-relative POSIX keys (`sources`, `original[1]`), while using `resolve()` for filesystem paths.

### H2. No Windows Executable Launcher (`bin/mnemo`)
- **Evidence**: `bin/mnemo` is an extensionless Python script with `#!/usr/bin/env python3`. On Windows, `subprocess.run([".../bin/mnemo", ...])` raises `OSError: [WinError 193] %1 is not a valid Win32 application` (37 test errors in `test_agent.py`, `test_status.py`, `test_translate_cli.py`, etc.).
- **Fix**: Provide `bin/transfusion.cmd` (and `bin/mnemo.cmd` compatibility shim) alongside `[project.scripts]` entrypoints, and update test harnesses to invoke via `sys.executable` or `.cmd` on Windows.

### H3. Rust Frontend Still Limited to Scalar/Slice Subset (`src/mnemo/translate_rust.py`)
- **Evidence**: While `8540753` and `5bc57cf` added visible TODO stubs for blocked selections and scalar macros (`assert!`, `matches!`, `dbg!`, etc.), `translate_rust.py` still lacks:
  - General `vec!` and local `Vec` operations beyond fixed integer vector patterns.
  - Extended iterator adapters (`enumerate`, `take`, `skip`, `rev`, `step_by`) and terminals (`product`, `find`, `position`, `collect`, `for_each`).
  - Structs, enums, traits, generics, and `Option`/`Result` lowering.
- **Fix**: Stage 1 (in-tree): extend iterator fusion, add `vec!` lowering, and improve unsupported-construct diagnostics. Document struct/enum/trait boundaries honestly rather than silently dropping items.

### H4. CI Excludes Windows and Has No Published Release (`.github/workflows/ci.yml`)
- **Evidence**: `ci.yml` only tests `[ubuntu-24.04, macos-26]`. `docs/install.md` explicitly states *"Windows is outside the tested process model."*
- **Fix**: Add a native `windows-latest` job in `ci.yml` that runs the Python unit suite, `scripts/audit.py`, `scripts/check_docs.py`, `scripts/check_demo.mjs`, and Windows-compatible CLI/package smoke tests.

---

## Medium Findings

### M1. Test Suite Hardcodes POSIX Commands and Symlink Privileges
- **Evidence**: 20 tests hardcode `/bin/sh`, `/bin/cat`, or `python3` (`test_agent.py`, `test_engine.py`, `test_replay.py`, `test_routes.py`, `test_status.py`). 7 tests call `.symlink_to(...)` unconditionally, failing with `WinError 1314` on Windows without Developer Mode. `scripts/release.py:165` also hardcodes `/bin/cat`.
- **Fix**: Replace `/bin/cat` and `/bin/sh` test fixtures with `sys.executable -c "..."` helpers (which are faster, cross-platform, and test the exact same process/IO contracts). Gate symlink-rejection tests on symlink creation capability (`os.symlink` probe) so they skip cleanly on unprivileged Windows rather than erroring.

### M2. Subprocess ResourceWarnings & Windows File Locks
- **Evidence**: Running `unittest` on Windows emits `ResourceWarning: subprocess ... is still running` and `unclosed file` warnings in `test_replay.py` and `test_engine.py`, plus 1 `WinError 32` (file still in use during `TemporaryDirectory` cleanup).
- **Fix**: Ensure subprocess handles and temporary files are explicitly closed/waited in `process.py` and test fixtures.

### M3. `mnemo` Identity Coupled Across CLI, State Directory, Env Vars, and Skills
- **Evidence**: `.mnemo/`, `MN_*` env vars, `mnemo.json`, `mn-*` regression IDs, `src/mnemo/`, and `bin/mnemo` are hardcoded across `core.py`, `session.py`, `status.py`, `command.py`, `agent.py`, and `docs/`.
- **Fix**: Migrate cleanly to `transfusion`, `.transfusion/`, `TRANSFUSION_*`, `transfusion.json`, `tf-*` while supporting legacy `.mnemo/` discovery, `mnemo.json` manifests, `MN_*` env var fallbacks, and a `mnemo` CLI alias with deprecation notice.

### M4. Tight Coupling in `command.py` and `translate.py`
- **Evidence**: `command.py` mixes CLI orchestration, skill installation (`install_skill`), and profiling/comparison handoffs. `translate.py` handles language detection, Cargo workspace discovery, draft emission, and verification orchestration in one 500+ line module.
- **Note**: Keep refactoring local and incremental so existing behavior and tests remain rock-solid.

---

## Low Findings

### L1. Documentation & Presentation Gaps
- **Evidence**: `README.md` opens with a generic Mnemo heading rather than a sharp value proposition; no demonstration video exists; `docs/install.md` excludes Windows.
- **Fix**: Full Transfusion rebrand ("Code in. Blood out." / "Translate. Verify. Measure."), original SVG logo/diagrams, native Windows install guide, and reproducible demo video/preview.

### L2. No Application-Level HTTP Differential Module
- **Evidence**: `compare` handles CLI commands, but there is no HTTP loopback differential proxy for comparing original vs Blood-backed web/HTTP endpoints (unlike `cmdr-chara`'s `live_http.py`).
- **Fix**: Add an optional, cleanly isolated `http_compare.py` module (with strict loopback-only safety checks) if time/scope permits, without complicating the core CLI.

### L3. `compiler_path` in `cli.py` Only Checks Forward Slash
- **Evidence**: `cli.py:17` has `return str(Path(value).absolute()) if "/" in value else value`. On Windows, a relative path with `\` (e.g. `.\tools\blood.exe`) is not resolved!
- **Fix**: Check `("/" in value or "\\" in value)` or `Path(value).parent != Path(".")`.
