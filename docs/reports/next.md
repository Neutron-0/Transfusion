# Future Scope & Risk Assessment (`next.md`)

**Status:** Stage 8 assessment only (no implementation).  
**Evidence base:**
- Primary set: [round23_stage4.json](round23_stage4.json) (`57` verified, `26` exhaustive, `0` limited, `0` lost across `5,373` production functions in `rewind`, `Spine`, `Rustrict`, `Dex`).
- Second set: [round23_stage4_second_set.json](round23_stage4_second_set.json) (`11 / 195` verified: `fnv 4/4`, `adler2 5/16`, `strsim 2/39`, `hex 0/25`, `semver 0/111`).
- Held-out set (one-shot, unmodified converter): [round25_held_out.json](round25_held_out.json) (`0/200` on 4 crates; `fastrand 2.3.0` hit a pre-existing `NameError` in `_collect_moved_locals`).

---

## 1. Windows-Only Crates (`Rustrict` 1,330 fns, `Dex` 1,468 fns)
- **Feasibility:** Partial — pure-logic extraction is realistic; full Win32/Tauri porting is **not realistic**.
- **Design:** Run `rustc_ir` inside a Windows container (or Windows VM with no network) to extract and convert pure-logic modules that don't touch `windows::Win32` or Tauri IPC. Keep platform bindings behind explicit effect boundaries or FFI shims.
- **Risks:** Windows container image bloat/licensing, toolchain drift vs. Linux sandbox, silent cfg-gate divergence between `#[cfg(windows)]` and `#[cfg(unix)]` code paths.
- **Not realistic:** Automatic deterministic conversion of `HWND`/`HANDLE`/COM/registry/WebView2/Tauri command layers without hand-authored runtime shims in Blood.

## 2. Async (`async fn`, `.await`, `Future`, `tokio`)
- **Feasibility:** Low-to-moderate for structured-concurrency pure orchestration; **not realistic** for general `Pin`/poll/`tokio` code.
- **Design:** Map simple `async fn` + `.await` chains without `Pin` or manual `Future::poll` to Blood's structured-concurrency primitives, paired with deterministic replay harnesses (virtual clocks, scripted channels, fixed task scheduling).
- **Risks:** Cancellation/drop semantics in `select!`, non-deterministic task interleaving hiding oracle mismatches, subtle lifetime escapes across `.await` points.
- **Not realistic:** 1:1 lowering of custom `Future` state machines, `tokio` runtime internals, `Send`/`Sync` lifetime bounds, or lock-free work-stealing executors.

## 3. Filesystem Effects (`Path`, `PathBuf`, `std::fs`, `std::io`, SQLite/DB)
- **Feasibility:** Moderate for basic file read/write/create/remove helpers; **not realistic** for DB engines or OS-specific lock/mmap code.
- **Design:** Lower `std::fs` / `std::io::{Read, Write, BufRead}` calls to Blood `needs { Fs }` / `needs { Io }` algebraic effects, and compare temporary-directory tree snapshots (file bytes, metadata, symlinks, error variants) between Rust and Blood in `--network=none` Docker.
- **Risks:** OS-specific error codes, symlink/path-traversal edge cases, Windows vs. POSIX case sensitivity and path separators, non-atomic partial-write failures.
- **Not realistic:** Converting `rusqlite`/`sqlx` internals, advisory file locks, memory-mapped I/O, or generic `AsRef<Path>` wrappers without FFI bindings.

## 4. Network Effects (`std::net`, `reqwest`, `hyper`, RPC/TLS)
- **Feasibility:** **Not realistic** on Blood `0.0.25`.
- **Design:** Would require `needs { Net }` algebraic effects plus a deterministic record/replay proxy inside `--network=none` Docker, and production-grade HTTP/TLS/DNS libraries in Blood.
- **Risks:** Blood `0.0.25` explicitly warns that its cryptography and TLS are **unaudited**; network timeouts, retries, chunking, and TLS handshakes cannot be verified deterministically without mocked transports.
- **Not realistic:** Direct conversion of `reqwest`/`hyper`/`rustls`/`tonic` clients or servers.

## 5. External Crates (`serde`, `sha2`, `blake3`, `regex`, `chrono`, `uuid`, `anyhow`, `sqlx`)
- **Feasibility:** Partial for pure-Rust no-`unsafe` leaf crates (proven with `fnv 4/4`, `adler2 5/16`, `strsim 2/39`); **not realistic** for proc-macro/SIMD/`unsafe`-heavy crates.
- **Design:** Two complementary paths: (a) recursive lowering for small pure-logic crates, or (b) curated, differentially tested Blood stdlib equivalents / wrappers for common error/data types (`anyhow::Error`, `hex`, `chrono`-style dates).
- **Risks:** Hidden `unsafe` or SIMD dispatch (`cfg(target_feature)`), `build.rs` codegen, semantic drift between curated Blood replacements and pinned crate versions.
- **Not realistic:** Automatic lowering of `serde` derive macros, `sqlx` compile-time query macros, `blake3`/`sha2` SIMD/assembly paths, or `regex` NFA/DFA engines with `unsafe`.

## 6. FFI Bridges (C-ABI / Native Shared Libraries / Wasm)
- **Feasibility:** Moderate for **keeping** `unsafe`/crypto/DB/Win32 crates behind a C-ABI boundary rather than converting them.
- **Design:** Compile the Rust crate as a `cdylib` exporting narrow C-ABI entry points (`extern "C"` with flat scalar/pointer+len structs), generate paired Blood extern bindings and ownership-safe wrapper functions, and run the existing differential harness across the boundary. (Same pattern as Transfusion's existing `runtime/addon.c` / `bindings.py` C/Python/Node bridges.)
- **Risks:** Panic unwinding across FFI (UB unless caught with `catch_unwind`), memory ownership/allocator mismatches between Rust and Blood, ABI/endian/struct-padding drift, boundary call overhead (already measured in Transfusion's Python/Node boundary benchmarks where crossing frequently loses speed).
- **Not realistic:** Zero-overhead automatic bridging of generic Rust APIs, trait objects (`dyn Trait`), complex nested lifetimes, or interior-mutable shared references across FFI.
