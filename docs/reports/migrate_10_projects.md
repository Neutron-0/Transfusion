# `transfusion migrate` — 10-Project Evaluation Report

- **Date / Sandbox image**: `tf-sandbox:latest` (`--network=none`, deterministic, no AI)
- **Total projects**: 10 (local example/held-out suites + real outside third-party MIT crates cached locally)
- **Gate 1 passed**: 10/10
- **Gate 2 passed**: 6/10
- **Pure Blood**: 6/10 · **Hybrid**: 4/10
- **Source unchanged**: 10/10
- **Aggregate Native Functions**: 41/99 (41.41%)
- **Aggregate Native Lines**: 970/1979 (49.01%)

> **Accounting rule**: Bridged functions/lines are **never** counted as converted or native.

## Summary Table

| # | Project | Origin | Category | Commit | Mode | Gate 1 | Gate 2 | Native fn% | Native line% | Bridged fn% | Blocked fn% | Unchanged | Top Blocker |
|---|---------|--------|----------|--------|------|--------|--------|-----------:|-------------:|------------:|------------:|-----------|-------------|
| 1 | `expr_calc` | `written_by_us` | `written_by_us_example_suite` | `repo@438054a804ba` | `pure_blood` | PASS | PASS | 100.0% (10/10) | 100.0% (227/227) | 0.0% | 0.0% | yes | none (pure Blood) |
| 2 | `rec_store` | `written_by_us` | `written_by_us_example_suite` | `repo@438054a804ba` | `hybrid` | PASS | FAIL | 0.0% (0/11) | 0.0% (0/234) | 18.2% | 81.8% | yes | unsupported_feature (x7) |
| 3 | `text_grep` | `written_by_us` | `written_by_us_example_suite` | `repo@438054a804ba` | `pure_blood` | PASS | PASS | 100.0% (7/7) | 100.0% (140/140) | 0.0% | 0.0% | yes | none (pure Blood) |
| 4 | `csv_summary` | `written_by_us` | `written_by_us_held_out` | `repo@438054a804ba` | `pure_blood` | PASS | PASS | 100.0% (5/5) | 100.0% (96/96) | 0.0% | 0.0% | yes | none (pure Blood) |
| 5 | `text_wc` | `written_by_us` | `written_by_us_held_out` | `repo@438054a804ba` | `pure_blood` | PASS | PASS | 100.0% (4/4) | 100.0% (79/79) | 0.0% | 0.0% | yes | none (pure Blood) |
| 6 | `adimsaenko/eip55-checksum` | `outside` | `outside_previously_tried` | `bc9aec23a53b` | `pure_blood` | PASS | PASS | 100.0% (8/8) | 100.0% (197/197) | 0.0% | 0.0% | yes | none (pure Blood) |
| 7 | `06-85/semcmp` | `outside` | `outside_previously_tried` | `08c27c73da01` | `hybrid` | PASS | FAIL | 0.0% (0/24) | 0.0% (0/228) | 16.7% | 79.2% | yes | unsupported_feature (x9) |
| 8 | `sarev-p/crc-tool` | `outside` | `outside_previously_tried` | `34cbc8d68ea7` | `hybrid` | PASS | FAIL | 0.0% (0/12) | 0.0% (0/342) | 25.0% | 75.0% | yes | unsupported_feature (x9) |
| 9 | `italiy1912/eip55-sum` | `outside` | `outside_previously_tried` | `cf57b718ebd4` | `pure_blood` | PASS | PASS | 100.0% (7/7) | 100.0% (231/231) | 0.0% | 0.0% | yes | none (pure Blood) |
| 10 | `clajax/hexdump-viewer` | `outside` | `outside_previously_tried` | `6e15e63f65ea` | `hybrid` | PASS | FAIL | 0.0% (0/11) | 0.0% (0/205) | 18.2% | 81.8% | yes | unsupported_feature (x8) |

## Reproducing

```powershell
$env:PYTHONPATH = 'src'
python scripts/migrate_eval_10.py
```

## Previously-Tried Outside Apps (Earlier Batch — Not New)

> **Correction**: The 5 outside apps recorded in `docs/reports/migrate_new5_projects.json` (`0averj/anagram-grouper`, `azman82/abidec-rs`, `b6994/gmatch`, `ete325/keccak-selector`, `era-plokhay/field-splitter-rs`) had **already been evaluated** in earlier `outside_dev` / `outside_held_out_new5` reports and must **not** be called "new". On this branch after merging `monomorph-mini-std` and fixing `migrate_whole.py`, `azman82/abidec-rs` and `ete325/keccak-selector` now pass as `pure_blood` (100% Blood with parity; see `tests/test_migrate_matches_convert.py`).

## 5 Truly New Outside Projects (One-Shot, Unchanged)

Verified 0 hits across `docs/reports/`, `scripts/`, and `tests/` before cloning. Run **once**, unchanged (`docs/reports/migrate_new5_truly_fresh.json`). Bridged code is never counted as converted.

| Project | Origin | Commit | Kind | Mode | Gate 1 | Gate 2 | Native fn% | Native line% | Spans Extracted | Unchanged |
|---------|--------|--------|------|------|--------|--------|-----------:|-------------:|----------------:|-----------|
| `ankov-08/durparse` | `outside` | `25b1d9e4f141` | `bin` | `hybrid` | PASS | FAIL | 0.0% (0/7) | 0.0% (0/208) | 18 | yes |
| `somniasqrt/crabsay` | `outside` | `e068e96d57e3` | `bin` | `hybrid` | PASS | FAIL | 0.0% (0/6) | 0.0% (0/142) | 7 | yes |
| `SHUBHUPADHYAY79/logscan` | `outside` | `ad97c6900f71` | `bin` | `hybrid` | PASS | FAIL | 0.0% (0/1) | 0.0% (0/25) | 1 | yes |
| `woott07/rust-cli-toolkit` | `outside` | `22dabd71d88c` | `bin` | `hybrid` | PASS | FAIL | 0.0% (0/19) | 0.0% (0/378) | 18 | yes |
| `LinarkDMC/rustcii` | `outside` | `45de5971898a` | `bin` | `hybrid` | PASS | FAIL | 0.0% (0/39) | 0.0% (0/1883) | 81 | yes |

**Aggregate (5 truly new outside projects)**: Gate 1 PASS `5/5`, Gate 2 PASS `0/5`, Native Functions `0/72` (`0.0%`), Native Lines `0/2636` (`0.0%`), Source Unchanged `5/5`.
