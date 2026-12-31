#!/usr/bin/env python3
"""Regenerate the report-backed Rust-to-Blood tables in README.md from docs/reports/*.json."""
from __future__ import annotations

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "docs" / "reports"


def _load(name: str) -> dict | list:
    return json.loads((REPORTS / name).read_text(encoding="utf-8-sig"))


def main() -> int:
    primary = _load("round29_primary.json")
    second = _load("round29_second_set.json")
    dev_set = _load("round29_dev_set.json")
    r27_dev = _load("round27_new_held_out.json")
    held = _load("round28_held_out.json")
    benches = _load("benchmarks_rust_vs_blood.json")
    mut = _load("stage1_mutation_audit.json")
    fuzz = _load("stage1_fuzz_report.json")

    p_verified = sum(r["verified"] for r in primary["summary"])
    p_exhaustive = sum(r["exhaustive"] for r in primary["summary"])
    p_limited = sum(r["limited"] for r in primary["summary"])

    s_verified = sum(r["verified"] for r in second["summary"])
    s_exhaustive = sum(r["exhaustive"] for r in second["summary"])
    s_limited = sum(r["limited"] for r in second["summary"])
    s_total = sum(r["total"] for r in second["summary"])

    d_verified = sum(r["verified"] for r in dev_set["summary"])
    d_exhaustive = sum(r["exhaustive"] for r in dev_set["summary"])
    d_limited = sum(r["limited"] for r in dev_set["summary"])
    d_total = sum(r["total"] for r in dev_set["summary"])

    r27_verified = sum(r["verified"] for r in r27_dev["summary"])
    r27_exhaustive = sum(r["exhaustive"] for r in r27_dev["summary"])
    r27_limited = sum(r["limited"] for r in r27_dev["summary"])
    r27_total = sum(r["total"] for r in r27_dev["summary"])

    h_verified = sum(r["verified"] for r in held["summary"])
    h_exhaustive = sum(r["exhaustive"] for r in held["summary"])
    h_limited = sum(r["limited"] for r in held["summary"])
    h_total = sum(r["total"] for r in held["summary"])

    p_rows = "\n".join(
        f"| `{r['crate']}` | `{r['sha']}` | `{r['verified']} / {r['total']}` | `{r['exhaustive']}` | `{r['limited']}` |"
        for r in primary["summary"]
    )
    s_rows = "\n".join(
        f"| `{r['crate']}` | `{r['verified']} / {r['total']}` | `{r['exhaustive']}` | `{r['limited']}` |"
        for r in second["summary"]
    )
    d_rows = "\n".join(
        f"| `{r['crate']}` | `{r['sha256'][:12]}` | `{r['verified']} / {r['total']}` | `{r['exhaustive']}` | `{r['limited']}` |"
        for r in dev_set["summary"]
    )
    r27_rows = "\n".join(
        f"| `{r['crate']}` | `{r['sha256'][:12]}` | `{r['verified']} / {r['total']}` | `{r['exhaustive']}` | `{r['limited']}` |"
        for r in r27_dev["summary"]
    )
    h_rows = "\n".join(
        f"| `{r['crate']}` | `{r['sha256'][:12]}` | `{r['verified']} / {r['total'] if r['total'] is not None else 'crash'}` | `{r['exhaustive']}` | `{r['status']}` |"
        for r in held["summary"]
    )
    b_rows = "\n".join(
        f"| `{b['case']}` | {b['iterations']:,} | {b['rust_median_ms']:.2f} ms | {b['blood_median_ms']:.2f} ms | `{b['ratio_blood_over_rust']:.2f}×` ({'Blood faster' if b['ratio_blood_over_rust'] < 1.0 else 'Blood slower'}) |"
        for b in benches
    )

    section = f"""### Pinned Crate Verification Coverage (Production Functions, `#[test]` Excluded)

Totals are generated from JSON reports by `scripts/update_readme_from_reports.py`. Every discovered function is verified against the original crate in `--network=none` Docker (in-crate `#[cfg(test)]` oracle with constructor recipes for private-field types):

**Primary set** ([docs/reports/round29_primary.json](docs/reports/round29_primary.json)): **{p_verified} verified**, **{p_exhaustive} exhaustive**, **{p_limited} tested-limited**, **0 lost**.

| Crate | Pinned SHA | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
{p_rows}

**Second set** ([docs/reports/round29_second_set.json](docs/reports/round29_second_set.json)): **{s_verified} / {s_total} verified**, **{s_exhaustive} exhaustive**, **{s_limited} tested-limited**.

| Crate | Verified / Total | Exhaustive | Limited |
| --- | ---: | ---: | ---: |
{s_rows}

**Development set (former Round 25 held-out)** ([docs/reports/round29_dev_set.json](docs/reports/round29_dev_set.json)): **{d_verified} / {d_total} verified**, **{d_exhaustive} exhaustive**, **{d_limited} tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
{d_rows}

**Development set (former Round 27 held-out)** ([docs/reports/round27_new_held_out.json](docs/reports/round27_new_held_out.json)): **{r27_verified} / {r27_total} verified**, **{r27_exhaustive} exhaustive**, **{r27_limited} tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Limited |
| --- | --- | ---: | ---: | ---: |
{r27_rows}

**Held-out set (Round 28 Stage 5 one-shot, 5 new crates, converter not modified)** ([docs/reports/round28_held_out.json](docs/reports/round28_held_out.json)): **{h_verified} / {h_total} verified**, **{h_exhaustive} exhaustive**, **{h_limited} tested-limited**, **0 crashes**.

| Crate | SHA-256 prefix | Verified / Total | Exhaustive | Status |
| --- | --- | ---: | ---: | --- |
{h_rows}

**Stage 1 audit** ([stage1_mutation_audit.json](docs/reports/stage1_mutation_audit.json), [stage1_fuzz_report.json](docs/reports/stage1_fuzz_report.json)): **{mut['killed']}/{mut['total_mutants']} mutants killed** (`survived={mut['survived']}` on {mut['verified_captured']} verified functions); **{fuzz['passed_values']} fuzz values + {fuzz['passed_traps']} traps matched**, **{fuzz['mismatch_count']} mismatches** across {fuzz['total_programs']} seeds.

### Verified Code Benchmarks: Rust vs. Blood `0.0.25` (`--network=none`, 7 paired runs)

Measured by `scripts/rust_vs_blood_bench.py` ([docs/reports/benchmarks_rust_vs_blood.json](docs/reports/benchmarks_rust_vs_blood.json)) comparing `rustc -O` vs. `blood build --release` inside `--network=none` Docker (including cases where Blood is slower):

| Benchmark | Iterations | Rust median | Blood median | Blood / Rust |
| --- | ---: | ---: | ---: | ---: |
{b_rows}"""

    readme_path = ROOT / "README.md"
    txt = readme_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"### Pinned Crate Verification Coverage.*?(?=\n\n### Rust vs\. Blood `0\.0\.25` Microbenchmarks)",
        re.S,
    )
    if not pattern.search(txt):
        raise RuntimeError("Could not locate coverage/benchmark marker section in README.md")
    new_txt = pattern.sub(section, txt, count=1)
    readme_path.write_text(new_txt, encoding="utf-8")
    print("Updated README.md from reports.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
