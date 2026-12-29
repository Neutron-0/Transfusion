# Competitive Feature Matrix

The creative overhaul preserves the implementation assessed at `53fcc67`. The comparison revisions below identify the earlier feature audit. Current reference README and media research is recorded in [reference-film-analysis.md](design/reference-film-analysis.md).

Evidence-based comparison of **Transfusion** (`Neutron-0/transfusion`, branch `overhaul/original-readme-visuals` at `bcfe3e3`, inspected 2026-12-29) against four reference repositories at their latest inspected commits:

- **Transfusion** (`Neutron-0/transfusion`, `bcfe3e3`, 2026-12-29)
- **nazeeh111/blood-anything** (`65adab56169956940360d7dfddadb4f36ab3b5db`, 2026-12-28)
- **cmdr-chara/blood-anything** (`determination`, `c70a38330ad91433c527a973975352e99c4ad9f1`, 2026-12-26)
- **cinderflaer/rust2blood** (`fa3574fbc7c96820491a3b7acab9307abc5c4191`, `v0.1.8`, 2026-12-28)
- **anomalyco/blood** (`0f898c86f990c888ead23dfd9267cd9a5b7bbac2`, 2026-12-28 — official target language & compiler `0.0.25`)

Classifications:

- **Implemented and independently tested**: Exercised by automated tests or reproducible execution in the inspected codebase.
- **Implemented but not adequately tested**: Present in code, with incomplete edge-case or cross-platform coverage.
- **Partially implemented**: Implemented for a bounded subset (e.g., scalar/slice subset, single-OS, or static-only without native linking on Windows).
- **Planned**: Scoped for future work, not yet implemented.
- **Not supported**: Explicitly rejected or out of scope.
- **Not applicable**: Target-language or project-specific feature.

