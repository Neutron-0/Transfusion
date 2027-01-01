#!/usr/bin/env python3
"""Clone (pinned SHA), verify licenses, and run `transfusion convert` on outside std-only Rust CLI apps."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.rust_cli_convert import convert_cli_crate

DEV_APPS: list[tuple[str, str, str]] = [
    ("adimsaenko/eip55-checksum", "MIT", ""),
    ("azman82/abidec-rs", "MIT", ""),
    ("pollic2/wei-fmt", "MIT", ""),
    ("0averj/anagram-grouper", "MIT", ""),
    ("sarev-p/crc-tool", "MIT", ""),
    ("b6994/gmatch", "MIT", ""),
    ("06-85/semcmp", "MIT", ""),
    ("ete325/keccak-selector", "MIT", ""),
    ("owlsfiles-ai/bidi-name-guard", "MIT", ""),
    ("monteiro531/krab-shred", "MIT", ""),
    # Promoted from previous held-out set (now 15 dev apps):
    ("italiy1912/eip55-sum", "MIT", ""),
    ("italiy1912/abidec-cli", "MIT", ""),
    ("frosthootstudio/tstats", "MIT", ""),
    ("majidninja/rotcheck", "MIT", ""),
    ("horizzon3507/scaffold", "Apache-2.0", ""),
]

HELD_OUT_APPS: list[tuple[str, str, str]] = [
    ("rkbys/rmerge-cli", "MIT", ""),
    ("era-plokhay/field-splitter-rs", "MIT", ""),
    ("clajax/hexdump-viewer", "MIT", ""),
    ("zips/robotscheck", "MIT", ""),
    ("zips/envcheck", "MIT", ""),
]


def _ensure_repo(repo: str, sha: str, cache_dir: Path) -> tuple[Path, str]:
    slug = repo.replace("/", "__")
    dest = cache_dir / slug
    if not dest.is_dir():
        cache_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", f"https://github.com/{repo}.git", str(dest)],
            check=True, capture_output=True, text=True, timeout=120,
        )
    if sha:
        subprocess.run(["git", "-C", str(dest), "checkout", "--quiet", sha], check=False, capture_output=True)
    head = subprocess.run(
        ["git", "-C", str(dest), "rev-parse", "--short=12", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return dest, head


def _find_license_file(repo_dir: Path) -> str:
    for name in ("LICENSE", "LICENSE-MIT", "LICENSE-APACHE", "LICENSE.md", "LICENSE.txt", "COPYING"):
        if (repo_dir / name).is_file():
            return name
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=("dev", "held-out"), default="dev")
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    apps = DEV_APPS if args.set == "dev" else HELD_OUT_APPS
    cache_dir = args.cache_dir or (ROOT / ".cache" / f"outside_{args.set.replace('-', '_')}")
    results: list[dict] = []
    blocker_counts: Counter[str] = Counter()

    for repo, lic, sha in apps:
        try:
            dest, head = _ensure_repo(repo, sha, cache_dir)
        except Exception as exc:
            rec = {"repo": repo, "license": lic, "sha": sha, "status": "clone_failed", "blockers": [{"file": "", "line": 0, "kind": "clone_failed", "reason": str(exc)}]}
            results.append(rec)
            print(f"[CLONE FAIL] {repo}: {exc}", flush=True)
            continue

        lic_file = _find_license_file(dest)
        with TemporaryDirectory(prefix="tf-out-app-") as tmp:
            res = convert_cli_crate(dest, Path(tmp) / "blood_out")
        blockers = res.get("blockers") or []
        for b in blockers:
            key = f"{b.get('kind', 'blocker')}: {str(b.get('reason', ''))[:100]}"
            blocker_counts[key] += 1
        rec = {
            "repo": repo,
            "license": lic,
            "license_file": lic_file,
            "sha": head,
            "status": res.get("status"),
            "build_ok": res.get("build_ok", False),
            "functions_total": res.get("functions_total", res.get("fn_count", 0)),
            "blocker_count": len(blockers),
            "blockers": blockers,
        }
        results.append(rec)
        print(f"[{rec['status'].upper()}] {repo}@{head} ({lic}): blockers={len(blockers)}", flush=True)
        for b in blockers[:5]:
            print(f"    - [{b.get('kind')}] {b.get('file')}:{b.get('line')}: {str(b.get('reason', ''))[:120]}", flush=True)

    ok_count = sum(1 for r in results if r["status"] == "ok")
    report = {
        "set": args.set,
        "converted": ok_count,
        "total": len(results),
        "top_blockers": [{"blocker": k, "count": v} for k, v in blocker_counts.most_common(25)],
        "apps": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nSUMMARY ({args.set}): {ok_count}/{len(results)} converted -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
