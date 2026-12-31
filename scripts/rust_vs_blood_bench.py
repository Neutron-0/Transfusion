#!/usr/bin/env python3
"""Benchmark verified Rust vs Blood functions inside --network=none Docker (including slower results)."""
from __future__ import annotations

import json
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.port import DEFAULT_SANDBOX_IMAGE
from transfusion.rust_ir import extract_rust_ir, lower_rust_ir_to_blood

BENCH_RS = r"""
pub fn is_binary_content(bytes: &[u8]) -> bool {
    let mut i: usize = 0;
    let limit = if bytes.len() < 8192 { bytes.len() } else { 8192 };
    while i < limit {
        if bytes[i] == 0 {
            return true;
        }
        i += 1;
    }
    false
}

pub fn from_u8_algo(b: u8) -> u8 {
    match b {
        1 => 1,
        2 => 2,
        _ => 0,
    }
}

pub fn sum_range(n: u64) -> u64 {
    let mut acc: u64 = 0;
    for i in 0..n {
        acc += i;
    }
    acc
}

pub fn slice_prefix(xs: &[u8], pre: &[u8]) -> bool {
    xs.starts_with(pre)
}

pub fn shift_pack_32(x: u32) -> u32 {
    let a = (x & 0xFFFF) as u16;
    let b = (x >> 16i32) as u16;
    ((b as u32) << 16i32) | (a as u32)
}
"""

RUST_MAIN = r"""
use std::hint::black_box;
fn main() {
    let case = std::env::args().nth(1).unwrap_or_default();
    let mut data = vec![65u8; 4096];
    data[4095] = 0;
    let pre = vec![65u8; 64];
    let mut sink: u64 = 0;
    match case.as_str() {
        "is_binary_content_4k" => {
            for _ in 0..50_000 { if is_binary_content(black_box(&data)) { sink += 1; } }
        }
        "from_u8_algo" => {
            for _ in 0..5_000_000 { sink += from_u8_algo(black_box(2)) as u64; }
        }
        "sum_range_1000" => {
            for _ in 0..200_000 { sink += sum_range(black_box(1000)); }
        }
        "slice_prefix_64" => {
            for _ in 0..500_000 { if slice_prefix(black_box(&data), black_box(&pre)) { sink += 1; } }
        }
        "shift_pack_32" => {
            for i in 0..5_000_000u32 { sink += shift_pack_32(black_box(i)) as u64; }
        }
        _ => {}
    }
    println!("{}", sink);
}
"""

BLOOD_MAIN_TMPL = r"""
fn make_vec_4k() -> Vec<u8> {
    let v = Vec.new<u8>()
    let i: u64 = 0u64
    while i < 4096u64 {
        if i == 4095u64 { v.push(0u8) } else { v.push(65u8) }
        i = i + 1u64
    }
    v
}
fn make_vec_64() -> Vec<u8> {
    let v = Vec.new<u8>()
    let i: u64 = 0u64
    while i < 64u64 {
        v.push(65u8)
        i = i + 1u64
    }
    v
}
pub fn main() -> u8 {
    let data = make_vec_4k()
    let pre = make_vec_64()
    let s1 = data.view_of()
    let s2 = pre.view_of()
    let sink: u64 = 0u64
    __BODY__
    if sink == 0u64 { return 1u8 }
    0u8
}
"""

CASES = {
    "is_binary_content_4k": (
        50_000,
        "let k: u64 = 0u64\n    while k < 50000u64 {\n        if port_is_binary_content(s1) { sink = sink + 1u64 }\n        k = k + 1u64\n    }",
    ),
    "from_u8_algo": (
        5_000_000,
        "let k: u64 = 0u64\n    while k < 5000000u64 {\n        sink = sink + port_from_u8_algo(2u8).to_u64()\n        k = k + 1u64\n    }",
    ),
    "sum_range_1000": (
        200_000,
        "let k: u64 = 0u64\n    while k < 200000u64 {\n        sink = sink + port_sum_range(1000u64)\n        k = k + 1u64\n    }",
    ),
    "slice_prefix_64": (
        500_000,
        "let k: u64 = 0u64\n    while k < 500000u64 {\n        if port_slice_prefix(s1, s2) { sink = sink + 1u64 }\n        k = k + 1u64\n    }",
    ),
    "shift_pack_32": (
        5_000_000,
        "let k: u32 = 0u32\n    while k < 5000000u32 {\n        sink = sink + port_shift_pack_32(k).to_u64()\n        k = k + 1u32\n    }",
    ),
}


