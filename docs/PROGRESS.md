# Rust-to-Blood Converter Progress

## Round 12 (Phase 1: Speed and Reliability)
- **State:** 42 verified (`Neutron-0/rewind` 9/274, `Spine` 33/2301, `Neutron-0/Rustrict` 0/1330, `Dex` 0/1425), 20 exhaustive, 0 tested-limited, 0 lost.
- **Changes:**
  - Added safe deterministic caching in `src/transfusion/crate_port.py` (`eval_cache_key` keyed on crate label, stage-root source/manifest bytes, `PINNED_TOOLCHAIN`, Docker image ID, and converter source hash), plus per-function Rust oracle and Blood verification caches.
  - Added parallel crate-root evaluation (`--jobs`), partial per-crate-root saving (`--partial-dir`), `--resume`, and `--no-cache` in `scripts/crate_coverage.py`.
- **Measurements:**
  - Parallel uncached coverage: **561.4s** (down from ~17 min sequential).
  - Cached coverage: **8.9s**; `--resume` with 1 invalidated crate: **1.7s**.
  - Verified byte-for-byte equality across `round11.json`, `round12.json` (uncached parallel), cached run, and resumed run.
- **Report:** [round12.json](file:///C:/vault/Blood%20Anything/base/docs/reports/round12.json)
