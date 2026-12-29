# Microbenchmarks Draft (Generated — Do Not Edit by Hand)

> **Microbenchmarks** inside `tf-sandbox:latest` (`--network=none`). CPU: `Intel(R) Core(TM) i7-14700F` (16 vCPUs).
> Rust: `rustc 1.103.0-nightly (1e69bab43 2026-12-19)` (`-C opt-level=3 -C overflow-checks=yes`) + `strip --strip-all`.
> Blood: `blood 0.0.25 (store vintage #e480e909)` (`--release --opt 3`) + `Ubuntu clang version 18.1.3 (1ubuntu1)` + `strip --strip-all`.
> Protocol: `3` warmups + `2 × 20` alternating runs per benchmark (`40` timed runs each). Differences within IQR noise are marked `tie`.

| Microbenchmark | N | Rust median (IQR) | Blood median (IQR) | Ratio (Rust/Blood) | Verdict | Peak RSS (R / B) | Stripped Bin (R / B) | Compile (R / B) | Translate |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| empty | 0 | 2.38 ms (0.24) | 1.70 ms (0.33) | 1.40× | blood_faster | 2064 / 1488 KiB | 324 / 99 KiB | 97 / 618 ms | 0 ms |
| gcd | 55,000,000 | 601.88 ms (5.58) | 600.61 ms (8.09) | 1.00× | tie | 2092 / 1832 KiB | 333 / 149 KiB | 125 / 697 ms | 512 ms |
| collatz | 4,000,000 | 747.55 ms (2.35) | 699.07 ms (5.56) | 1.07× | blood_faster | 2076 / 1832 KiB | 333 / 149 KiB | 127 / 696 ms | 565 ms |
| prime_count | 4,200,000 | 608.70 ms (5.23) | 607.64 ms (3.14) | 1.00× | tie | 2092 / 1832 KiB | 333 / 149 KiB | 132 / 693 ms | 562 ms |
| fixed_point | 270,000,000 | 591.49 ms (4.83) | 607.72 ms (3.84) | 0.97× | blood_slower | 2092 / 1832 KiB | 333 / 149 KiB | 140 / 731 ms | 576 ms |
| struct_sim | 750,000,000 | 574.25 ms (3.20) | 578.45 ms (5.51) | 0.99× | tie | 2092 / 1832 KiB | 333 / 149 KiB | 133 / 691 ms | 550 ms |
| enum_fsm | 1,050,000,000 | 552.09 ms (4.79) | 1464.65 ms (7.72) | 0.38× | blood_slower | 2088 / 1832 KiB | 334 / 149 KiB | 143 / 679 ms | 539 ms |

## Pinned Crate Verification Coverage (Production Functions, `#[test]` Excluded)

Totals are counted by `rustc_parse` AST analysis (`scripts/crate_coverage.py`), and every discovered function is passed through `transfusion port` against the original `.rs` file:

| Crate | Pinned SHA | Verified / Total |
| --- | --- | ---: |
| Neutron-0/rewind | `81bc546` | 0 / 274 |
| Neutron-0/Rustrict | `6cf518e` | 0 / 1330 |
| Spine | `92efabd` | 0 / 2301 |
| Dex (src-tauri) | `81d3ed9` | 0 / 1425 |
