#!/usr/bin/env python3
"""Differential whole-program fuzzer: compare converted all-Blood CLIs vs rustc on stdout, stderr, exit codes, and files."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import verify_cli_suite as v


def _rand_word(rng: random.Random, max_len: int = 8) -> str:
    alpha = "abcXYZ0123_-"
    return "".join(rng.choice(alpha) for _ in range(rng.randint(1, max_len)))


def _rand_text(rng: random.Random) -> bytes:
    lines = []
    for _ in range(rng.randint(0, 8)):
        words = [_rand_word(rng, 6) for _ in range(rng.randint(0, 5))]
        sep = rng.choice([" ", "  ", "\t"])
        lines.append(sep.join(words))
    end = rng.choice(["", "\n", "\r\n"])
    return ("\n".join(lines) + end).encode("utf-8")


def _rand_expr(rng: random.Random, depth: int = 0) -> str:
    if depth >= 2 or rng.random() < 0.4:
        return str(rng.choice([0, 1, 2, 3, 7, 15, 42, -5, 999999]))
    op = rng.choice(["+", "-", "*", "/", "%"])
    left = _rand_expr(rng, depth + 1)
    right = _rand_expr(rng, depth + 1)
    if rng.random() < 0.5:
        return f"({left}) {op} ({right})"
    return f"{left} {op} {right}"


def _gen_cases(app_name: str, rng: random.Random, n: int) -> list[dict]:
    cases: list[dict] = []
    for i in range(n):
        if app_name == "text_grep":
            flags = [f for f in ("-i", "-c", "-n", "-v") if rng.random() < 0.35]
            if rng.random() < 0.15:
                cases.append({"name": f"fuzz_{i}", "args": ["--bad"] + flags, "stdin": b""})
                continue
            pat = rng.choice([_rand_word(rng, 4), "a", "Z", "missing_pat"])
            data = _rand_text(rng)
            if rng.random() < 0.5:
                cases.append({"name": f"fuzz_{i}", "args": flags + [pat, "-"], "stdin": data})
            else:
                cases.append({"name": f"fuzz_{i}", "args": flags + [pat, "in.txt"], "files": {"in.txt": data}})
        elif app_name == "expr_calc":
            if rng.random() < 0.2:
                batch = "\n".join(_rand_expr(rng) for _ in range(rng.randint(0, 4))) + "\n"
                cases.append({"name": f"fuzz_{i}", "args": ["--stdin"], "stdin": batch.encode("utf-8")})
            elif rng.random() < 0.15:
                cases.append({"name": f"fuzz_{i}", "args": [rng.choice(["", "1 / 0", "(1 + 2", "1 + x", "9223372036854775807 + 1"])]})
            else:
                cases.append({"name": f"fuzz_{i}", "args": [_rand_expr(rng)]})
        elif app_name == "rec_store":
            rows = [f"{k}\t{_rand_word(rng, 5)}\t{rng.randint(0, 100)}" for k in range(1, rng.randint(1, 5))]
            db = ("\n".join(rows) + "\n").encode("utf-8")
            cmd = rng.choice(["list", "stats", "get", "add", "remove", "bogus"])
            if cmd in ("list", "stats"):
                cases.append({"name": f"fuzz_{i}", "args": [cmd, "db.tsv"], "files": {"db.tsv": db}})
            elif cmd == "get":
                cases.append({"name": f"fuzz_{i}", "args": ["get", "db.tsv", str(rng.randint(1, 6))], "files": {"db.tsv": db}})
            elif cmd == "add":
                score = str(rng.randint(0, 100)) if rng.random() < 0.85 else "abc"
                cases.append({"name": f"fuzz_{i}", "args": ["add", "db.tsv", str(rng.randint(1, 6)), _rand_word(rng, 5), score], "files": {"db.tsv": db}, "check_file": "db.tsv"})
            elif cmd == "remove":
                cases.append({"name": f"fuzz_{i}", "args": ["remove", "db.tsv", str(rng.randint(1, 6))], "files": {"db.tsv": db}, "check_file": "db.tsv"})
            else:
                cases.append({"name": f"fuzz_{i}", "args": ["bogus", "db.tsv"], "files": {"db.tsv": db}})
        elif app_name == "csv_summary":
            hdr = "a,b,c"
            rows = [f"{rng.randint(-10, 50)},{rng.randint(0, 100)},{rng.randint(1, 20)}" for _ in range(rng.randint(0, 6))]
            if rng.random() < 0.15:
                rows.append("bad,row")
            data = ("\n".join([hdr] + rows) + "\n").encode("utf-8")
            col = str(rng.randint(0, 3))
            if rng.random() < 0.5:
                cases.append({"name": f"fuzz_{i}", "args": [col, "-"], "stdin": data})
            else:
                cases.append({"name": f"fuzz_{i}", "args": [col, "d.csv"], "files": {"d.csv": data}})
        elif app_name == "text_wc":
            flag = rng.choice(["", "-l", "-w", "-c", "-x"])
            data = _rand_text(rng)
            prefix = [flag] if flag else []
            if rng.random() < 0.5:
                cases.append({"name": f"fuzz_{i}", "args": prefix + ["-"], "stdin": data})
            else:
                cases.append({"name": f"fuzz_{i}", "args": prefix + ["f.txt"], "files": {"f.txt": data}})
    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=2027)
    parser.add_argument("--cases", type=int, default=20)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "reports" / "cli_fuzz_report.json")
    args = parser.parse_args(argv)

    rng = random.Random(args.seed)
    apps = [
        ("text_grep", ROOT / "examples" / "cli_suite" / "text_grep"),
        ("expr_calc", ROOT / "examples" / "cli_suite" / "expr_calc"),
        ("rec_store", ROOT / "examples" / "cli_suite" / "rec_store"),
        ("csv_summary", ROOT / "examples" / "cli_held_out" / "csv_summary"),
        ("text_wc", ROOT / "examples" / "cli_held_out" / "text_wc"),
    ]
    results = []
    total_matched = 0
    total_cases = 0
    for app_name, app_dir in apps:
        cases = _gen_cases(app_name, rng, args.cases)
        matched = 0
        mismatches = []
        with TemporaryDirectory(prefix=f"tf-fuzz-{app_name}-") as tmp:
            work = Path(tmp)
            v._build_both(app_dir, work / "blood_out", work)
            for c in cases:
                r = v._run_case(work, "rust", c["args"], c.get("stdin", b""), c.get("files"), c.get("check_file"))
                b = v._run_case(work, "blood", c["args"], c.get("stdin", b""), c.get("files"), c.get("check_file"))
                if r == b:
                    matched += 1
                else:
                    mismatches.append({
                        "case": c["name"],
                        "args": c["args"],
                        "rust": {"rc": r[0], "out": r[1].decode("utf-8", "replace"), "err": r[2].decode("utf-8", "replace")},
                        "blood": {"rc": b[0], "out": b[1].decode("utf-8", "replace"), "err": b[2].decode("utf-8", "replace")},
                    })
        total_matched += matched
        total_cases += len(cases)
        results.append({"app": app_name, "matched": matched, "total": len(cases), "mismatches": mismatches})
        print(f"[FUZZ] {app_name}: {matched}/{len(cases)} matched", flush=True)
        for mm in mismatches[:3]:
            print(f"  DIFF {mm['case']} args={mm['args']}: rust={mm['rust']} vs blood={mm['blood']}", flush=True)

    report = {"seed": args.seed, "matched": total_matched, "total": total_cases, "apps": results}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nFUZZ TOTAL: {total_matched}/{total_cases} matched -> {args.out}")
    return 0 if total_matched == total_cases else 1


if __name__ == "__main__":
    raise SystemExit(main())
