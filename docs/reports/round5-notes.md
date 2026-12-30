# Round 5 Audit & Coverage Notes

## 1. Cargo.lock Fallback Audit
Compared every `Cargo.lock.updated` in `$env:TEMP\tf-vendor-cache` against the corresponding source repository `Cargo.lock`:
- `Neutron-0/rewind` (`641cae61fdfb27ae`): 0 added, 0 removed, 0 changed (100.00% identical).
- `Neutron-0/Rustrict` (`4ac2276a416b9450`): 0 added, 0 removed, 0 changed (100.00% identical).
- `Spine/git-alternative` (`4b51703126143263`): 0 added, 0 removed, 0 changed (100.00% identical).
- `Dex/src-tauri` (`e22a447c51e14750`): 0 added, 0 removed, 0 changed (100.00% identical).
- `Spine/github-alternative/backend` (`945192edf95c1f37`): 0 added, 0 changed, 1 removed — local workspace crate `spine-index 0.1.0` (`source = None`, previously referenced only by `spine-merge 0.1.0`). No external dependency version changed.

## 2. E0603 Constructor Audit
`_find_public_tuple_ctors` (and the new symmetric `_find_public_field_getters`) do not add constructors or mutate any source crate. They only inspect `ir_methods` for existing pure pass-through public methods (`pub fn(x: T) -> Self { Self(x) }` / `pub fn(&self) -> T { self.field }`) and emit calls to those existing public methods inside the generated oracle harness in the disposable copy (`_record_crate_oracle_cases`).

## 3. Spine Backend `sqlx` `E0277` Diagnosis
- Error: `error[E0277]: the trait bound !: sqlx_core::io::Decode<'_> is not satisfied` (1,346 items in `round4.json`).
- `sqlx::query!` macro count in `Spine/github-alternative/backend/apps`: `0`. No `.sqlx/` directory exists.
- `sqlx-core 0.7.4` (`src/io/decode.rs`) implements `Decode<'_>` for `Bytes` and `()`, not `!`.
- Under pinned `nightly-2026-12-20`, Rust's never-type fallback resolves the type parameter in `sqlx-postgres 0.7.4` to `!`.
- Does **not** require a database. Marked blocked as an upstream `sqlx 0.7.4` / `nightly-2026-12-20` incompatibility (not patched or weakened).

## 4. Blocker Co-occurrence & `Path` Evidence
Scanned 1,017 functions/methods from cached `rustc_ir` output (`rewind`: 2 IR files; `Spine/git-alternative`: 25 IR files):
- Top exact blocker sets: generic function (52), generic impl (20), `pat:path` (16), closure + `Future` (15), generic method (14), generic method + `Vec` (13), `meth:is_empty` + `Vec` (8), `Vec` (6), `std::string::String` (4 alone, 6 with generic method).
- `Path` evidence: `ty:Path` unlocks only **2** items alone. Observed method calls include `Path.join` (266), `Path.exists` (104), `Path.parent` (27), `Path.is_dir` (22), `Path.is_file` (20), `Path.strip_prefix` (11), `Path.extension` (7), `Path.components` (5), `Path.with_extension` (5). Because `Path` requires OS/filesystem effects and full `OsStr`/non-UTF-8/platform separator semantics, it cannot match Rust exactly and was **not** started.
- Implemented combination:
  1. Fixed-size array (`[T; N]`) oracle formatting/parsing (`{:?}` + `json.loads`) for top-level returns and struct fields in `crate_port.py` (fixes `E0277` Display errors on `GitOid.as_bytes`, `ObjectId.as_bytes`, and unblocks `GitOid.from_bytes`, `ObjectId.from_bytes`, `AuthTranscript.new`).
  2. Read-only detection of existing public field getters (`_find_public_field_getters`) for private struct fields in the oracle harness (paired with `Tag.from_bytes` / `Tag.as_bytes` regression test).
  3. Normalize `std::string::String` / `alloc::string::String` to `str` alongside `String` in `rust_ir.py` and `crate_port.py`.

## 5. Verification
- `tests/test_crate_port.py`: 4/4 passed in Docker (`Tag.first_byte`, `Tag.as_bytes`, `Tag.from_bytes` verified).
- `scripts/run_local_ci.py`: passed (`Ran 312 tests in 77.040s`, `OK (skipped=5)`, `image=tf-sandbox-clean:latest`, `docker_skips=0`).
- `scripts/crate_coverage.py --vendor-cache $env:TEMP\tf-vendor-cache --out docs/reports/round5.json`: failed to load all 4 crates (`0` verified) because `$env:TEMP\tf-vendor-cache\641cae61fdfb27ae\vendor` contained 0 `Cargo.toml` files (external cache corruption after IR extraction). `README.md` retains the last clean coverage numbers from `docs/reports/round4.json` (`rewind 8/274`, `Spine 28/2301`).
