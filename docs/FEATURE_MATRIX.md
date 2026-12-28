# Competitive Feature Matrix

Evidence-based comparison of **Transfusion** (`Neutron-0/transfusion` at `890d885`, inspected 2026-12-29) against four reference repositories:

- **Transfusion** (`Neutron-0/transfusion`, Python 3.11+ CLI & runtime)
- **nazeeh111/blood-anything** (`4092086`, 2026-12-28)
- **cmdr-chara/blood-anything** (`determination` branch, `c70a383`, 2026-12-26)
- **cinderflaer/rust2blood** (`9fc6acb`, 2026-12-28)
- **anomalyco/blood** (`42aa6c6`, 2026-12-28 — target language & compiler reference, `blood 0.0.25`)

Transfusion classifications:

- **Implemented and independently tested in Transfusion**: Exercised by automated tests or reproducible execution in the current codebase.
- **Implemented but not adequately tested**: Present in code, with incomplete edge-case or cross-platform coverage.
- **Partially implemented**: Implemented for a bounded subset (e.g., scalar/slice subset, single-OS, or static-only without native linking on Windows).
- **Planned**: Not yet implemented, scoped as future work.
- **Not supported**: Explicitly rejected or out of scope.
- **Not applicable**: Target-language property rather than migration-toolkit feature.

| # | Capability | Transfusion (`890d885`) | `nazeeh111/blood-anything` (`4092086`) | `cmdr-chara/blood-anything` (`c70a383`) | `cinderflaer/rust2blood` (`9fc6acb`) |
|---|---|---|---|---|---|
| 1 | **Seven-language translation** (Py, JS, TS, Rust, Go, C, C++) | **Implemented and independently tested in Transfusion** (`src/transfusion/translate_*.py`, `tests/test_translate_*.py`) | Supported (`src/blood_anything/translate_*.py`) | Not supported (Rust-focused) | Not supported (Rust only) |
| 2 | **Rust scalar, macro & iterator translation** | **Partially implemented** (`translate_rust.py`: scalars, `&[u8]`, scalar `assert*`/`matches!`/`dbg!`/`panic!`, tuple `let`, `filter`/`skip`/`take`/`map`/`sum`/`product`/`fold`/`count`/`any`/`all`, visible `TODO` stubs; `tests/test_translate_rust.py`) | Partially implemented (scalar/slice subset without scalar macros, tuple `let`, or `skip`/`take`/`product`) | Partially implemented (`rust_ast.py` + `typed.py` `rustc` driver) | Supported (14.8k-line Blood lexer, Pratt parser, arena AST, sema) |
| 3 | **Rust structs, enums, traits, generics & Rust 2024** | **Not supported** (traits/impls refused; structs/enums reported as `skipped` in `translation.json`; `tests/test_agent.py`) | Not supported (silently dropped) | Partially implemented (`--rustc` mode in `typed.py` with `nightly-2026-10-01`) | Supported (`src/sema.blood`, `src/emit.blood`, `r2b-e2e.log` 72/72 on Linux) |
| 4 | **Source-tree & Cargo workspace discovery** | **Implemented and independently tested in Transfusion** (`translate_tree.py`, `translate_links.py`, `Cargo.toml` member discovery; `tests/test_translate_tree.py`) | Supported (`translate_tree.py`, `translate_links.py`) | Partially implemented (`workspace.py`) | Supported (`workspace.blood`) |
| 5 | **Native & WebAssembly Blood compilation** | **Implemented and independently tested in Transfusion** (`build.py`, `bindings.py`, `runtime/wasi.mjs`, `runtime/web.mjs`; CI Ubuntu/macOS + Windows `blood check`) | Supported (Ubuntu/macOS) | Partially implemented (native only) | Partially implemented (native only) |
| 6 | **Differential verification & failure shrinking** | **Implemented and independently tested in Transfusion** (`session.py`, `cases.py`, `tests/test_replay.py`, `tests/test_engine.py`, `tests/test_routes.py`) | Supported (`session.py`, `cases.py`) | Partially implemented (`ba.py` + `bridge.py` numeric ABI) | Implemented but not adequately tested (E2E tests check `blood check` compilation, not runtime behavior) |
| 7 | **Statistical benchmarking & workload profiling** | **Implemented and independently tested in Transfusion** (`bench.py`, `profile.py`, `tests/test_engine.py`, `scripts/audit.py`) | Supported (`bench.py`, `profile.py`) | Partially implemented (`performance.py`, `profile_python.py`) | Experimental (`bench` subcommand) |
| 8 | **FFI & C-ABI bindings** (C, Python ctypes, Node-API) | **Implemented and independently tested in Transfusion** (`bindings.py`, `runtime/addon.c`, `runtime/native.py`, `runtime/call.mjs`, `tests/test_node_port.py`) | Supported | Supported (`bridge.py`) | Supported (`bridge.blood`, including `_batch` wrappers) |
| 9 | **Loopback HTTP differential comparison** | **Implemented and independently tested in Transfusion** (`http_compare.py`, `transfusion http-compare`, `HttpDiffServer` canary rollback; `tests/test_http_compare.py`) | Not supported | Experimental (`live_http.py`) | Not supported |
| 10 | **CLI, `--agent` JSON, MCP & coding-agent skills** | **Implemented and independently tested in Transfusion** (`cli.py`, `agent.py`, `mcp.py`, `command.py`; `tests/test_agent.py`, `tests/test_mcp.py`, `tests/test_skill_install.py`) | Supported | Supported (`ba.py`, `server.py`, `skills/`) | Partially implemented (`--json` on `translate`) |
| 11 | **Legacy Mnemo migration (`mnemo` alias & `migrate`)** | **Implemented and independently tested in Transfusion** (`bin/mnemo`, `transfusion migrate`, `.mnemo`/`mnemo.json` fallback; `tests/test_migration.py`) | Not applicable | Not applicable | Not applicable |
| 12 | **Native Windows support** | **Implemented and independently tested in Transfusion** (CLI, 282-test suite, `blood.exe check`, Node/Wasm adapters; native Blood linking on Windows still needs Clang + Windows SDK) | Not supported | Not supported | Partially supported (`blood check` + 37/72 VM tests on Windows) |