def main() -> int:
    with TemporaryDirectory(prefix="tf-rvb-bench-") as tmp:
        work = Path(tmp)
        src = work / "lib.rs"
        src.write_text(BENCH_RS, encoding="utf-8")
        ir = extract_rust_ir(src, image=DEFAULT_SANDBOX_IMAGE)
        low = lower_rust_ir_to_blood(ir, allow_enums=True)

        rust_main = work / "bench_rust.rs"
        rust_main.write_text(BENCH_RS + "\n" + RUST_MAIN, encoding="utf-8")

        for cname, (_iters, body) in CASES.items():
            pkg = work / f"blood_{cname}"
            pkg.mkdir()
            (pkg / "package.blood").write_text('Package {\n    name: "bench"\n    version: "0.1.0"\n}\n', encoding="utf-8")
            (pkg / "bench.blood").write_text(low["blood_code"] + "\n" + BLOOD_MAIN_TMPL.replace("__BODY__", body), encoding="utf-8")

        runner = work / "run_bench.rs"
        runner.write_text(
            r"""
use std::process::Command;
use std::time::Instant;
fn main() {
    let cases = [
        ("is_binary_content_4k", 50000u64),
        ("from_u8_algo", 5000000u64),
        ("sum_range_1000", 200000u64),
        ("slice_prefix_64", 500000u64),
        ("shift_pack_32", 5000000u64),
    ];
    println!("[");
    for (idx, (c, iters)) in cases.iter().enumerate() {
        let mut r_times = Vec::new();
        let mut b_times = Vec::new();
        let b_bin = format!("/work/blood_{}/bench_bin", c);
        for _ in 0..7 {
            let t0 = Instant::now();
            let o1 = Command::new("/tmp/bench_rust").arg(c).output().expect("rust run");
            assert!(o1.status.success(), "rust bench failed for {}", c);
            r_times.push(t0.elapsed().as_secs_f64() * 1000.0);
            let sink: u64 = String::from_utf8_lossy(&o1.stdout).trim().parse().expect("sink");
            assert!(sink > 0, "sink zero for {}", c);

            let t1 = Instant::now();
            let o2 = Command::new(&b_bin).output().expect("blood run");
            assert!(o2.status.success(), "blood bench failed for {}", c);
            b_times.push(t1.elapsed().as_secs_f64() * 1000.0);
        }
        r_times.sort_by(|a, b| a.partial_cmp(b).unwrap());
        b_times.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let rm = r_times[r_times.len() / 2];
        let bm = b_times[b_times.len() / 2];
        let ratio = if rm > 0.0 { bm / rm } else { 0.0 };
        let comma = if idx + 1 < cases.len() { "," } else { "" };
        println!("  {{\"case\": \"{}\", \"iterations\": {}, \"rust_median_ms\": {:.3}, \"blood_median_ms\": {:.3}, \"ratio_blood_over_rust\": {:.2}}}{}", c, iters, rm, bm, ratio, comma);
    }
    println!("]");
}
""",
            encoding="utf-8",
            newline="\n",
        )

        build_cmds = ["rustc -O bench_rust.rs -o /tmp/bench_rust", "rustc -O run_bench.rs -o /tmp/run_bench"]
        for cname in CASES:
            build_cmds.append(f"(cd /work/blood_{cname} && blood build main --release -o /work/blood_{cname}/bench_bin)")
        build_cmds.append("/tmp/run_bench")
        cmd = " && ".join(build_cmds)
        proc = subprocess.run(
            ["docker", "run", "--rm", "--network=none", "-v", f"{work.resolve()}:/work", "-w", "/work", DEFAULT_SANDBOX_IMAGE, "sh", "-c", cmd],
            capture_output=True, text=True, timeout=240,
        )
        if proc.returncode != 0:
            print("STDERR:", proc.stderr, file=sys.stderr)
            print("STDOUT:", proc.stdout, file=sys.stderr)
            return proc.returncode
        out_path = ROOT / "docs" / "reports" / "benchmarks_rust_vs_blood.json"
        for line in proc.stdout.splitlines():
            pass
        # Extract JSON array from stdout
        idx = proc.stdout.rfind("[")
        data = json.loads(proc.stdout[idx:])
        out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(data, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
