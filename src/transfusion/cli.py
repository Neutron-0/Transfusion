"""Human and machine interfaces to the same experiment."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

from . import __version__
from .build import build, compiler_info
from .command import compare, go, install_skill, recommendations, run
from .core import (LIMIT, STATE, Problem, b64, load, open_seal, require, state, un64, wire)
from .profile import profile
from .session import Failure, Session


def compiler_path(value):
    return str(Path(value).absolute()) if ("/" in value or "\\" in value) else value


class _Parser(argparse.ArgumentParser):
    """Use structured diagnostics even when argument parsing cannot finish."""

    def error(self, message):
        if getattr(self, "machine", None):
            command = self.prog.split()[1:]
            response = dict(status="blocked", reason=message, usage=self.format_usage().strip())
            if self.machine == "--agent":
                response.update(version=1, command=command[-1] if command else None, exit=2)
            print(wire(response).decode())
            raise SystemExit(2)
        super().error(message)


def parser(machine=None):
    p = _Parser(prog="transfusion", allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Translate code to Blood. Check it against the original. Measure the result.",
        epilog="Start with source    transfusion translate src draft --agent\n"
               "Start with a run     transfusion go -- python3 workload.py\n"
               "Resume safely        transfusion status --agent\n"
               "Set up agents        transfusion skill all\n"
               "Inspect --help on a command for its inputs and outputs.")
    p.machine = machine
    p.add_argument("-V", "--version", action="version", version=f"transfusion {__version__}")
    sub = p.add_subparsers(dest="action", required=True, metavar="COMMAND")

    def command(name, help):
        cmd = sub.add_parser(name, description=help, help=help, allow_abbrev=False)
        cmd.machine = machine
        output = cmd.add_mutually_exclusive_group()
        output.add_argument("--json", action="store_true", help="return full JSON evidence")
        if name != "run":
            output.add_argument("--agent", action="store_true", help="return a compact result and next action as JSON")
        return cmd

    a = command("status", "inspect a project or translation without executing it")
    a.add_argument("path", nargs="?", type=Path, help="existing translation directory")
    a.add_argument("--plan", type=Path, help="inspect this plan instead of auto-discovery")
    for name, desc in [("go","profile a workload and draft Blood. Re-run to test a configured port"),
                       ("profile","measure a workload without creating a migration"),
                       ("compare","compare two commands separated by ::: without a compiler")]:
        a = command(name, desc)
        a.add_argument("--timeout", type=float, help="seconds per invocation")
        group = a.add_mutually_exclusive_group()
        group.add_argument("--cases", help="JSONL, one JSON input per process")
        group.add_argument("--stdin", help="file containing exact input bytes")
        if name != "compare":
            a.add_argument("--kernel", default=4.0, type=float, help="modeled kernel speedup (4)")
            a.add_argument("--boundary-us", default=1.0, type=float, help="modeled time per crossing (1 µs)")
            a.add_argument("--plain", action="store_true", help="disable runtime profiler")
        if name == "go":
            a.add_argument("--profile-only", action="store_true", help="skip source translation and configured ports")
        if name == "compare":
            a.add_argument("--allow", action="append", type=int, help="allowed application exit, repeatable")
            a.add_argument("--budget", type=int, default=40, help="maximum shrink probes")
        if name != "profile":
            a.add_argument("--pairs", default=0, type=int, help="also benchmark N pairs once the port passes")
        a.add_argument("workload", nargs=argparse.REMAINDER, metavar="-- WORKLOAD")

    for name, desc in [("record","freeze stable original observations"),
                       ("verify","build and test recordings, regressions and fresh inputs"),
                       ("bench","verify, then time whole processes in alternating order"),
                       ("audit","check the last local evidence against sources and artifacts"),
                       ("run","run one stdin request through original, shadow or port")]:
        a = command(name, desc)
        a.add_argument("--plan", type=Path, help="use this exact manifest (required when both default plans exist)")
        if name == "record":
            a.add_argument("--refresh", action="store_true", help="archive and replace the previous baseline")
        if name in ("verify", "bench"):
            a.add_argument("--seed", type=int)
            a.add_argument("--fresh", type=int, help="distinct generated cases, using the plan domain")
            a.add_argument("--budget", type=int, default=40, help="maximum shrink probes")
            a.add_argument("--compiler", type=compiler_path, default="blood", help="explicit compiler executable")
        if name == "verify":
            a.add_argument("draft", nargs="?", type=Path, help="check a trusted translation directory, keeping your edits")
            a.add_argument("--target", choices=["native", "wasm", "both"], help="targets for a new draft")
            a.add_argument("--count", type=int, help="samples per export in a new draft")
            a.add_argument("--min", type=int, help="lower sampling bound for a new draft")
            a.add_argument("--max", type=int, help="upper sampling bound for a new draft")
            a.add_argument("--cases", type=Path, help="JSONL batches or application inputs for a new draft")
            a.add_argument("--against", type=compiler_path, help="compare with another Blood executable using fresh stores")
        if name == "bench":
            a.add_argument("--pairs", type=int, default=11, help="pairs per size (11)")
        if name == "run":
            a.add_argument("--mode", choices=["original", "shadow", "blood"], default="original")
            a.add_argument("--target", help="verified target, defaults to native when available")
    a = command("translate", "translate a file, directory or Cargo workspace into editable Blood")
    a.add_argument("source", type=Path, help="file, folder, Cargo.toml, or - with --language to read stdin")
    a.add_argument("destination", type=Path, nargs="?", help="fresh output directory (default blood-port)")
    a.add_argument("--out", type=Path, help="output directory instead of a positional destination")
    a.add_argument("--function", "-f", action="append", default=[], help="select a function with its helpers, repeatable")
    a.add_argument("--language", action="append", choices=["python","javascript","typescript","go","rust","c","cpp"])
    a.add_argument("--check", action="store_true", help="typecheck generated Blood")
    a.add_argument("--verify", action="store_true", help="compile and run trusted originals and their Blood ports")
    a.add_argument("--strict", action="store_true", help="fail if any selected body is missing")
    a.add_argument("--app", action="store_true", help="translate a Python command that reads integer lines and prints an integer")
    a.add_argument("--target", choices=["native","wasm","both"], default="native")
    a.add_argument("--cases", type=Path, help="supply JSONL batches for named exports, or stdin strings for --app")
    a.add_argument("--count", type=int, default=32, help="up to this many inputs per function")
    a.add_argument("--seed", type=int, default=42)
    a.add_argument("--min", type=int, default=-16, help="inclusive sampling bound")
    a.add_argument("--max", type=int, default=16, help="inclusive sampling bound")
    a.add_argument("--compiler", type=compiler_path, default="blood")
    a = command("lift", "port one bounded integer expression and verify it with the real compiler")
    a.add_argument("source", help="Python or a single-function JS, TS, C, C++, Go or Rust source")
    a.add_argument("function", help="function name")
    a.add_argument("--target", choices=["native", "wasm", "both"],
                   help="default wasm for JS/TS and native for other sources")
    a.add_argument("--min", type=int, default=-16, help="inclusive lower input bound")
    a.add_argument("--max", type=int, default=16, help="inclusive upper input bound")
    a.add_argument("--out", default="lifted", help="new directory name and manifest stem")
    a = command("build", "build a standalone program or reusable bindings into a new directory")
    a.add_argument("directory")
    a.add_argument("--entry", required=True, help="package for a library, main for an unnamespaced app")
    a.add_argument("--out", required=True, type=Path)
    a.add_argument("--target", choices=["app", "app-both", "native", "both"], default="native")
    a.add_argument("--node", action="store_true", help="also compile a native Node-API binding")
    a.add_argument("--compiler", type=compiler_path, default="blood")
    a = command("skill", "install a project-local coding agent skill without editing agent configuration")
    a.add_argument("client", choices=["all", "codex", "claude", "opencode"])
    a.add_argument("--check", action="store_true", help="inspect project skills without installing or updating them")
    sub.add_parser("mcp", help="serve static source translation over MCP stdio", allow_abbrev=False,
                   description="Serve translate_source over stdio. No source execution, network or project edits.")
    a = command("demo", "save the self-contained Pixelmatch replay for a browser")
    a.add_argument("--out", type=Path, default=Path("transfusion-demo.html"))
    a = command("http-compare", "compare GET/HEAD responses between two loopback HTTP ports")
    a.add_argument("--original", required=True, type=int, help="loopback port of the original server")
    a.add_argument("--candidate", required=True, type=int, help="loopback port of the candidate server")
    a.add_argument("--path", action="append", required=True, dest="paths", help="plain route path, repeatable")
    a.add_argument("--method", choices=["GET", "HEAD"], default="GET")
    a.add_argument("--timeout", type=float, default=3.0)
    a = command("migrate", "migrate a Rust crate to a hybrid Blood+Rust project (or legacy .mnemo state)")
    a.add_argument("path", nargs="?", type=Path, default=Path("."))
    a.add_argument("--out", type=Path, default=None, help="output directory for hybrid Blood+Rust crate migration")
    a.add_argument("--offline-vendor", type=Path, default=None, help="pre-vendored Cargo dependency directory for offline builds")
    a.add_argument("--no-cache", action="store_true", help="bypass build/eval cache")
    a.add_argument("--check", action="store_true", help="report legacy artifacts without copying")
    a = command("analyze", "analyze a Rust Cargo crate: what converts, what is blocked, and why")
    a.add_argument("crate", type=Path, help="Cargo crate directory or Cargo.toml")
    a.add_argument("--no-cache", action="store_true", help="bypass build/eval cache")
    a.add_argument("--partial-dir", type=Path, default=None, help="directory for partial per-crate results")
    a.add_argument("--resume", action="store_true", help="reuse valid partial results from --partial-dir")
    a = command("port", "port a Rust crate (or single function with -f) into a verified Blood package")
    a.add_argument("source", type=Path, help="Cargo crate directory, Cargo.toml, or Rust source file")
    a.add_argument("--function", "-f", default=None, help="function name to port (required for single .rs file)")
    a.add_argument("--out", type=Path, default=Path("blood-port"), help="output directory")
    a.add_argument("--no-cache", action="store_true", help="bypass build/eval cache")
    a.add_argument("--partial-dir", type=Path, default=None, help="directory for partial per-crate results")
    a.add_argument("--resume", action="store_true", help="reuse valid partial results from --partial-dir")
    a.add_argument("--count", type=int, default=64, help="number of generated/edge cases (single-file mode)")
    a.add_argument("--seed", type=int, default=42, help="PRNG seed for generated inputs (single-file mode)")
    a.add_argument("--min", type=int, default=-1000, help="inclusive lower bound (single-file mode)")
    a.add_argument("--max", type=int, default=1000, help="inclusive upper bound (single-file mode)")
    a = command("convert", "convert a std-only Rust CLI crate into a runnable all-Blood project")
    a.add_argument("crate", type=Path, help="Cargo crate directory or Cargo.toml")
    a.add_argument("--out", type=Path, required=True, help="output directory for the all-Blood project")
    command("doctor", "check runtime and compiler availability")
    return p


def _profile_text(report):
    assumptions = report["assumptions"]
    intro = f"{report['method']} · {report['profile_ms']:.1f} ms · {len(report['inventory']['files'])} source files"
    lines = [intro, f"Assuming {assumptions['kernel_speedup']:g}× kernel and {assumptions['boundary_us']:g} µs per crossing",
             "", recommendations(report), "", *report["notes"]]
    if report.get("plan") and not report.get("evidence"):
        lines.append(f"\nPlan  {report['plan']}   ·   Agent task  {STATE}/TASK.md")
        if report.get("draft", {}).get("emitted"):
            if report["draft"]["kind"] == "app":
                lines.append(f"Verify the command  transfusion verify {STATE}/draft")
            elif report["draft"]["exports"]:
                lines.append(f"Check trusted code  transfusion verify {STATE}/draft")
            else:
                lines.append("No exported function. Select a callable entry with translate --function NAME.")
        else:
            lines.append("Review the plan. Add a Blood port, then rerun this command or use transfusion verify.")
    if report.get("evidence"):
        lines.append(_verdict(report["evidence"]))
    return "\n".join(lines)


def _verdict(data):
    rows = data["observations"]
    n, fresh = len(rows), data["fresh"]
    if data.get("batch_key") == "inputs":
        n = sum(len(r["input"]["inputs"]) for r in rows)
        fresh = sum(len(r["input"]["inputs"]) for r in rows if r["source"] == "generated")
    lines = [f"Matched {n} inputs ({fresh} generated) · {', '.join(data['targets'])}",
             "Sampled agreement only. No claim for untested inputs or unobserved effects."]
    if abi := data.get("build"):
        lines += [f"{abi['compiler']['version']}   {data['directory']}"]
    if bench := data.get("benchmark"):
        if data.get("logical_cpus") and data.get("load_average", [0])[0] > data["logical_cpus"]:
            lines.append("High host load at start. Repeat on a quiet host before switching.")
        lines += ["", "Target    Input               Original      Port    Speedup   Median interval     Decision"]
        for target, result in bench["results"].items():
            for row in result["buckets"]:
                bounds = row["interval"]
                ci = f"[{bounds[0]:.2f}, {bounds[1]:.2f}]" if bounds else "too few pairs"
                lines.append(f"{target:<9} {row['label'][:17]:<17} {row['original']['wall_ns']/1e6:8.2f} ms "
                             f"{row['candidate']['wall_ns']/1e6:7.2f} ms {row['speedup']:6.2f}×   {ci:<18} {row['decision']}")
            for low, high in result["first_winning_intervals"]:
                lines.append(f"  {target} · first qualifying bucket after {low} was {high}")
        lines.append(f"Fresh processes · lower bound must exceed {bench['min_speedup']:g}×. See --json for raw pairs and RSS.")
    return "\n".join(lines)


def dispatch(a):
    root = Path.cwd()
    if a.action == "status":
        from .status import inspect_status
        data = inspect_status(root, a.path, plan=a.plan)
        lines = [f"{data['scope'].capitalize()} · {data['status']}"]
        for key in ("reason", "translation", "draft", "plan", "port", "regression", "evidence"):
            if key in data:
                lines.append(f"{key.capitalize():12} {data[key]}")
        if "verified_samples" in data:
            lines.append(f"Matched {data['verified_samples']} inputs · {', '.join(data.get('targets', []))}")
        if data.get("partial"):
            lines.append("Partial translation. Review skipped functions in translation.json.")
        if data["status"] == "empty":
            lines.append("Translate a file with transfusion translate PATH or profile a workload with go.")
        if data.get("translation") and data["status"] in ("emitted", "checked", "edited"):
            from shlex import quote
            from .core import path_argument
            lines.append("Verify trusted code   transfusion verify " + quote(path_argument(data["translation"])))
        return data, "\n".join(lines)
    if a.action in ("go", "profile", "compare"):
        cmd = a.workload[1:] if a.workload[:1] == ["--"] else a.workload
        require(cmd, f"usage: transfusion {a.action} -- <workload>")
        if a.action == "go":
            report = go(a, cmd)
            return report, _profile_text(report)
        if a.action == "compare":
            report = compare(a, cmd)
            return report, _verdict(report)
        session = Session(root, dict(version=1, original=cmd, protocol="json" if a.cases else "stdio",
                                    cases=a.cases or [""]))
        first = {"base64": b64(Path(a.stdin).read_bytes())} if a.stdin else session.cases[0]
        report, _ = profile(cmd, root, first, session.protocol, plain=a.plain,
                            timeout=a.timeout or 60, kernel=a.kernel, boundary_us=a.boundary_us)
        return report, _profile_text(report)
    if a.action == "translate":
        from .translate import translate, describe
        if a.source == Path("-"):
            from .snippet import MAX_SOURCE_BYTES, snippet
            require(a.language and len(a.language) == 1, "use exactly one --language with stdin")
            require(not (a.out or a.destination or a.cases or a.check or a.verify),
                    "stdin is a static preview. To verify trusted code, translate a file or directory.")
            source = sys.stdin.buffer.read(MAX_SOURCE_BYTES + 1)
            require(len(source) <= MAX_SOURCE_BYTES, "source exceeds 64 KiB, translate a file")
            data = snippet(source.decode("utf-8-sig"), a.language[0], functions=a.function, app=a.app)
            message = data["code"].get("port.blood", "").rstrip()
            if not data["emitted"]:
                issues = [f.get("reason") for r in data["files"] for f in r["functions"] if f.get("reason")]
                message = "Blocked · " + (issues or [data["files"][0].get("error", "no matching function")])[0]
            elif data.get("partial") and not (a.agent or a.json):
                print("Partial translation. Use --agent to inspect skipped bodies.", file=sys.stderr)
            return data, message
        require(not (a.out and a.destination), "provide only one destination")
        out = a.out or a.destination or Path("blood-port")
        data = translate(a.source, out, functions=a.function, languages=set(a.language or []) or None,
                         check=a.check, verify=a.verify, app=a.app, target=a.target, inputs=a.cases, count=a.count,
                         seed=a.seed, low=a.min, high=a.max, compiler=a.compiler)
        return data, describe(data, out)
    if a.action == "lift":
        from .lift import lift
        manifest = lift(root, a.source, a.function, a.out, a.min, a.max, a.target)
        data = Session.from_path(manifest).verify()
        return data, (f"Port  {a.out}/port/port.blood · Plan  {manifest.name}\n" + _verdict(data) +
                      f"\nNext  transfusion audit --plan {manifest.name}")
    if a.action == "skill":
        data = install_skill(a.client, root, check=a.check)
        if "file" in data:
            return data, "Verified " + data["file"]
        return data, "\n".join(f"{s['agent']:<10} {s['state']:<10} {s['file']}" for s in data["skills"])
    if a.action == "demo":
        from .core import ROOT, atomic
        payload = (ROOT / "demo.html").read_bytes()
        if not a.out.exists():
            atomic(a.out, payload, new=True)
        require(not a.out.is_symlink() and a.out.read_bytes() == payload,
                "destination differs, choose a new --out")
        return {"file": str(a.out.resolve())}, f"Open {a.out.resolve()} in a browser. Everything runs offline."
    if a.action == "http-compare":
        from .http_compare import compare_once
        rows = [compare_once(a.original, a.candidate, a.method, p, a.timeout) for p in a.paths]
        matched = all(r["matched"] for r in rows)
        data = {"status": "matched" if matched else "mismatch", "results": rows}
        lines = [f"{r['method']} {r['path']} · {'match' if r['matched'] else 'diff: ' + ','.join(r['differences'])}"
                 for r in rows]
        return data, "\n".join(lines)
    if a.action == "migrate":
        if a.out is not None:
            from .migrate import migrate_crate
            data = migrate_crate(
                a.path,
                a.out,
                offline_vendor=a.offline_vendor,
                use_cache=not a.no_cache,
                progress=not a.json and not getattr(a, "agent", False),
            )
            lines = [
                f"Crate    {data['crate']} ({data['kind']}, {data.get('mode', 'hybrid')})",
                f"Gate 1   {'PASS' if data['gate1_ok'] else 'FAIL'}"
                + (f" ({data['binary']})" if data['binary'] else f" ({data['diagnostics'].get('rust') or data['diagnostics'].get('blood')})"),
                f"Gate 2   {'PASS' if data['gate2_ok'] else 'SKIP/FAIL'}"
                + (f" (pure Blood, {data['parity_matched']}/{data['parity_total']} parity)" if data.get("pure_blood") else (f" ({len(data['native_symbols'])} native exports)" if data['native_symbols'] else "")),
                f"Native   {data['native_functions']}/{data['total_functions']} fns ({data['native_fn_pct']}%) · "
                f"{data['native_lines']}/{data['total_lines']} lines ({data['native_line_pct']}%)",
                f"Bridged  {data['bridged_functions']} fns ({data['bridged_lines']} lines) · "
                f"Blocked {data['blocked_functions']} fns ({data['blocked_lines']} lines)",
                f"Source   {'unchanged' if data['source_unchanged'] else 'MODIFIED!'}",
                f"Report   {data['report_path']}",
            ]
            return data, "\n".join(lines)
        from .command import migrate_project
        data = migrate_project(a.path, check=a.check)
        if not data["actions"]:
            return data, "No legacy Mnemo state or plan found."
        lines = [f"{item['source']} -> {item['target']} ({item['status']})" for item in data["actions"]]
        return data, "\n".join(lines)
    if a.action == "analyze":
        from .crate_port import analyze_crate
        data = analyze_crate(
            a.crate,
            use_cache=not a.no_cache,
            partial_dir=a.partial_dir,
            resume=a.resume,
            progress=not a.json and not getattr(a, "agent", False),
        )
        lines = [
            f"Crate    {data['crate']} ({data['source']})",
            f"Summary  {data['verified']}/{data['total']} verified ({data['exhaustive']} exhaustive), "
            f"{data['limited']} limited, {data['blocked']} blocked",
        ]
        verified_items = [it for it in data["items"] if it["status"] == "verified"]
        if verified_items:
            lines.append("")
            lines.append("Convertible & verified:")
            for it in verified_items:
                lines.append(f"  + {it['file']}::{it['name']} ({it.get('cases_passed', 0)} cases, {it.get('coverage_kind', 'sampled')})")
        for cat in ("project_loading", "harness_blocker", "unsupported_feature"):
            groups = data["grouped_errors"].get(cat) or []
            if groups:
                lines.append("")
                lines.append(f"Blocked ({cat}):")
                for g in groups[:15]:
                    ex = ""
                    if g.get("examples"):
                        fn_ex = g["examples"][0].split("::")[-1]
                        ex = f" (e.g. {fn_ex})"
                    lines.append(f"  {g['count']:4d}  {g['error']}{ex}")
                if len(groups) > 15:
                    lines.append(f"   ...  and {len(groups) - 15} more reason(s) (pass --json for full list)")
        if data["verified"] > 0:
            lines.append("")
            lines.append(f"Next     transfusion port {a.crate} --out ./ported-blood")
        elif data["blocked"] > 0:
            lines.append("")
            lines.append("Note     0 functions verified; pass --json for all blocked items and examples.")
        return data, "\n".join(lines)
    if a.action == "port":
        if a.function is None and (a.source.is_dir() or a.source.name == "Cargo.toml"):
            from .crate_port import port_crate
            data = port_crate(
                a.source, a.out,
                use_cache=not a.no_cache,
                partial_dir=a.partial_dir,
                resume=a.resume,
                progress=not a.json and not getattr(a, "agent", False),
            )
            lines = [
                f"Ported   {data['crate']} -> {data['out_dir']}",
                f"Package  {data['package_blood']} · {data['blood_file']} (blood check: {'ok' if data['blood_check_ok'] else 'failed'})",
                f"Verified {data['verified']}/{data['total']} ({data['exhaustive']} exhaustive), {data['blocked']} blocked",
                f"Report   {data['report_path']}",
            ]
            if data["verified"] == 0 and data["blocked"] > 0:
                lines.append(f"Note     0 functions verified; package has no ported functions. Run 'transfusion analyze {a.source}' for reasons.")
            if not data["blood_check_ok"] and data.get("blood_check_diag"):
                lines.append(f"Check    {data['blood_check_diag']}")
            return data, "\n".join(lines)
        if a.source.is_file() and a.source.name != "Cargo.toml":
            require(a.function is not None, "single-file port requires --function NAME (or pass a Cargo crate directory)")
            from .port import port_single_function
            data = port_single_function(
                a.source, a.out, a.function,
                count=a.count, seed=a.seed, low=a.min, high=a.max,
            )
            msg = f"{data['function']} · {data['status']}"
            if data.get("reason"):
                msg += f" · {data['reason']}"
            return data, msg
        if not a.source.exists():
            raise Problem(f"source path not found: {a.source}")
        raise Problem(f"porting a crate directory does not take --function; omit -f to port {a.source}")
    if a.action == "convert":
        from .rust_cli_convert import convert_cli_crate
        data = convert_cli_crate(a.crate, a.out)
        if data["status"] == "ok":
            msg = (
                f"Converted {data['package']} ({data['functions_total']} functions) -> {data['out_dir']}\n"
                f"Build     ok (all-Blood, no Rust/bridge)"
            )
            return data, msg
        lines = [f"Blocked · {a.crate}"]
        for b in data.get("blockers") or []:
            loc = f"{b.get('file', b.get('name', '?'))}"
            if b.get("line"):
                loc += f":{b['line']}"
            lines.append(f"  - [{b.get('kind', 'blocker')}] {loc}: {b.get('reason', '')}")
            if b.get("rewrite"):
                lines.append(f"    rewrite: {b['rewrite']}")
        return data, "\n".join(lines)
    if a.action == "doctor":
        data = {exe: shutil.which(exe) for exe in ["blood", "clang", "wasm-ld", "node", "go", "rustc"]}
        import os
        data.update(python=sys.version.split()[0], wasm_linker=os.getenv("BLOOD_WASM_LD") or data["wasm-ld"])
        data["wasm_cc"] = (os.getenv("TRANSFUSION_WASM_CC") or os.getenv("MN_WASM_CC")
                           or os.getenv("BLOOD_CC") or data["clang"])
        if data["blood"]:
            data["compiler"] = compiler_info()[1]["version"]
        return data, "\n".join(f"{item:12} {path or 'not found'}" for item, path in data.items())
    if a.action == "build":
        options = dict(kind="app" if a.target.startswith("app") else "library", dir=a.directory, entry=a.entry,
                       targets=["native", "wasm"] if a.target == "app-both" else ["native"],
                       node=a.node, adapters={"native": [], "wasm": []} if a.target == "both" else {"native": []})
        require(not a.node or options["kind"] == "library", "--node is for libraries")
        out, abi = build(root, options, destination=a.out, compiler=a.compiler)
        return abi, f"Built {a.target} · {out}\n" + "  ".join(abi["artifacts"])
    if a.action == "verify":
        if a.draft:
            from .translate import describe, verify_draft
            require(a.plan is None and a.against is None,
                    "select a translation directory or use --plan with --against")
            report = verify_draft(a.draft, target=a.target, inputs=a.cases, count=a.count,
                                  seed=a.seed, low=a.min, high=a.max, compiler=a.compiler, budget=a.budget,
                                  fresh=a.fresh)
            return report, describe(report, a.draft)
        require(all(v is None for v in (a.target, a.cases, a.count, a.min, a.max)),
                "sampling and target options need a translation directory")
    session = Session.from_path(a.plan) if a.plan else Session(root)
    if a.action == "run":
        data = sys.stdin.buffer.read(LIMIT + 1)
        result, incident = run(session, a.mode, a.target, data)
        if incident:
            from .core import save
            save(session.work / "shadow.json", incident)
            print("shadow differed, port disabled until verification. See " + str(session.work / "shadow.json"),
                  file=sys.stderr)
        sys.stdout.buffer.write(wire(result["stdout"]) + b"\n" if session.protocol == "json" else un64(result["stdout"]))
        sys.stderr.buffer.write(un64(result["stderr"]))
        raise SystemExit(result["exit"])
    if a.action == "record":
        data = session.record(refresh=a.refresh)
        return data, f"Recorded {len(data['cases'])} stable inputs · {session.baseline}"
    if a.action == "verify" and a.against:
        from .matrix import compare_compilers
        data = compare_compilers(session, a.against, a.compiler, seed=a.seed,
                                 fresh=a.fresh, budget=a.budget)
        old, new = data["runs"]
        return data, (f"Matched {old['cases']} inputs on {', '.join(old['targets'])} with both compilers.\n"
                      f"{old['compiler']['version']} → {new['compiler']['version']}\n"
                      f"Sampled agreement only · {session.work / 'compilers.json'}")
    if a.action == "audit":
        data = session.audit()
    else:
        if a.action == "bench":
            require(1 <= a.pairs <= 200, "choose 1..200 pairs")
        data = session.verify(fresh=a.fresh, seed=a.seed, budget=a.budget,
                              compiler=a.compiler, pairs=getattr(a, "pairs", 0))
    return data, _verdict(data) + f"\nEvidence  {session.latest}"


def _emit(a, result, message, code=0):
    if getattr(a, "agent", False):
        from .agent import response
        print(wire(response(a, result, code)).decode())
    elif a.json:
        print(wire(result).decode())
    else:
        print(message, file=sys.stderr if code else sys.stdout)
    return code


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Never treat arguments after -- as flags for this process.
    options = argv[:argv.index("--")] if "--" in argv else argv
    machine = next((flag for flag in ("--agent", "--json") if flag in options), None)
    if machine and argv[0] == machine and len(argv) > 1 and not argv[1].startswith("-"):
        argv[0], argv[1] = argv[1], argv[0]
    args = parser(machine).parse_args(argv)
    try:
        if args.action == "mcp":
            from .mcp import serve
            return serve()
        result, message = dispatch(args)
        code = 0
        if args.action == "translate" and (not result["emitted"] or result["missing"]
                or (args.strict and result["partial"])):
            code = 2
        if args.action == "skill" and args.check and not result["current"]:
            code = 2
        return _emit(args, result, message, code)
    except Failure as exc:
        data = exc.report
        reduced = data["reduced"]
        diff = reduced["difference"]
        message = (f"Mismatch · {data['target']} · {diff['path']}\n"
                   f"Expected {str(diff['expected'])[:100]}, got {str(diff['actual'])[:100]}\n"
                   f"Reduced {reduced['before_bytes']} → {reduced['after_bytes']} bytes · {data['regression']}")
        return _emit(args, data, message, 1)
    except (Problem, OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        return _emit(args, {"status": "blocked", "reason": str(exc)}, f"Blocked · {exc}", 2)
    except KeyboardInterrupt:
        msg = "Interrupted. No new passing verdict."
        return _emit(args, {"status": "incomplete", "reason": msg}, msg, 130)


def main_legacy(argv=None):
    """Compatibility entrypoint for legacy `mnemo` invocations."""
    return main(argv)
