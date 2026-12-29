# Benchmark Draft (Generated — Do Not Edit by Hand)

Environment: `tf-sandbox:latest` (`--network=none`) · `rustc 1.103.0-nightly (1e69bab43 2026-12-19)` (`-C opt-level=3 -C overflow-checks=yes`) vs `blood 0.0.25 (store vintage #e480e909)` (`--release --opt 3`) · `Ubuntu clang version 18.1.3 (1ubuntu1)`.

| Benchmark | N | Rust median (spread) | Blood median (spread) | Ratio (Rust/Blood) | Peak RSS Rust / Blood | Binary Rust / Blood | Compile Rust / Blood | Translate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| gcd | 50,000 | 3.08 ms (2.90–4.49) | 2.57 ms (2.34–3.71) | 1.20× | 2076 / 1824 KiB | 4426 / 149 KiB | 126 / 703 ms | 515 ms |
| collatz | 50,000 | 9.68 ms (9.12–10.93) | 8.34 ms (8.15–9.18) | 1.16× | 2076 / 1688 KiB | 4426 / 149 KiB | 132 / 700 ms | 509 ms |
| prime_count | 40,000 | 3.65 ms (3.40–4.84) | 3.00 ms (2.78–4.98) | 1.22× | 2076 / 1832 KiB | 4426 / 149 KiB | 129 / 703 ms | 496 ms |
| fixed_point | 500,000 | 3.73 ms (3.42–4.55) | 3.07 ms (2.91–3.77) | 1.22× | 2024 / 1832 KiB | 4426 / 149 KiB | 132 / 707 ms | 526 ms |
| struct_sim | 500,000 | 2.81 ms (2.61–3.93) | 2.34 ms (2.14–3.28) | 1.20× | 2076 / 1832 KiB | 4426 / 149 KiB | 127 / 726 ms | 542 ms |
| enum_fsm | 500,000 | 2.70 ms (2.48–4.05) | 2.67 ms (2.31–3.40) | 1.01× | 2076 / 1832 KiB | 4427 / 149 KiB | 128 / 708 ms | 514 ms |

## Pinned Crate Verification Coverage (Production Functions, `#[test]` Excluded)

| Crate | Pinned SHA | Verified / Total |
| --- | --- | ---: |
| Neutron-0/rewind | `81bc546` | 8 / 274 |
| Neutron-0/Rustrict | `6cf518e` | 0 / 1432 |
| Spine | `92efabd` | 0 / 2659 |
| Dex (src-tauri) | `81d3ed9` | 0 / 2074 |
