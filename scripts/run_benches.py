#!/usr/bin/env python3
"""One-command honest Rust-vs-Blood benchmark & crate verification runner.

Runs all compilation, verification, and timing inside --network=none Docker
(tf-sandbox:latest). Never hand-edits generated Blood or benchmark numbers.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.port import DEFAULT_SANDBOX_IMAGE, _run_in_sandbox
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood

TIMER_C = r"""
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    pid_t pid = fork();
    if (pid == 0) {
        execvp(argv[1], &argv[1]);
        _exit(127);
    }
    int status = 0;
    struct rusage ru;
    if (wait4(pid, &status, 0, &ru) < 0) return 3;
    clock_gettime(CLOCK_MONOTONIC, &t1);
    long long ns = (long long)(t1.tv_sec - t0.tv_sec) * 1000000000LL + (t1.tv_nsec - t0.tv_nsec);
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : 128;
    printf("%lld %ld %d\n", ns, ru.ru_maxrss, code);
    return code == 0 ? 0 : 1;
}
"""

BENCHMARKS = [
    ("gcd", "bench_gcd", [1, 10, 100], 50000),
    ("collatz", "bench_collatz", [1, 10, 100], 50000),
    ("prime_count", "bench_prime_count", [1, 10, 100], 40000),
    ("fixed_point", "bench_fixed_point", [1, 10, 100], 500000),
    ("struct_sim", "bench_struct_sim", [1, 10, 100], 500000),
    ("enum_fsm", "bench_enum_fsm", [1, 10, 100], 500000),
]


def _versions() -> dict[str, str]:
    proc = _run_sandbox_simple("rustc --version && blood --version && clang --version | head -n 1")
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return {
        "sandbox_image": DEFAULT_SANDBOX_IMAGE,
        "rustc": lines[0] if len(lines) > 0 else "unknown",
        "blood": lines[1] if len(lines) > 1 else "unknown",
        "clang": lines[2] if len(lines) > 2 else "unknown",
    }


def _run_sandbox_simple(cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "run", "--rm", "--network=none", DEFAULT_SANDBOX_IMAGE, "sh", "-c", cmd],
        capture_output=True, text=True, timeout=60,
    )


def _rust_driver(src_text: str, entry_fn: str) -> str:
    return (
        src_text
        + "\nfn main() {\n"
        + "    let arg = std::env::args().nth(1).expect(\"missing N\");\n"
        + "    let n: i64 = arg.parse().expect(\"bad N\");\n"
        + f"    println!(\"{{}}\", {entry_fn}(std::hint::black_box(n)));\n"
        + "}\n"
    )


def _blood_driver(blood_code: str, entry_symbol: str) -> str:
    return (
        blood_code
        + "\npub fn main() fails { std.sys.IoError, std.Malformed, std.Overflow } {\n"
        + "    provide { std.sys.Host } {\n"
        + "        let a = std.os.args()\n"
        + "        let n = std.num.parse_i64(a[0])?\n"
        + f"        let out = {entry_symbol}(n)\n"
        + '        std.sys.Stdio.write_out(std.bytes.of_str("${out}\\n").view_of())?\n'
        + "    }\n"
        + "}\n"
    )


def run_one_benchmark(name: str, entry_fn: str, check_ns: list[int], bench_n: int,
                      warmups: int, runs: int) -> dict:
    src_path = ROOT / "benches" / f"{name}.rs"
    src_text = src_path.read_text(encoding="utf-8")

    # 1. Translate with timing (no hand-editing).
    t0 = perf_counter_ns()
    try:
        ir = extract_rust_ir(src_path)
        lowered = lower_rust_ir_to_blood(ir, allow_enums=True)
    except Exception as exc:
        return {"name": name, "status": "failed", "reason": f"translation failed: {exc}"}
    translation_ms = (perf_counter_ns() - t0) / 1e6

    if entry_fn not in lowered["functions"]:
        reason = next((b["reason"] for b in lowered["blocked"] if b["name"] == entry_fn), "entry blocked")
        return {"name": name, "status": "failed", "translation_ms": round(translation_ms, 2), "reason": reason}

    entry_sym = lowered["functions"][entry_fn]["symbol"]

    with TemporaryDirectory(prefix=f"tf-bench-{name}-") as tmp:
        work = Path(tmp)
        (work / "timer.c").write_text(TIMER_C, encoding="utf-8")
        (work / "rust_drv.rs").write_text(_rust_driver(src_text, entry_fn), encoding="utf-8")
        bdir = work / "bpkg"
        (bdir / "src").mkdir(parents=True)
        (bdir / "package.blood").write_text('Package {\n    name: "bench"\n    version: "0.1.0"\n}\n', encoding="utf-8")
        (bdir / "src" / "main.blood").write_text(_blood_driver(lowered["blood_code"], entry_sym), encoding="utf-8")

        # 2. Compile timer + Rust release + Blood release inside --network=none container.
        comp_cmd = (
            "cc -O2 timer.c -o timer && "
            "./timer rustc -C opt-level=3 -C overflow-checks=yes rust_drv.rs -o rust_bin >rust_t.txt && "
            "cd bpkg && ../timer blood build main --release --opt 3 -o ../blood_bin >../blood_t.txt"
        )
        cproc = _run_in_sandbox(work, comp_cmd, timeout=180)
        if cproc.returncode != 0:
            return {
                "name": name,
                "status": "failed",
                "translation_ms": round(translation_ms, 2),
                "reason": f"compile failed: {(cproc.stdout + cproc.stderr).strip()[-600:]}",
            }

        rust_compile_ms = int((work / "rust_t.txt").read_text().splitlines()[-1].split()[0]) / 1e6
        blood_compile_ms = int((work / "blood_t.txt").read_text().splitlines()[-1].split()[0]) / 1e6
        rust_bin_bytes = (work / "rust_bin").stat().st_size
        blood_bin_bytes = (work / "blood_bin").stat().st_size

        # 3. Verify outputs match before timing.
        for n in [*check_ns, bench_n]:
            vproc = _run_in_sandbox(work, f"./rust_bin {n} && ./blood_bin {n}")
            if vproc.returncode != 0:
                return {"name": name, "status": "failed", "reason": f"verify run failed at N={n}: {vproc.stderr}"}
            outs = [ln.strip() for ln in vproc.stdout.splitlines() if ln.strip()]
            if len(outs) != 2 or outs[0] != outs[1]:
                return {"name": name, "status": "failed", "reason": f"output mismatch at N={n}: {outs}"}

        # 4. Warmups + alternating timed runs in a single sandbox invocation.
        lines = [
            f"for i in $(seq 1 {warmups}); do ./rust_bin {bench_n} >/dev/null; ./blood_bin {bench_n} >/dev/null; done",
            ": > rust_samples.txt; : > blood_samples.txt",
            f"for i in $(seq 1 {runs}); do",
            f"  if [ $((i % 2)) -eq 0 ]; then",
            f"    ./timer ./rust_bin {bench_n} | tail -n 1 >> rust_samples.txt",
            f"    ./timer ./blood_bin {bench_n} | tail -n 1 >> blood_samples.txt",
            f"  else",
            f"    ./timer ./blood_bin {bench_n} | tail -n 1 >> blood_samples.txt",
            f"    ./timer ./rust_bin {bench_n} | tail -n 1 >> rust_samples.txt",
            f"  fi",
            "done",
        ]
        # Note: `./timer ./rust_bin N` prints stdout of child then `ns rss code` on last line.
        tproc = _run_in_sandbox(work, "\n".join(lines), timeout=180)
        if tproc.returncode != 0:
            return {"name": name, "status": "failed", "reason": f"timing failed: {tproc.stderr}"}

        def parse_samples(path: Path) -> tuple[list[float], list[int]]:
            ms, rss = [], []
            for ln in path.read_text().splitlines():
                parts = ln.strip().split()
                if len(parts) == 3:
                    ms.append(int(parts[0]) / 1e6)
                    rss.append(int(parts[1]))
            return ms, rss

        r_ms, r_rss = parse_samples(work / "rust_samples.txt")
        b_ms, b_rss = parse_samples(work / "blood_samples.txt")
        r_med = statistics.median(r_ms)
        b_med = statistics.median(b_ms)
        return {
            "name": name,
            "status": "verified",
            "n": bench_n,
            "runs": len(r_ms),
            "warmups": warmups,
            "translation_ms": round(translation_ms, 2),
            "rust_compile_ms": round(rust_compile_ms, 2),
            "blood_compile_ms": round(blood_compile_ms, 2),
            "rust_bin_bytes": rust_bin_bytes,
            "blood_bin_bytes": blood_bin_bytes,
            "rust_median_ms": round(r_med, 3),
            "rust_spread_ms": [round(min(r_ms), 3), round(max(r_ms), 3)],
            "blood_median_ms": round(b_med, 3),
            "blood_spread_ms": [round(min(b_ms), 3), round(max(b_ms), 3)],
            "rust_peak_rss_kb": max(r_rss),
            "blood_peak_rss_kb": max(b_rss),
            "speedup_rust_over_blood": round(r_med / b_med, 3) if b_med > 0 else 0.0,
        }


def _count_prod_fns(repo_root: Path) -> int:
    from rewind_benchmark import count_rewind_functions
    prod, _ = count_rewind_functions(repo_root)
    return prod


def _crate_summary() -> list[dict]:
    from rewind_benchmark import main as _unused  # ensure importable
    # Run rewind_benchmark.py logic or count prod functions for rewind + 3 pinned crates on disk.
    crates = [
        ("Neutron-0/rewind", ROOT.parent / "rewind"),
        ("Neutron-0/Rustrict", Path(r"C:\vault\Rustrict")),
        ("Spine", Path(r"C:\vault\Spine")),
        ("Dex (src-tauri)", Path(r"C:\vault\Dex\src-tauri")),
    ]
    out = []
    for label, path in crates:
        if not path.exists():
            continue
        git_root = path if (path / ".git").exists() else path.parent
        sha = subprocess.run(["git", "-C", str(git_root), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True).stdout.strip()
        total = _count_prod_fns(path)
        verified = 0
        if "rewind" in label:
            # Run rewind_benchmark.py to get live verified count.
            proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "rewind_benchmark.py"),
                                   "--rewind", str(path)], capture_output=True, text=True)
            m = re.search(r"Verified rewind functions:\s*(\d+)/(\d+)", proc.stdout)
            if m:
                verified, total = int(m.group(1)), int(m.group(2))
        out.append({"crate": label, "sha": sha, "verified": verified, "total": total})
    return out


def write_draft_md(data: dict) -> None:
    v = data["versions"]
    lines = [
        "# Benchmark Draft (Generated — Do Not Edit by Hand)",
        "",
        f"Environment: `{v['sandbox_image']}` (`--network=none`) · `{v['rustc']}` (`-C opt-level=3 -C overflow-checks=yes`) vs `{v['blood']}` (`--release --opt 3`) · `{v['clang']}`.",
        "",
        "| Benchmark | N | Rust median (spread) | Blood median (spread) | Ratio (Rust/Blood) | Peak RSS Rust / Blood | Binary Rust / Blood | Compile Rust / Blood | Translate |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["benchmarks"]:
        if row["status"] != "verified":
            lines.append(f"| {row['name']} | — | FAILED | FAILED | — | — | — | — | {row.get('translation_ms', '—')} ms ({row['reason']}) |")
            continue
        r_sp = f"{row['rust_median_ms']:.2f} ms ({row['rust_spread_ms'][0]:.2f}–{row['rust_spread_ms'][1]:.2f})"
        b_sp = f"{row['blood_median_ms']:.2f} ms ({row['blood_spread_ms'][0]:.2f}–{row['blood_spread_ms'][1]:.2f})"
        ratio = f"{row['speedup_rust_over_blood']:.2f}×"
        rss = f"{row['rust_peak_rss_kb']} / {row['blood_peak_rss_kb']} KiB"
        sz = f"{row['rust_bin_bytes'] // 1024} / {row['blood_bin_bytes'] // 1024} KiB"
        comp = f"{row['rust_compile_ms']:.0f} / {row['blood_compile_ms']:.0f} ms"
        lines.append(f"| {row['name']} | {row['n']:,} | {r_sp} | {b_sp} | {ratio} | {rss} | {sz} | {comp} | {row['translation_ms']:.0f} ms |")

    lines += [
        "",
        "## Pinned Crate Verification Coverage (Production Functions, `#[test]` Excluded)",
        "",
        "| Crate | Pinned SHA | Verified / Total |",
        "| --- | --- | ---: |",
    ]
    for c in data["crates"]:
        lines.append(f"| {c['crate']} | `{c['sha']}` | {c['verified']} / {c['total']} |")
    lines.append("")
    (ROOT / "docs" / "benchmarks-draft.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--runs", type=int, default=12)
    args = parser.parse_args()

    versions = _versions()
    benches = [run_one_benchmark(n, fn, checks, bn, args.warmups, args.runs) for n, fn, checks, bn in BENCHMARKS]
    crates = _crate_summary()
    data = {"versions": versions, "benchmarks": benches, "crates": crates}
    (ROOT / "benches" / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    write_draft_md(data)
    print(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
