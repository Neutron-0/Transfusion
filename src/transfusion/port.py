"""Deterministic Rust-to-Blood single-function port with Rust oracle and --network=none sandbox."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .core import Problem, atomic, mkdir, require, wire
from .translate import translate
from .translate_cases import cases as generate_cases

DEFAULT_SANDBOX_IMAGE = "r2b-e2e:latest"


@dataclass
class PortCase:
    args: list[Any]
    expected: Any


def _blood_literal(value: Any, kind: str) -> str:
    if kind == "bool":
        return "true" if value else "false"
    if kind in ("i32", "u32", "i64", "u64"):
        return f"{int(value)}{kind}"
    if kind == "f64":
        return f"{float(value)}f64"
    raise Problem(f"unsupported Blood literal type: {kind}")


def _rust_literal(value: Any, kind: str) -> str:
    if kind == "bool":
        return "true" if value else "false"
    if kind in ("i32", "u32", "i64", "u64"):
        return f"{int(value)}_{kind}"
    if kind == "f64":
        return f"{float(value)}_f64"
    raise Problem(f"unsupported Rust literal type: {kind}")


def _check_docker(image: str) -> None:
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem(f"Docker sandbox unavailable: {exc}") from exc
    require(proc.returncode == 0,
            f"Docker sandbox image {image!r} unavailable or daemon stopped: {proc.stderr.strip()}")


def _run_in_sandbox(sandbox_dir: Path, cmd: str, *, image: str = DEFAULT_SANDBOX_IMAGE,
                    timeout: int = 60) -> subprocess.CompletedProcess[str]:
    _check_docker(image)
    mount = f"{sandbox_dir.resolve()}:/work"
    try:
        return subprocess.run(
            ["docker", "--rm", "run"] if False else
            ["docker", "run", "--rm", "--network=none", "-v", mount, "-w", "/work", image,
             "sh", "-c", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise Problem(f"sandbox timed out after {timeout}s") from exc


def record_rust_cases(
    source_path: Path,
    function_name: str,
    param_types: list[str],
    result_type: str,
    inputs: list[list[Any]],
) -> list[PortCase]:
    """Compile and run the original Rust function to record expected outputs."""
    require(shutil.which("rustc") is not None, "rustc is required to record original Rust outputs")
    require(inputs, "at least one input row is required")
    rust_src = source_path.read_text(encoding="utf-8")
    # Strip `pub` is fine; compile as a standalone binary with a main() driver.
    lines = [
        "#![allow(dead_code)]",
        rust_src,
        "fn main() {",
    ]
    fmt = "{:?}" if result_type == "bool" else "{}"
    for row in inputs:
        require(len(row) == len(param_types),
                f"expected {len(param_types)} arguments, got {len(row)}")
        args = ", ".join(_rust_literal(v, t) for v, t in zip(row, param_types))
        lines.append(f'    println!("{fmt}", {function_name}({args}));')
    lines.append("}")

    with TemporaryDirectory(prefix="tf-rust-oracle-") as tmp:
        root = Path(tmp)
        driver = root / "oracle.rs"
        exe = root / "oracle.exe"
        driver.write_text("\n".join(lines) + "\n", encoding="utf-8")
        comp = subprocess.run(
            ["rustc", "-C", "overflow-checks=yes", str(driver), "-o", str(exe)],
            capture_output=True, text=True, timeout=60,
        )
        require(comp.returncode == 0, f"failed to compile original Rust: {comp.stderr.strip()}")
        run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        require(run.returncode == 0, f"original Rust trapped/failed: {run.stderr.strip()}")

    raw_lines = [ln.strip() for ln in run.stdout.splitlines() if ln.strip() != ""]
    require(len(raw_lines) == len(inputs),
            f"expected {len(inputs)} outputs from Rust oracle, got {len(raw_lines)}")
    recorded: list[PortCase] = []
    for row, out in zip(inputs, raw_lines):
        if result_type == "bool":
            val: Any = out == "true"
        elif result_type == "f64":
            val = float(out)
        else:
            val = int(out)
        recorded.append(PortCase(args=list(row), expected=val))
    return recorded


def _verify_blood_package(
    pkg_dir: Path,
    symbol: str,
    param_types: list[str],
    result_type: str,
    cases: list[PortCase],
    *,
    image: str = DEFAULT_SANDBOX_IMAGE,
) -> tuple[bool, str]:
    """Run blood check + blood test inside --network=none container."""
    require(cases, "at least one test case is required")
    with TemporaryDirectory(prefix="tf-port-sandbox-") as tmp:
        work = Path(tmp) / "pkg"
        shutil.copytree(pkg_dir, work)
        blood_files = sorted(
            p for p in ((work / "src").glob("*.blood") if (work / "src").is_dir() else work.glob("*.blood"))
            if p.name != "package.blood"
        )
        require(blood_files, f"no .blood source found in {pkg_dir}")
        target_file = blood_files[0]
        base_code = target_file.read_text(encoding="utf-8")

        assertions = []
        for case in cases:
            call_args = ", ".join(_blood_literal(v, t) for v, t in zip(case.args, param_types))
            exp = _blood_literal(case.expected, result_type)
            assertions.append(f"    assert {symbol}({call_args}) == {exp}")

        test_code = base_code + '\n\ntest "rust_oracle_cases" {\n' + "\n".join(assertions) + "\n}\n"
        target_file.write_text(test_code, encoding="utf-8")
        proc = _run_in_sandbox(work, "blood check && blood test", image=image)
        if proc.returncode != 0:
            diag = (proc.stdout + "\n" + proc.stderr).strip()[-1500:]
            return False, diag
    return True, ""


def port_single_function(
    source_path: Path,
    out_dir: Path,
    function_name: str,
    *,
    inputs: list[list[Any]] | None = None,
    count: int = 64,
    seed: int = 42,
    low: int = -1000,
    high: int = 1000,
    image: str = DEFAULT_SANDBOX_IMAGE,
    candidate_override: str | None = None,
) -> dict[str, Any]:
    """Port one pure Rust function deterministically, record original Rust outputs, and verify in sandbox."""
    source_path = source_path.resolve()
    require(source_path.is_file(), f"source file not found: {source_path}")
    mkdir(out_dir)

    trans_dir = out_dir / "translated"
    report = translate(source_path, trans_dir, functions=[function_name], languages={"rust"})
    fn_info = next(
        (fn for f in report.get("files", []) for fn in f.get("functions", []) if fn["name"] == function_name),
        None,
    )
    if fn_info is None:
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": f"function {function_name!r} not found in {source_path.name}",
            "not_covered": ["all inputs (function missing)"],
        }
        atomic(out_dir / "port_report.json", wire(result) + b"\n")
        return result

    if fn_info.get("reason") or not fn_info.get("symbol"):
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": fn_info.get("reason") or "unsupported by deterministic translator",
            "not_covered": ["deterministic translator blocked"],
        }
        atomic(out_dir / "port_report.json", wire(result) + b"\n")
        return result

    pkg_dir = trans_dir / "port"
    spec_path = trans_dir / "caller" / "spec.json"
    spec_fn = {}
    if spec_path.is_file():
        spec_fn = json.loads(spec_path.read_text(encoding="utf-8")).get("functions", {}).get(function_name, {})
    param_types = spec_fn.get("params") or fn_info.get("params") or []
    result_type = spec_fn.get("result") or fn_info.get("result") or ""
    if not param_types or not result_type:
        m = re.search(
            rf"\bfn\s+{re.escape(function_name)}\s*\(([^)]*)\)\s*->\s*(i32|u32|i64|u64|f64|bool)\b",
            source_path.read_text(encoding="utf-8"),
        )
        if m:
            raw_params = [p.strip() for p in m.group(1).split(",") if p.strip()]
            param_types = [p.split(":")[-1].strip() for p in raw_params]
            result_type = m.group(2)

    if inputs is None:
        batch, = generate_cases({function_name: {"params": param_types}}, count, seed, low, high)
        inputs = batch["inputs"]

    recorded = record_rust_cases(source_path, function_name, param_types, result_type, inputs)

    blood_files = sorted(p for p in pkg_dir.glob("*.blood") if p.name != "package.blood")
    if candidate_override is not None and blood_files:
        blood_files[0].write_text(candidate_override, encoding="utf-8")

    ok, diag = _verify_blood_package(
        pkg_dir, fn_info["symbol"], param_types, result_type, recorded, image=image,
    )
    if ok:
        result = {
            "function": function_name,
            "status": "verified",
            "method": "translator",
            "symbol": fn_info["symbol"],
            "cases_passed": len(recorded),
            "oracle": "rustc",
            "package": str(pkg_dir),
            "not_covered": [
                f"inputs outside {len(recorded)} sampled edge and generated cases",
                "side effects, concurrency, or callers outside this single-function slice",
            ],
        }
    else:
        result = {
            "function": function_name,
            "status": "blocked",
            "method": "translator",
            "reason": f"failed sandbox verification against Rust oracle: {diag}",
            "not_covered": ["failed sandbox verification"],
        }
    atomic(out_dir / "port_report.json", wire(result) + b"\n")
    return result
