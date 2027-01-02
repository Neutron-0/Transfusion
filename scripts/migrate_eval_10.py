#!/usr/bin/env python3
"""Evaluate `transfusion migrate` on 10 real local/outside Rust projects (deterministic, no AI).

All untrusted code compiles and runs exclusively inside Docker `--network=none`.
Never counts bridged code as converted.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.migrate import migrate_crate
from transfusion.port import DEFAULT_SANDBOX_IMAGE


@dataclass(frozen=True)
class ProjectSpec:
    name: str
    origin: str  # written_by_us | outside
    category: str  # written_by_us_example_suite | written_by_us_held_out | outside_previously_tried | outside_held_out
    path: Path
    license: str
    repo: str = ""
    fallback_sha: str = ""


def _default_cache_root() -> Path:
    """Locate the existing local outside-crate cache without downloading anything."""
    candidates = [
        ROOT / ".cache",
        ROOT.parent / "base" / ".cache",
    ]
    for c in candidates:
        if (c / "outside_dev").is_dir():
            return c
    return ROOT / ".cache"


def _default_projects() -> list[ProjectSpec]:
    cache = _default_cache_root()
    return [
        # 5 example suites written by us (tracked in this repository)
        ProjectSpec("expr_calc", "written_by_us", "written_by_us_example_suite", ROOT / "examples" / "cli_suite" / "expr_calc", "MIT"),
        ProjectSpec("rec_store", "written_by_us", "written_by_us_example_suite", ROOT / "examples" / "cli_suite" / "rec_store", "MIT"),
        ProjectSpec("text_grep", "written_by_us", "written_by_us_example_suite", ROOT / "examples" / "cli_suite" / "text_grep", "MIT"),
        ProjectSpec("csv_summary", "written_by_us", "written_by_us_held_out", ROOT / "examples" / "cli_held_out" / "csv_summary", "MIT"),
        ProjectSpec("text_wc", "written_by_us", "written_by_us_held_out", ROOT / "examples" / "cli_held_out" / "text_wc", "MIT"),
        # 5 outside third-party MIT crates previously tried in this repo (never labeled "new")
        ProjectSpec(
            "eip55-checksum",
            "outside",
            "outside_previously_tried",
            cache / "outside_dev" / "adimsaenko__eip55-checksum",
            "MIT",
            repo="adimsaenko/eip55-checksum",
        ),
        ProjectSpec(
            "semcmp",
            "outside",
            "outside_previously_tried",
            cache / "outside_dev" / "06-85__semcmp",
            "MIT",
            repo="06-85/semcmp",
        ),
        ProjectSpec(
            "crc-tool",
            "outside",
            "outside_previously_tried",
            cache / "outside_dev" / "sarev-p__crc-tool",
            "MIT",
            repo="sarev-p/crc-tool",
        ),
        ProjectSpec(
            "eip55-sum",
            "outside",
            "outside_previously_tried",
            cache / "outside_dev" / "italiy1912__eip55-sum",
            "MIT",
            repo="italiy1912/eip55-sum",
        ),
        ProjectSpec(
            "hexdump-viewer",
            "outside",
            "outside_previously_tried",
            cache / "outside_held_out" / "clajax__hexdump-viewer",
            "MIT",
            repo="clajax/hexdump-viewer",
        ),
    ]


def _git_sha(path: Path) -> str:
    if not (path / ".git").exists():
        return ""
    try:
        r = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _repo_commit_for(spec: ProjectSpec) -> str:
    sha = _git_sha(spec.path)
    if sha:
        return sha
    if spec.origin == "written_by_us":
        repo_sha = _git_sha(ROOT)
        return f"repo@{repo_sha}" if repo_sha else "local"
    # Fallback: check existing repo reports if cached copy lacks .git metadata
    for rep_name in ("outside_dev_after.json", "outside_held_out.json", "outside_dev_baseline.json"):
        rep_file = ROOT / "docs" / "reports" / rep_name
        if not rep_file.is_file():
            continue
        try:
            data = json.loads(rep_file.read_text(encoding="utf-8"))
            for app in data.get("apps", []):
                if app.get("repo") == spec.repo and app.get("sha"):
                    return str(app["sha"])
        except Exception:
            continue
    return spec.fallback_sha or "unknown"


def _top_blocker(rep: dict[str, Any]) -> str:
    if rep.get("pure_blood"):
        return "none (pure Blood)"
    whole = rep.get("whole_program_blockers") or []
    if whole and isinstance(whole, list) and isinstance(whole[0], dict):
        w = whole[0]
        w_reason = str(w.get("reason") or "").strip().splitlines()[0][:120]
        if w_reason and w_reason != "None":
            return f"{w.get('file', '?')}:{w.get('line', 0)}: {w_reason}"
    grouped = rep.get("grouped_errors") or {}
    if isinstance(grouped, dict) and grouped:
        best: tuple[int, str] | None = None
        for cat, entries in grouped.items():
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        err = str(entry.get("error") or entry.get("reason") or "").strip()
                        cnt = int(entry.get("count") or 1)
                        if err and err != "None":
                            cand = (cnt, f"{cat}: {err[:120]} (x{cnt})")
                            if best is None or cand[0] > best[0]:
                                best = cand
            elif isinstance(entries, int) and entries > 0:
                cand = (entries, f"{cat} (x{entries})")
                if best is None or cand[0] > best[0]:
                    best = cand
        if best is not None:
            return best[1]
    if isinstance(grouped, list) and grouped:
        first = grouped[0]
        if isinstance(first, dict):
            reason = str(first.get("error") or first.get("reason") or first.get("pattern") or first)
            count = first.get("count")
            return f"{reason[:140]} (x{count})" if count else reason[:140]
        return str(first)[:140]
    diag = rep.get("diagnostics") or {}
    for key in ("whole_program", "gate2", "native", "blood", "rust"):
        val = str(diag.get(key) or "").strip()
        if val and val != "None":
            return f"{key}: {val[:140]}"
    if rep.get("bridged_functions", 0) > 0:
        return "verified fns bridged (C ABI boundary)"
    return "missing blocker reason"


def evaluate_project(spec: ProjectSpec, *, image: str, use_cache: bool) -> dict[str, Any]:
    commit = _repo_commit_for(spec)
    if not spec.path.is_dir() or not (spec.path / "Cargo.toml").is_file():
        return {
            "name": spec.name,
            "repo": spec.repo or spec.name,
            "category": spec.category,
            "source_path": str(spec.path),
            "commit": commit,
            "license": spec.license,
            "status": "missing",
            "mode": "none",
            "pure_blood": False,
            "gate1_ok": False,
            "gate2_ok": False,
            "source_unchanged": True,
            "native_functions": 0,
            "bridged_functions": 0,
            "blocked_functions": 0,
            "total_functions": 0,
            "native_fn_pct": 0.0,
            "bridged_fn_pct": 0.0,
            "blocked_fn_pct": 0.0,
            "native_lines": 0,
            "bridged_lines": 0,
            "blocked_lines": 0,
            "total_lines": 0,
            "native_line_pct": 0.0,
            "top_blocker": f"missing Cargo.toml at {spec.path}",
            "elapsed_sec": 0.0,
        }

    t0 = time.monotonic()
    try:
        with TemporaryDirectory(prefix=f"tf-eval10-{spec.name}-") as tmp:
            rep = migrate_crate(
                spec.path,
                Path(tmp) / "migrated",
                image=image,
                use_cache=use_cache,
                progress=False,
            )
    except Exception as exc:
        elapsed = round(time.monotonic() - t0, 2)
        return {
            "name": spec.name,
            "repo": spec.repo or spec.name,
            "category": spec.category,
            "source_path": str(spec.path),
            "commit": commit,
            "license": spec.license,
            "status": "error",
            "mode": "none",
            "pure_blood": False,
            "gate1_ok": False,
            "gate2_ok": False,
            "source_unchanged": True,
            "native_functions": 0,
            "bridged_functions": 0,
            "blocked_functions": 0,
            "total_functions": 0,
            "native_fn_pct": 0.0,
            "bridged_fn_pct": 0.0,
            "blocked_fn_pct": 0.0,
            "native_lines": 0,
            "bridged_lines": 0,
            "blocked_lines": 0,
            "total_lines": 0,
            "native_line_pct": 0.0,
            "top_blocker": f"exception: {type(exc).__name__}: {str(exc)[:140]}",
            "elapsed_sec": elapsed,
        }

    elapsed = round(time.monotonic() - t0, 2)
    total_fns = int(rep.get("total_functions") or 0)
    native_fns = int(rep.get("native_functions") or 0)
    bridged_fns = int(rep.get("bridged_functions") or 0)
    blocked_fns = int(rep.get("blocked_functions") or 0)
    total_lines = int(rep.get("total_lines") or 0)
    native_lines = int(rep.get("native_lines") or 0)
    bridged_lines = int(rep.get("bridged_lines") or 0)
    blocked_lines = int(rep.get("blocked_lines") or 0)

    return {
        "name": spec.name,
        "repo": spec.repo or spec.name,
        "origin": spec.origin,
        "category": spec.category,
        "source_path": str(spec.path),
        "commit": commit,
        "license": spec.license,
        "status": "ok" if rep.get("gate1_ok") else "failed",
        "kind": rep.get("kind", "unknown"),
        "mode": rep.get("mode", "pure_blood" if rep.get("pure_blood") else "hybrid"),
        "pure_blood": bool(rep.get("pure_blood", False)),
        "gate1_ok": bool(rep.get("gate1_ok", False)),
        "gate2_ok": bool(rep.get("gate2_ok", False)),
        "source_unchanged": bool(rep.get("source_unchanged", False)),
        "native_functions": native_fns,
        "bridged_functions": bridged_fns,
        "blocked_functions": blocked_fns,
        "total_functions": total_fns,
        "native_fn_pct": round(100.0 * native_fns / total_fns, 2) if total_fns else 0.0,
        "bridged_fn_pct": round(100.0 * bridged_fns / total_fns, 2) if total_fns else 0.0,
        "blocked_fn_pct": round(100.0 * blocked_fns / total_fns, 2) if total_fns else 0.0,
        "native_lines": native_lines,
        "bridged_lines": bridged_lines,
        "blocked_lines": blocked_lines,
        "total_lines": total_lines,
        "native_line_pct": round(100.0 * native_lines / total_lines, 2) if total_lines else 0.0,
        "top_blocker": _top_blocker(rep),
        "diagnostics": rep.get("diagnostics", {}),
        "elapsed_sec": elapsed,
    }


def _render_markdown(payload: dict[str, Any]) -> str:
    s = payload["summary"]
    lines = [
        "# `transfusion migrate` — 10-Project Evaluation Report",
        "",
        f"- **Date / Sandbox image**: `{payload['image']}` (`--network=none`, deterministic, no AI)",
        f"- **Total projects**: {s['total_projects']} (local example/held-out suites + real outside third-party MIT crates cached locally)",
        f"- **Gate 1 passed**: {s['gate1_passed']}/{s['total_projects']}",
        f"- **Gate 2 passed**: {s['gate2_passed']}/{s['total_projects']}",
        f"- **Pure Blood**: {s['pure_blood_count']}/{s['total_projects']} · **Hybrid**: {s['hybrid_count']}/{s['total_projects']}",
        f"- **Source unchanged**: {s['source_unchanged_count']}/{s['total_projects']}",
        f"- **Aggregate Native Functions**: {s['native_functions']}/{s['total_functions']} ({s['native_fn_pct']}%)",
        f"- **Aggregate Native Lines**: {s['native_lines']}/{s['total_lines']} ({s['native_line_pct']}%)",
        "",
        "> **Accounting rule**: Bridged functions/lines are **never** counted as converted or native.",
        "",
        "## Summary Table",
        "",
        "| # | Project | Origin | Category | Commit | Mode | Gate 1 | Gate 2 | Native fn% | Native line% | Bridged fn% | Blocked fn% | Unchanged | Top Blocker |",
        "|---|---------|--------|----------|--------|------|--------|--------|-----------:|-------------:|------------:|------------:|-----------|-------------|",
    ]
    for i, r in enumerate(payload["projects"], 1):
        g1 = "PASS" if r["gate1_ok"] else "FAIL"
        g2 = "PASS" if r["gate2_ok"] else "FAIL"
        unch = "yes" if r["source_unchanged"] else "NO"
        blocker = str(r["top_blocker"]).replace("|", "\\|").replace("\n", " ")
        origin = r.get("origin", "written_by_us" if "written_by_us" in str(r.get("category", "")) else "outside")
        lines.append(
            f"| {i} | `{r['repo']}` | `{origin}` | `{r['category']}` | `{r['commit']}` | `{r['mode']}` | "
            f"{g1} | {g2} | {r['native_fn_pct']:.1f}% ({r['native_functions']}/{r['total_functions']}) | "
            f"{r['native_line_pct']:.1f}% ({r['native_lines']}/{r['total_lines']}) | "
            f"{r['bridged_fn_pct']:.1f}% | {r['blocked_fn_pct']:.1f}% | {unch} | {blocker} |"
        )
    lines.extend([
        "",
        "## Reproducing",
        "",
        "```powershell",
        "$env:PYTHONPATH = 'src'",
        "python scripts/migrate_eval_10.py",
        "```",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate transfusion migrate on 10 local/outside Rust projects.")
    parser.add_argument("--image", default=DEFAULT_SANDBOX_IMAGE)
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--out-json", type=Path, default=ROOT / "docs" / "reports" / "migrate_10_projects.json")
    parser.add_argument("--out-md", type=Path, default=ROOT / "docs" / "reports" / "migrate_10_projects.md")
    args = parser.parse_args(argv)

    projects = _default_projects()
    results: list[dict[str, Any]] = []
    for i, spec in enumerate(projects, 1):
        print(f"[{i}/{len(projects)}] Evaluating {spec.name} ({spec.category})...", flush=True)
        rec = evaluate_project(spec, image=args.image, use_cache=not args.no_cache)
        results.append(rec)
        print(
            f"    -> mode={rec['mode']} g1={rec['gate1_ok']} g2={rec['gate2_ok']} "
            f"native_fn={rec['native_fn_pct']}% native_line={rec['native_line_pct']}% "
            f"unchanged={rec['source_unchanged']} ({rec['elapsed_sec']}s) blocker={rec['top_blocker'][:80]}",
            flush=True,
        )

    total_fns = sum(r["total_functions"] for r in results)
    native_fns = sum(r["native_functions"] for r in results)
    bridged_fns = sum(r["bridged_functions"] for r in results)
    blocked_fns = sum(r["blocked_functions"] for r in results)
    total_lines = sum(r["total_lines"] for r in results)
    native_lines = sum(r["native_lines"] for r in results)

    payload = {
        "image": args.image,
        "deterministic": True,
        "ai_used": False,
        "summary": {
            "total_projects": len(results),
            "gate1_passed": sum(1 for r in results if r["gate1_ok"]),
            "gate2_passed": sum(1 for r in results if r["gate2_ok"]),
            "pure_blood_count": sum(1 for r in results if r["mode"] == "pure_blood"),
            "hybrid_count": sum(1 for r in results if r["mode"] == "hybrid"),
            "source_unchanged_count": sum(1 for r in results if r["source_unchanged"]),
            "native_functions": native_fns,
            "bridged_functions": bridged_fns,
            "blocked_functions": blocked_fns,
            "total_functions": total_fns,
            "native_fn_pct": round(100.0 * native_fns / total_fns, 2) if total_fns else 0.0,
            "native_lines": native_lines,
            "total_lines": total_lines,
            "native_line_pct": round(100.0 * native_lines / total_lines, 2) if total_lines else 0.0,
        },
        "projects": results,
    }

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text(_render_markdown(payload), encoding="utf-8")
    print(f"\nWrote {args.out_json} and {args.out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
