# Independent Engineering Audit

**Repository:** `Neutron-0/transfusion`  
**Branch / HEAD:** `overhaul/original-readme-visuals` (`bcfe3e3`, branched from `main` at `9e33866`)  
**Audit Date:** 2026-12-29  
**Local Host Toolchain (Windows 11):** Python 3.12.10, Node v26.15.1, `blood 0.0.25 (#02fef4fd, store vintage #e480e909)`, `rustc 1.101.0`, `gcc` (MinGW). `clang`, `wasm-ld`, and `ffmpeg` are not installed natively on host; `r2b-e2e:latest` Docker image provides Ubuntu 24.04 + `blood 0.0.25` + `clang 18.1.3`.

> Historical note: Earlier audits of `Neutron-0/mnemo` (`5bc57cf`) and `890d885` are superseded by this audit.

---

## Verified Baseline Results

| Check | Result | Scope & Evidence |
|---|---|---|
| `python -m unittest discover -s tests` (Windows 11, at `9e33866`) | **285 ran, 0 failed, 0 errors, 12 skipped** | Skips: unprivileged Windows symlinks, missing `clang`/`cc`/`wasm-ld` |
| `python -m unittest tests/test_migration.py tests/test_api.py` (at `bcfe3e3`) | **11 ran, 0 failed, 0 errors** | Verifies canonical `transfusion.json` via `plan_path(out)` and legacy `.mnemo` migration |
| `python scripts/audit.py` | **Passed** | Sealed Linux/macOS benchmark & replay evidence internally consistent |
| `python scripts/check_docs.py` | **Passed** | 209 local links, 33 demo elements, SVGs, version `0.1.0` |
| `node scripts/check_demo.mjs` | **Passed** | Full 16×12 and reduced 1×1 Pixelmatch Wasm replay |
| `blood check` on `examples/pixelmatch/port` & `examples/distance/port` | **Passed (`ok: check`)** | Executed via `blood.exe 0.0.25` on Windows 11 |
| `r2b-e2e:latest` Blood compilation & execution (`produce_demo_video.py`) | **Passed** | Translated `square.py` → compiled `port.blood` with `blood 0.0.25` + `clang 18.1.3` → executed binary → detected injected defect (`Expected 1, got 2`) → repaired & re-verified |
| GitHub Actions `verify-windows` (`52365212596` & `52363728093`) | **Passed** | CLI, unit suite, audit, docs, demo on `windows-latest` |
| GitHub Actions `verify (ubuntu-24.04)` & `verify (macos-26)` (`52365212596`) | **Failed -> Fixed in `bcfe3e3`** | Both failed at `scripts/verify_distance.py` looking for `out / "mnemo.json"` instead of `plan_path(out)` (`transfusion.json`); fixed in `bcfe3e3` (pending CI re-run on push) |

---

## Current Findings & Remaining Risks

### High

1. **Windows Native Blood Linking Requires External Clang + Windows SDK**
   - `blood.exe 0.0.25` runs `blood check` natively on Windows, and the 285-test suite + Node/Wasm fixtures pass, but `blood build` / native shared-library linking on Windows requires `clang.exe` and Windows SDK/MSVC libraries.
   - `verify-windows` in CI validates CLI, static translation, differential command/HTTP verification, and offline Wasm replay, not native Windows `blood build`.

2. **Rust Frontend Bounded Subset (`src/transfusion/translate_rust.py`)**
   - Supports scalars, `&[u8]`, `for` ranges, tuple `let`, scalar macros (`assert*`, `matches!`, `dbg!`, `panic!`), and byte iterators (`filter`, `skip`, `take`, `map`, `sum`, `product`, `fold`, `count`, `any`, `all`).
   - Structs, enums, traits, generics, and `Option`/`Result` are unsupported and reported as `skipped` or `TODO` stubs.

### Medium

3. **Demo MP4 & WebP Encoding Blocked Locally by Missing `ffmpeg`**
   - `scripts/produce_demo_video.py` executes real `blood 0.0.25` compilation/execution and renders 8 scenes, but `ffmpeg` is not installed on the Windows host (and outbound Docker Hub pulls timed out), so `transfusion-demo.mp4` and `transfusion-demo.webp` are not yet encoded locally.

4. **Visual Asset Overhaul Needed**
   - `docs/assets/cover.svg` and `docs/assets/social.svg` still contain pre-rebrand `mnemo` graphics until `scripts/art.py` is re-run with the redesigned `logo.svg`.
   - `docs/assets/logo.svg` (brackets + blood drop), `docs/assets/hero.svg` (3-box rectangle), and custom badge SVGs should be replaced with a cohesive, non-medical, editorial Transfusion visual system.

### Low

5. **Ubuntu & macOS CI Verification Pending Push of `bcfe3e3`+**
   - `bcfe3e3` fixes the `verify_distance.py` `plan_path(out)` failure seen in `52365212596`; full green CI across all 3 OSes (`ubuntu-24.04`, `macos-26`, `windows-latest`) must be confirmed after pushing.
