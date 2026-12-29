#!/usr/bin/env python3
"""One-command honest Rust-vs-Blood microbenchmark & crate verification runner.

Runs all compilation, verification, and timing inside --network=none Docker
(tf-sandbox:latest). Never hand-edits generated Blood or benchmark numbers.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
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

RUST_FLAGS = "-C opt-level=3 -C overflow-checks=yes"
BLOOD_FLAGS = "--release --opt 3"
STRIP_FLAGS = "--strip-all"

BENCHMARKS = [
    ("gcd", "bench_gcd", [1, 10, 100], 55_000_000),
    ("collatz", "bench_collatz", [1, 10, 100], 4_000_000),
    ("prime_count", "bench_prime_count", [1, 10, 100], 4_200_000),
    ("fixed_point", "bench_fixed_point", [1, 10, 100], 270_000_000),
    ("struct_sim", "bench_struct_sim", [1, 10, 100], 750_000_000),
    ("enum_fsm", "bench_enum_fsm", [1, 10, 100], 1_050_000_000),
]


def _run_sandbox_simple(cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "run", "--rm", "--network=none", DEFAULT_SANDBOX_IMAGE, "sh", "-c", cmd],
        capture_output=True, text=True, timeout=60,
    )


def _env_info() -> dict[str, str]:
    proc = _run_sandbox_simple(
        'rustc --version && blood --version && clang --version | head -n 1 && '
        'lscpu | grep -m1 "Model name:" | sed "s/Model name:[[:space:]]*//" && nproc'
    )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return {
        "sandbox_image": DEFAULT_SANDBOX_IMAGE,
        "rustc": lines[0] if len(lines) > 0 else "unknown",
        "blood": lines[1] if len(lines) > 1 else "unknown",
        "clang": lines[2] if len(lines) > 2 else "unknown",
        "cpu_model": lines[3] if len(lines) > 3 else "unknown",
        "cpus": lines[4] if len(lines) > 4 else "unknown",
        "rust_flags": RUST_FLAGS,
        "blood_flags": BLOOD_FLAGS,
        "strip_flags": STRIP_FLAGS,
    }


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


def _stats(samples: list[float]) -> dict:
    qs = statistics.quantiles(samples, n=4, method="inclusive")
    q1, med, q3 = qs[0], qs[1], qs[2]
    return {
        "median_ms": round(med, 3),
        "q1_ms": round(q1, 3),
        "q3_ms": round(q3, 3),
        "iqr_ms": round(q3 - q1, 3),
    }


def _verdict(r: dict, b: dict) -> str:
    # Call it a tie if IQRs overlap or median difference is within run-to-run noise.
    overlap = max(r["q1_ms"], b["q1_ms"]) <= min(r["q3_ms"], b["q3_ms"])
    within_iqr = abs(r["median_ms"] - b["median_ms"]) <= max(r["iqr_ms"], b["iqr_ms"])
    if overlap or within_iqr:
        return "tie"
    return "blood_faster" if b["median_ms"] < r["median_ms"] else "blood_slower"


def _measure_pair(work: Path, arg: str, warmups: int, runs: int, timeout: int = 300) -> dict:
    def run_pass(tag: str) -> tuple[list[float], list[int], list[float], list[int]]:
        lines = [
            f"for i in $(seq 1 {warmups}); do ./rust_bin {arg} >/dev/null; ./blood_bin {arg} >/dev/null; done",
            f": > rust_{tag}.txt; : > blood_{tag}.txt",
            f"for i in $(seq 1 {runs}); do",
            f"  if [ $((i % 2)) -eq 0 ]; then",
            f"    ./timer ./rust_bin {arg} | tail -n 1 >> rust_{tag}.txt",
            f"    ./timer ./blood_bin {arg} | tail -n 1 >> blood_{tag}.txt",
            f"  else",
            f"    ./timer ./blood_bin {arg} | tail -n 1 >> blood_{tag}.txt",
            f"    ./timer ./rust_bin {arg} | tail -n 1 >> rust_{tag}.txt",
            f"  fi",
            "done",
        ]
        tproc = _run_in_sandbox(work, "\n".join(lines), timeout=timeout)
        if tproc.returncode != 0:
            raise RuntimeError(f"timing {tag} failed: {tproc.stderr}")

        def parse(p: Path) -> tuple[list[float], list[int]]:
            ms, rss = [], []
            for ln in p.read_text().splitlines():
                parts = ln.strip().split()
                if len(parts) == 3:
                    ms.append(int(parts[0]) / 1e6)
                    rss.append(int(parts[1]))
            return ms, rss

        return (*parse(work / f"rust_{tag}.txt"), *parse(work / f"blood_{tag}.txt"))

    r1, rr1, b1, br1 = run_pass("p1")
    r2, rr2, b2, br2 = run_pass("p2")
    r_all, b_all = r1 + r2, b1 + b2
    rs, bs = _stats(r_all), _stats(b_all)
    rs1, bs1 = _stats(r1), _stats(b1)
    rs2, bs2 = _stats(r2), _stats(b2)
    return {
        "runs_per_pass": runs,
        "passes": 2,
        "warmups": warmups,
        "rust": rs,
        "blood": bs,
        "pass1": {"rust_median_ms": rs1["median_ms"], "rust_iqr_ms": rs1["iqr_ms"],
                  "blood_median_ms": bs1["median_ms"], "blood_iqr_ms": bs1["iqr_ms"],
                  "verdict": _verdict(rs1, bs1)},
        "pass2": {"rust_median_ms": rs2["median_ms"], "rust_iqr_ms": rs2["iqr_ms"],
                  "blood_median_ms": bs2["median_ms"], "blood_iqr_ms": bs2["iqr_ms"],
                  "verdict": _verdict(rs2, bs2)},
        "rust_peak_rss_kb": max(rr1 + rr2),
        "blood_peak_rss_kb": max(br1 + br2),
        "ratio_rust_over_blood": round(rs["median_ms"] / bs["median_ms"], 3) if bs["median_ms"] > 0 else 0.0,
        "verdict": _verdict(rs, bs),
    }


def run_empty_benchmark(warmups: int, runs: int) -> dict:
    with TemporaryDirectory(prefix="tf-bench-empty-") as tmp:
        work = Path(tmp)
        (work / "timer.c").write_text(TIMER_C, encoding="utf-8")
        (work / "rust_drv.rs").write_text("fn main() {}\n", encoding="utf-8")
        bdir = work / "bpkg"
        (bdir / "src").mkdir(parents=True)
        (bdir / "package.blood").write_text('Package {\n    name: "empty"\n    version: "0.1.0"\n}\n', encoding="utf-8")
        (bdir / "src" / "main.blood").write_text("pub fn main() {}\n", encoding="utf-8")
        comp_cmd = (
            "cc -O2 timer.c -o timer && "
            f"./timer rustc {RUST_FLAGS} rust_drv.rs -o rust_bin >rust_t.txt && "
            f"cd bpkg && ../timer blood build main {BLOOD_FLAGS} -o ../blood_bin >../blood_t.txt && "
            f"cd .. && strip {STRIP_FLAGS} rust_bin && strip {STRIP_FLAGS} blood_bin"
        )
        cproc = _run_in_sandbox(work, comp_cmd, timeout=180)
        if cproc.returncode != 0:
            return {"name": "empty", "status": "failed", "reason": cproc.stderr}
        m = _measure_pair(work, "", warmups, runs)
        return {
            "name": "empty",
            "status": "verified",
            "n": 0,
            "translation_ms": 0.0,
            "rust_compile_ms": round(int((work / "rust_t.txt").read_text().splitlines()[-1].split()[0]) / 1e6, 2),
            "blood_compile_ms": round(int((work / "blood_t.txt").read_text().splitlines()[-1].split()[0]) / 1e6, 2),
            "rust_bin_bytes": (work / "rust_bin").stat().st_size,
            "blood_bin_bytes": (work / "blood_bin").stat().st_size,
            **m,
        }


def run_one_benchmark(name: str, entry_fn: str, check_ns: list[int], bench_n: int,
                      warmups: int, runs: int) -> dict:
    src_path = ROOT / "benches" / f"{name}.rs"
    src_text = src_path.read_text(encoding="utf-8")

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

        comp_cmd = (
            "cc -O2 timer.c -o timer && "
            f"./timer rustc {RUST_FLAGS} rust_drv.rs -o rust_bin >rust_t.txt && "
            f"cd bpkg && ../timer blood build main {BLOOD_FLAGS} -o ../blood_bin >../blood_t.txt && "
            f"cd .. && strip {STRIP_FLAGS} rust_bin && strip {STRIP_FLAGS} blood_bin"
        )
        cproc = _run_in_sandbox(work, comp_cmd, timeout=180)
        if cproc.returncode != 0:
            return {"name": name, "status": "failed", "translation_ms": round(translation_ms, 2),
                    "reason": f"compile failed: {(cproc.stdout + cproc.stderr).strip()[-600:]}"}

        rust_compile_ms = int((work / "rust_t.txt").read_text().splitlines()[-1].split()[0]) / 1e6
        blood_compile_ms = int((work / "blood_t.txt").read_text().splitlines()[-1].split()[0]) / 1e6
        rust_bin_bytes = (work / "rust_bin").stat().st_size
        blood_bin_bytes = (work / "blood_bin").stat().st_size

        for n in [*check_ns, bench_n]:
            vproc = _run_in_sandbox(work, f"./rust_bin {n} && ./blood_bin {n}")
            if vproc.returncode != 0:
                return {"name": name, "status": "failed", "reason": f"verify run failed at N={n}: {vproc.stderr}"}
            outs = [ln.strip() for ln in vproc.stdout.splitlines() if ln.strip()]
            if len(outs) != 2 or outs[0] != outs[1]:
                return {"name": name, "status": "failed", "reason": f"output mismatch at N={n}: {outs}"}

        m = _measure_pair(work, str(bench_n), warmups, runs, timeout=300)
        return {
            "name": name,
            "status": "verified",
            "n": bench_n,
            "translation_ms": round(translation_ms, 2),
            "rust_compile_ms": round(rust_compile_ms, 2),
            "blood_compile_ms": round(blood_compile_ms, 2),
            "rust_bin_bytes": rust_bin_bytes,
            "blood_bin_bytes": blood_bin_bytes,
            **m,
        }


def _crate_summary() -> list[dict]:
    from rewind_benchmark import count_rewind_functions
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
        total, _ = count_rewind_functions(path)
        verified = 0
        if "rewind" in label:
            proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "rewind_benchmark.py"),
                                   "--rewind", str(path)], capture_output=True, text=True)
            m = re.search(r"Verified rewind functions:\s*(\d+)/(\d+)", proc.stdout)
            if m:
                verified, total = int(m.group(1)), int(m.group(2))
        out.append({"crate": label, "sha": sha, "verified": verified, "total": total})
    return out


def write_draft_md(data: dict) -> None:
    e = data["env"]
    lines = [
        "# Microbenchmarks Draft (Generated — Do Not Edit by Hand)",
        "",
        f"> **Microbenchmarks** inside `{e['sandbox_image']}` (`--network=none`). CPU: `{e['cpu_model']}` ({e['cpus']} vCPUs).",
        f"> Rust: `{e['rustc']}` (`{e['rust_flags']}`) + `strip {e['strip_flags']}`.",
        f"> Blood: `{e['blood']}` (`{e['blood_flags']}`) + `{e['clang']}` + `strip {e['strip_flags']}`.",
        f"> Protocol: `3` warmups + `2 × 20` alternating runs per benchmark (`40` timed runs each). Differences within IQR noise are marked `tie`.",
        "",
        "| Microbenchmark | N | Rust median (IQR) | Blood median (IQR) | Ratio (Rust/Blood) | Verdict | Peak RSS (R / B) | Stripped Bin (R / B) | Compile (R / B) | Translate |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for row in data["benchmarks"]:
        if row["status"] != "verified":
            lines.append(f"| {row['name']} | — | FAILED | FAILED | — | failed | — | — | — | {row.get('translation_ms', '—')} ms ({row['reason']}) |")
            continue
        r, b = row["rust"], row["blood"]
        r_s = f"{r['median_ms']:.2f} ms ({r['iqr_ms']:.2f})"
        b_s = f"{b['median_ms']:.2f} ms ({b['iqr_ms']:.2f})"
        ratio = f"{row['ratio_rust_over_blood']:.2f}×"
        rss = f"{row['rust_peak_rss_kb']} / {row['blood_peak_rss_kb']} KiB"
        sz = f"{row['rust_bin_bytes'] // 1024} / {row['blood_bin_bytes'] // 1024} KiB"
        comp = f"{row['rust_compile_ms']:.0f} / {row['blood_compile_ms']:.0f} ms"
        lines.append(f"| {row['name']} | {row['n']:,} | {r_s} | {b_s} | {ratio} | {row['verdict']} | {rss} | {sz} | {comp} | {row['translation_ms']:.0f} ms |")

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
    parser.add_argument("--runs", type=int, default=20)
    args = parser.parse_args()

    env = _env_info()
    benches = [run_empty_benchmark(args.warmups, args.runs)]
    benches.extend(run_one_benchmark(n, fn, checks, bn, args.warmups, args.runs) for n, fn, checks, bn in BENCHMARKS)
    crates = _crate_summary()
    data = {"env": env, "benchmarks": benches, "crates": crates}
    (ROOT / "benches" / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    write_draft_md(data)
    print(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
