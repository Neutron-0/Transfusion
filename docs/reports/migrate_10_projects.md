# `transfusion migrate` — 10-Project Evaluation Report

- **Date / Sandbox image**: `tf-sandbox:latest` (`--network=none`, deterministic, no AI)
- **Total projects**: 10 (local example/held-out suites + real outside third-party MIT crates cached locally)
- **Gate 1 passed**: 10/10
- **Gate 2 passed**: 5/10
- **Pure Blood**: 5/10 · **Hybrid**: 5/10
- **Source unchanged**: 10/10
- **Aggregate Native Functions**: 37/101 (36.63%)
- **Aggregate Native Lines**: 776/1979 (39.21%)

> **Accounting rule**: Bridged functions/lines are **never** counted as converted or native.

## Summary Table

| # | Project | Category | Commit | Mode | Gate 1 | Gate 2 | Native fn% | Native line% | Bridged fn% | Blocked fn% | Unchanged | Top Blocker |
|---|---------|----------|--------|------|--------|--------|-----------:|-------------:|------------:|------------:|-----------|-------------|
| 1 | `expr_calc` | `local_example_suite` | `repo@2b5709b14e30` | `pure_blood` | PASS | PASS | 100.0% (10/10) | 100.0% (227/227) | 0.0% | 0.0% | yes | none (pure Blood) |
| 2 | `rec_store` | `local_example_suite` | `repo@2b5709b14e30` | `pure_blood` | PASS | PASS | 100.0% (11/11) | 100.0% (234/234) | 0.0% | 0.0% | yes | none (pure Blood) |
| 3 | `text_grep` | `local_example_suite` | `repo@2b5709b14e30` | `pure_blood` | PASS | PASS | 100.0% (7/7) | 100.0% (140/140) | 0.0% | 0.0% | yes | none (pure Blood) |
| 4 | `csv_summary` | `local_held_out` | `repo@2b5709b14e30` | `pure_blood` | PASS | PASS | 100.0% (5/5) | 100.0% (96/96) | 0.0% | 0.0% | yes | none (pure Blood) |
| 5 | `text_wc` | `local_held_out` | `repo@2b5709b14e30` | `pure_blood` | PASS | PASS | 100.0% (4/4) | 100.0% (79/79) | 0.0% | 0.0% | yes | none (pure Blood) |
| 6 | `adimsaenko/eip55-checksum` | `outside_third_party_dev` | `bc9aec23a53b` | `hybrid` | PASS | FAIL | 0.0% (0/9) | 0.0% (0/197) | 0.0% | 100.0% | yes | unsupported_feature (x7) |
| 7 | `06-85/semcmp` | `outside_third_party_dev` | `08c27c73da01` | `hybrid` | PASS | FAIL | 0.0% (0/24) | 0.0% (0/228) | 12.5% | 83.3% | yes | unsupported_feature (x9) |
| 8 | `sarev-p/crc-tool` | `outside_third_party_dev` | `34cbc8d68ea7` | `hybrid` | PASS | FAIL | 0.0% (0/12) | 0.0% (0/342) | 8.3% | 91.7% | yes | unsupported_feature (x11) |
| 9 | `italiy1912/eip55-sum` | `outside_third_party_held_out` | `cf57b718ebd4` | `hybrid` | PASS | FAIL | 0.0% (0/8) | 0.0% (0/231) | 0.0% | 100.0% | yes | unsupported_feature (x6) |
| 10 | `clajax/hexdump-viewer` | `outside_third_party_held_out` | `6e15e63f65ea` | `hybrid` | PASS | FAIL | 0.0% (0/11) | 0.0% (0/205) | 18.2% | 81.8% | yes | unsupported_feature (x8) |

## Differential & Fuzz Harness Results (15 seeds)

Command: `python scripts/migrate_fuzz.py --seed 0 --count 15` (Docker `--network=none`, image `tf-sandbox:latest`).

- **Total seeds**: 15 (`arith_trap`, `branch_loop`, `string_cli`, `exit_stderr`, `gcd_lib` × 3 each)
- **Pass (exact stdout/stderr/exit parity)**: 12
- **Trap match (overflow trapped in Blood with exit 101 + trap code vs release `rustc` wrap)**: 3 (`arith_trap` seeds 0, 5, 10)
- **Mismatch**: 0
- **Migrate fail**: 0
- **Original build fail**: 0
- **Source unchanged (all seeds)**: `True`
- **Native fn% on `lib+bin` seeds**: 50.0% (`arith_trap`, `branch_loop`, `gcd_lib`); 0.0% on `main()`-only seeds (`string_cli`, `exit_stderr`)

## Reproducing

```powershell
$env:PYTHONPATH = 'src'
python scripts/migrate_eval_10.py
python scripts/migrate_fuzz.py --seed 0 --count 15
```

## New 5 Projects (One-Shot, Unchanged)

See `docs/reports/migrate_new5_projects.json` (all 5 Gate 1 PASS, source unchanged, 0% native, bridged never counted as converted):

| Project | Mode | Gate 1 | Gate 2 | Native fn% | Native line% | Top Blocker |
|---------|------|--------|--------|-----------:|-------------:|-------------|
| `0averj/anagram-grouper` | `hybrid` | PASS | FAIL | 0.0% (0/9) | 0.0% (0/125) | `unsupported_feature: error: 1 definition(s) refused` |
| `azman82/abidec-rs` | `hybrid` | PASS | FAIL | 0.0% (0/18) | 0.0% (0/371) | `project_loading: no library targets found` |
| `b6994/gmatch` | `hybrid` | PASS | FAIL | 0.0% (0/19) | 0.0% (0/319) | `unsupported_feature: private function (not pub)` |
| `ete325/keccak-selector` | `hybrid` | PASS | FAIL | 0.0% (0/10) | 0.0% (0/359) | `unsupported_feature: unsupported method call chars` |
| `era-plokhay/field-splitter-rs` | `hybrid` | PASS | FAIL | 0.0% (0/9) | 0.0% (0/166) | `harness_blocker: unsupported inner return type for oracle comparison: char` |

## Repeated Failures (Failed Twice+)

- Outside CLI crates without a `[lib]` target (`project_loading: no library targets found`) fall back to hybrid Gate 1 only (e.g., `abidec-rs`).
- Blood `view_escapes` / `1 definition(s) refused` on borrowed slice/string returns and non-pure `std` methods (`chars`, `format!` specifiers, `BufRead`) repeatedly block both whole-program conversion and per-function verification on outside crates.
- `crate_port` oracle harness lacks inner `char` return comparison (`field-splitter-rs`) and skips non-`pub` private functions (`gmatch`).
- The newly merged `migrate_bridge` serialized `&mut` copy-back codecs and `migrate_modules` `rustc_spans` DefId/SCC byte-span patching are unit/integration-tested but not yet wired into `migrate.py`'s Gate 2 loop.
