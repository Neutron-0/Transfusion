# Future Scope Assessment (`next.md`)

**Status:** Assessment only (no implementation).  
**Evidence base:** `docs/reports/round17.json` (4 primary crates, 5,330 functions; 48 verified, 21 exhaustive, 0 limited, 0 lost), `docs/reports/round15_second_set.json` (5 pure-logic crates, 195 functions), and `docs/reports/scope.md`.

---

## 1. Windows-Only Crates (`Rustrict` 1,330 fns, `Dex` 1,425 fns)

- **Current blocker:** Both fail at project loading inside the Linux Docker sandbox (`Rustrict` via an explicit Windows-only `compile_error!`; `Dex` via `error[E0433]: cannot find Win32 in windows`).
- **What it would require:**
  1. A Windows-hosted `rustc_driver` / Wine / Windows-container sandbox for `rustc_ir` extraction and oracle execution (with `--network=none` equivalent isolation).
  2. Splitting pure-logic modules from `windows::Win32` FFI calls, or mapping Win32 APIs (`HWND`, `HANDLE`, registry, COM, Tauri IPC) to Blood effect handlers.
- **Realistic assessment:** Running `rustc_ir` in a Windows container to extract and convert *pure-logic* helpers inside Windows-only crates is realistic if a Windows sandbox is added. Automatically converting `Win32` / Tauri UI / COM FFI calls to Blood is **not realistic** without a dedicated Win32 runtime shim in Blood.

## 2. Async (`async fn`, `.await`, `Future`, `tokio` — 47+ IR functions)

- **Current blocker:** `async` functions/methods and `Future`/`Stream` trait bounds are blocked at IR classification (`async function unsupported`: 30, `async method unsupported`: 17).
- **What it would require:**
  1. Mapping Rust's poll-based `Future` state machines and `tokio` tasks/channels/timers to Blood's structured concurrency / effect system (rather than `Future::poll` + `Pin<&mut Self>`).
  2. Deterministic async oracle replay (mocked clocks, deterministic task scheduling, and channel/I/O transcripts) so Rust and Blood outputs remain comparable without flakiness.
- **Realistic assessment:** Pure `async` orchestration over algebraic effects is **moderately realistic** in Blood, *only* for structured-concurrency subsets without `Pin`, `select!` cancellation subtleties, or `tokio` internals. General `Pin`/poll/executor-coupled Rust `async` is **not realistic** for deterministic 1:1 conversion.

## 3. Filesystem (`Path`, `PathBuf`, `std::fs`, `std::io`, `AsRef<Path>`, SQLite/DB — 640+ IR functions)

- **Current blocker:** `unsupported Rust type Path` (136), `AsRef` (73), `Database` (49), `Repository` (16), `Journal` (17), `BlobStorage` (10).
- **What it would require:**
  1. Lowering `std::fs` / `std::io::{Read, Write}` calls to Blood `needs { Fs }` / `needs { Io }` algebraic effects.
  2. Effect-handler test harnesses that snapshot a temporary directory tree (files, permissions, symlinks, exit/error codes) and compare filesystem state diffs between Rust and Blood in `--network=none` Docker.
- **Realistic assessment:** Basic file read/write/create/remove over Blood's `Fs` effect is **realistic** for self-contained helpers. Converting `rusqlite`/`sqlx` database layers, atomic lockfile/mmap/OS-handle semantics, or `AsRef<Path>` generic wrappers automatically is **not realistic** without FFI bindings.

## 4. Network (`std::net`, `reqwest`, `hyper`, RPC/TLS — 29+ IR functions)

- **Current blocker:** Blocked on `reqwest`, `hyper`, `std::net`, TLS, and `async`.
- **What it would require:**
  1. Modeling network I/O via Blood algebraic effects (`needs { Net }`) with a deterministic record/replay proxy in the test harness (since `--network=none` forbids live sockets).
  2. Implementing or binding HTTP/1.1, HTTP/2, TLS, and DNS in Blood's standard library (note: Blood `0.0.25` warns that its TLS/crypto is unaudited).
- **Realistic assessment:** **Not realistic** right now. Beyond the `--network=none` verification constraint, Blood `0.0.25` does not have production-safe HTTP/TLS parity with `reqwest`/`rustls`/`hyper`.

## 5. External Crates (`serde`, `sha2`, `blake3`, `regex`, `chrono`, `uuid`, `anyhow`, `sqlx` — 350+ IR functions)

- **Current blocker:** External crate types and functions (`anyhow::Error`, `hex::decode`, `serde_json`, `sqlx` `E0277`, `sha2`, `ed25519_dalek`) are opaque or un-lowerable without their crate implementations.
- **What it would require:**
  1. Either recursive whole-dependency-tree lowering (which hits `unsafe`, SIMD, proc-macros, and `build.rs` in crates like `sha2`, `blake3`, `serde`, `regex`), **or**
  2. A curated, differential-tested Blood stdlib/bridge mapping for pure-data crates (`hex`, `adler2`, `fnv`, `anyhow`-style error enums) and C-ABI FFI for crypto/DB crates.
- **Realistic assessment:** Converting proc-macro/SIMD/unsafe-heavy crates (`serde`, `sqlx`, `sha2`, `blake3`, `ed25519_dalek`, `regex`) automatically is **not realistic**. Pure-Rust no-`unsafe` helper crates or curated 1:1 trait/error mappings (like `anyhow::Error` -> Blood `fails { Error }`) are **partially realistic** only where Blood has matching semantics.