| # | Capability | Transfusion (`bcfe3e3`) | `nazeeh111/blood-anything` (`65adab5`) | `cmdr-chara/blood-anything` (`c70a383`) | `cinderflaer/rust2blood` (`fa3574f`) |
|---|---|---|---|---|---|
| 1 | **Multi-language translation** | **Implemented and independently tested** — 7 languages: Py, JS, TS, Rust, Go, C, C++ (`src/transfusion/translate_*.py`, `tests/test_translate_*.py`) | **Implemented and independently tested** — 8 languages (adds Ruby in `translate_ruby.py`, `65adab5`) | **Not supported** (Rust-focused) | **Not supported** (Rust only) |
| 2 | **Example-driven signature inference** | **Not supported** (uses explicit type annotations / scalar inference) | **Implemented and independently tested** (`65adab5` infers signatures from `--cases` examples) | **Not supported** | **Not supported** |
| 3 | **Unicode string translation** | **Partially implemented** — Python Unicode strings (`translate_py.py`, `tests/test_translate_py.py`) | **Implemented and independently tested** — Python + cross-language text (`translate_text.py`, `65adab5`) | **Not supported** | **Partially implemented** (`String`/`&str` in Rust subset) |
| 4 | **Rust scalar, macro, tuple & iterator translation** | **Partially implemented** — scalars, `&[u8]`, `for` ranges, tuple `let`, `assert*`/`matches!`/`dbg!`/`panic!`, byte iterators (`filter`/`skip`/`take`/`map`/`sum`/`product`/`fold`/`count`/`any`/`all`), `TODO` stubs (`tests/test_translate_rust.py`) | **Partially implemented** — scalar/slice subset + text helpers (`65adab5`), without tuple `let` or `skip`/`take`/`product` | **Partially implemented** (`rust_ast.py` + `typed.py` `rustc` driver) | **Implemented and independently tested** — full lexer, Pratt parser, sema, `macro_expand.blood`, `emit.blood` |
| 5 | **Rust structs, enums, traits, generics & Rust 2024** | **Not supported** — structs/enums reported as `skipped` in `translation.json`; traits/impls refused (`tests/test_agent.py`) | **Not supported** | **Partially implemented** (`--rustc` HIR/MIR driver in `typed.py`) | **Implemented and independently tested** — structs, enums, traits, generics, `smallvec`/`thin_vec`, `thread_local!` (`v0.1.8`) |
| 6 | **Source-tree & Cargo workspace discovery** | **Implemented and independently tested** (`translate_tree.py`, `translate_links.py`, `Cargo.toml` discovery) | **Implemented and independently tested** | **Partially implemented** (`workspace.py`) | **Implemented and independently tested** (`workspace.blood`) |
| 7 | **Native & WebAssembly Blood compilation** | **Implemented and independently tested** (`build.py`, `bindings.py`, `runtime/wasi.mjs`, `runtime/web.mjs`) | **Implemented and independently tested** (Ubuntu/macOS) | **Partially implemented** (native only) | **Partially implemented** (native only) |
| 8 | **Differential verification & failure shrinking** | **Implemented and independently tested** (`session.py`, `cases.py`, `tests/test_replay.py`, `tests/test_engine.py`, `tests/test_routes.py`) | **Implemented and independently tested** (plus `compare_tools.py` peer challenge in `65adab5`) | **Partially implemented** (`ba.py` + `bridge.py`) | **Implemented but not adequately tested** (`verify.blood` CLI exists; E2E suite checks `blood check`, not behavioral execution) |
| 9 | **Statistical benchmarking & workload profiling** | **Implemented and independently tested** (`bench.py`, `profile.py`, `scripts/audit.py`) | **Implemented and independently tested** | **Partially implemented** (`performance.py`, `profile_python.py`) | **Partially implemented** (`bench` subcommand) |
| 10 | **FFI & C-ABI bindings** (C, Python ctypes, Node-API) | **Implemented and independently tested** (`bindings.py`, `runtime/addon.c`, `runtime/native.py`, `runtime/call.mjs`) | **Implemented and independently tested** (plus `runtime/call.rb` in `65adab5`) | **Implemented and independently tested** (`bridge.py`) | **Implemented and independently tested** (`bridge.blood`, `_batch` wrappers) |
| 11 | **Loopback HTTP differential comparison** | **Implemented and independently tested** (`http_compare.py`, `transfusion http-compare`, `HttpDiffServer` canary rollback; `tests/test_http_compare.py`) | **Not supported** | **Partially implemented** (`live_http.py`) | **Not supported** |
| 12 | **CLI, `--agent` JSON, MCP & coding-agent skills** | **Implemented and independently tested** (`cli.py`, `agent.py`, `mcp.py`, `command.py`) | **Implemented and independently tested** | **Implemented and independently tested** (`ba.py`, `server.py`, `skills/`) | **Partially implemented** (`--json` on `translate`) |
| 13 | **Legacy Mnemo migration (`mnemo` alias & `migrate`)** | **Implemented and independently tested** (`bin/mnemo`, `transfusion migrate`, `.mnemo`/`mnemo.json` fallback; `tests/test_migration.py`) | **Not applicable** | **Not applicable** | **Not applicable** |
| 14 | **Native Windows support** | **Implemented and independently tested** — CLI, 285-test suite, `blood.exe check`, Node/Wasm adapters, `verify-windows` CI; native Blood linking on Windows requires Clang + Windows SDK | **Not supported** | **Not supported** | **Partially implemented** (`blood check` + 37/72 VM tests on Windows) |

## Key Engineering Opportunities Identified

1. **Unicode & Ruby gaps vs `nazeeh111/blood-anything` (`65adab5`)**: Nazeeh added Ruby support, example-driven signature inference from `--cases`, and cross-language Unicode text translation (`translate_text.py`). Transfusion remains focused on its 7 typed/annotated languages and Python Unicode strings, and should prioritize **deepening correctness & Rust/verification quality** before adding new languages.
2. **Rust depth vs `rust2blood` (`fa3574f`)**: `rust2blood` continues to expand macro expansion and Rust stdlib types in pure Blood. Transfusion should keep its Rust subset **honestly bounded** with explicit `skipped` / `TODO` diagnostics rather than emitting unsound code.
3. **Transfusion differentiators**: Transfusion leads on **native Windows support** (`verify-windows` CI + `ctypes` process metrics), **loopback HTTP differential comparison** (`transfusion http-compare` + canary rollback), and **backward-compatible Mnemo migration** (`transfusion migrate`).
