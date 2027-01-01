"""Differential verification of converted all-Blood CLI apps vs original rustc binaries."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.rust_cli_convert import convert_cli_crate

IMAGE = os.environ.get("TRANSFUSION_SANDBOX_IMAGE") or "tf-sandbox-clean:latest"


def _build_both(app_dir: Path, blood_out: Path, work: Path) -> None:
    """Build original Rust binary and converted Blood binary inside --network=none Docker."""
    res = convert_cli_crate(app_dir, blood_out, image=IMAGE)
    if res["status"] != "ok":
        raise RuntimeError(f"convert failed for {app_dir.name}: {res}")
    cmd = (
        "rustc --edition 2021 /rust_src/src/main.rs -o /work/rust_bin && "
        "cd /blood_pkg && blood build main -o /work/blood_bin >/dev/null 2>&1"
    )
    proc = subprocess.run(
        [
            "docker", "run", "--rm", "--network=none",
            "-v", f"{app_dir.resolve()}:/rust_src:ro",
            "-v", f"{blood_out.resolve()}:/blood_pkg",
            "-v", f"{work.resolve()}:/work",
            IMAGE, "sh", "-c", cmd,
        ],
        capture_output=True, text=True, timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"build_both failed: {proc.stdout}\n{proc.stderr}")


def _run_case(work: Path, which: str, args: list[str], stdin_data: bytes = b"", files: dict[str, bytes] | None = None, check_file: str | None = None) -> tuple[int, bytes, bytes, bytes | None]:
    run_dir = work / f"run_{which}"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir()
    for rel, data in (files or {}).items():
        p = run_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    bin_path = f"/work/{which}_bin"
    arg_str = " ".join(shlex.quote(a) for a in args)
    proc = subprocess.run(
        [
            "docker", "run", "--rm", "-i", "--network=none",
            "-v", f"{work.resolve()}:/work",
            "-w", f"/work/run_{which}",
            IMAGE, "sh", "-c", f"{bin_path} {arg_str}",
        ],
        input=stdin_data, capture_output=True, timeout=30,
    )
    fbytes = None
    if check_file:
        cf = run_dir / check_file
        fbytes = cf.read_bytes() if cf.is_file() else None
    return proc.returncode, proc.stdout, proc.stderr, fbytes


def _verify_app(app_name: str, cases: list[dict]) -> dict:
    app_dir = ROOT / "examples" / "cli_suite" / app_name
    matched = 0
    mismatches = []
    with TemporaryDirectory(prefix=f"tf-diff-{app_name}-") as tmp:
        work = Path(tmp)
        blood_out = work / "blood_out"
        _build_both(app_dir, blood_out, work)
        for i, c in enumerate(cases):
            r = _run_case(work, "rust", c["args"], c.get("stdin", b""), c.get("files"), c.get("check_file"))
            b = _run_case(work, "blood", c["args"], c.get("stdin", b""), c.get("files"), c.get("check_file"))
            if r == b:
                matched += 1
            else:
                mismatches.append({
                    "case": c.get("name", f"case_{i}"),
                    "args": c["args"],
                    "rust": {"rc": r[0], "out": r[1].decode("utf-8", "replace"), "err": r[2].decode("utf-8", "replace"), "file": r[3].decode("utf-8", "replace") if r[3] is not None else None},
                    "blood": {"rc": b[0], "out": b[1].decode("utf-8", "replace"), "err": b[2].decode("utf-8", "replace"), "file": b[3].decode("utf-8", "replace") if b[3] is not None else None},
                })
    return {"app": app_name, "matched": matched, "total": len(cases), "mismatches": mismatches}


def main() -> int:
    sample_txt = b"Alpha\nbeta\nALPHA line\ngamma\nalpha beta\n"
    rec_txt = b"1\tAlice\t90\n2\tBob\t75\n3\tCarol\t100\n"
    suite = {
        "text_grep": [
            {"name": "basic_match", "args": ["alpha", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "ignore_case", "args": ["-i", "alpha", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "count_only", "args": ["-c", "-i", "alpha", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "line_numbers", "args": ["-n", "ALPHA", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "invert", "args": ["-v", "-i", "alpha", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "invert_count", "args": ["-v", "-c", "beta", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "no_match_exit1", "args": ["zzzz", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "stdin_match", "args": ["-n", "hi", "-"], "stdin": b"hello\nhi there\nbye\nhi\n"},
            {"name": "stdin_empty", "args": ["x", "-"], "stdin": b""},
            {"name": "missing_file_exit2", "args": ["x", "nope.txt"]},
            {"name": "bad_flag_exit2", "args": ["--bogus", "x", "f.txt"], "files": {"f.txt": sample_txt}},
            {"name": "help_exit2", "args": ["--help"]},
            {"name": "too_few_args", "args": ["only_one"]},
        ],
        "expr_calc": [
            {"name": "add", "args": ["1 + 2"]},
            {"name": "precedence", "args": ["2 + 3 * 4"]},
            {"name": "parens", "args": ["(2 + 3) * 4"]},
            {"name": "unary_neg", "args": ["-5 + 12"]},
            {"name": "unary_plus", "args": ["+7 * 3"]},
            {"name": "div_rem", "args": ["17 / 5 + 17 % 5"]},
            {"name": "nested", "args": ["((10 - 3) * (4 + 2)) / 3"]},
            {"name": "div_zero", "args": ["10 / 0"]},
            {"name": "rem_zero", "args": ["10 % 0"]},
            {"name": "syntax_err", "args": ["(1 + 2"]},
            {"name": "trailing_tok", "args": ["1 2"]},
            {"name": "overflow_mul", "args": ["9223372036854775807 * 2"]},
            {"name": "overflow_add", "args": ["9223372036854775807 + 1"]},
            {"name": "bad_char", "args": ["1 + a"]},
            {"name": "no_args", "args": []},
            {"name": "stdin_batch", "args": ["--stdin"], "stdin": b"1+2\n\n3*4\n10-7\n"},
            {"name": "stdin_with_err", "args": ["--stdin"], "stdin": b"2+2\n1/0\n5*5\n"},
        ],
        "rec_store": [
            {"name": "list", "args": ["list", "db.tsv"], "files": {"db.tsv": rec_txt}},
            {"name": "get_ok", "args": ["get", "db.tsv", "2"], "files": {"db.tsv": rec_txt}},
            {"name": "get_missing", "args": ["get", "db.tsv", "99"], "files": {"db.tsv": rec_txt}},
            {"name": "stats", "args": ["stats", "db.tsv"], "files": {"db.tsv": rec_txt}},
            {"name": "stats_empty", "args": ["stats", "db.tsv"], "files": {"db.tsv": b""}},
            {"name": "add_new", "args": ["add", "db.tsv", "4", "Dan", "88"], "files": {"db.tsv": rec_txt}, "check_file": "db.tsv"},
            {"name": "add_update", "args": ["add", "db.tsv", "2", "Bobby", "95"], "files": {"db.tsv": rec_txt}, "check_file": "db.tsv"},
            {"name": "remove_ok", "args": ["remove", "db.tsv", "2"], "files": {"db.tsv": rec_txt}, "check_file": "db.tsv"},
            {"name": "remove_missing", "args": ["remove", "db.tsv", "99"], "files": {"db.tsv": rec_txt}},
            {"name": "bad_score", "args": ["add", "db.tsv", "5", "Eve", "abc"], "files": {"db.tsv": rec_txt}},
            {"name": "unknown_cmd", "args": ["bogus", "db.tsv"]},
            {"name": "missing_file_list", "args": ["list", "missing.tsv"]},
            {"name": "no_args", "args": []},
        ],
    }

    results = []
    for app_name, cases in suite.items():
        r = _verify_app(app_name, cases)
        results.append(r)
        print(f"=== {app_name}: {r['matched']}/{r['total']} matched ===")
        for mm in r["mismatches"]:
            print(f"  DIFF {mm['case']}:")
            print(f"    rust : rc={mm['rust']['rc']} out={mm['rust']['out']!r} err={mm['rust']['err']!r} file={mm['rust']['file']!r}")
            print(f"    blood: rc={mm['blood']['rc']} out={mm['blood']['out']!r} err={mm['blood']['err']!r} file={mm['blood']['file']!r}")

    out_path = ROOT / "docs" / "reports" / "cli_suite_parity.json"
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0 if all(r["matched"] == r["total"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
