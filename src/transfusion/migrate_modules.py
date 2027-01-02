"""Function/module replacement planning and patching for `transfusion migrate`.

Legacy text-based interface (kept for backward compatibility with `migrate.py`):
- `find_matching_brace(text, open_idx)` -> `int`
- `strip_test_mod_region(text)` -> `list[tuple[int, int]]`
- `split_free_fn_name(fn_name)` -> `(mod_rel | None, short_name) | None`
- `resolve_rs_file(copy_dir, rel_file, fn_name)` -> `Path | None`
- `find_free_fn_span(text, fn_name)` -> `(open_idx, close_idx, params_str, ret_str) | None`
- `apply_replacements_to_copy(copy_dir, candidates, edition)` -> `list[str]` (extern decls applied)

Compiler-backed DefId & byte-span interface:
- `extract_crate_spans(crate_dir, *, image, include_tests, timeout)` -> `list[dict[str, Any]]`
- `find_self_contained_groups(items, verified_def_ids, *, bridged_external_def_ids)` -> `list[list[str]]`
- `plan_module_group_replacements(groups, span_index, *, call_bodies, extern_decls)` -> `list[dict[str, Any]]`
- `apply_span_replacements(copy_dir, replacements, edition)` -> `list[str]`
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from .core import Problem, atomic, require
from .crate_port import PINNED_TOOLCHAIN
from .migrate_common import extern_block_open

RUSTC_SPANS_RS = Path(__file__).resolve().parent / "rustc_spans.rs"
_NON_CALLABLE_KINDS = frozenset({"struct", "enum", "mod"})


def find_matching_brace(text: str, open_idx: int) -> int:
    """Return index of '}' matching '{' at open_idx, skipping strings and comments."""
    n = len(text)
    depth = 0
    i = open_idx
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            i = n if j == -1 else j + 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            cd = 1
            while i < n and cd > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    cd += 1
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    cd -= 1
                    i += 2
                else:
                    i += 1
            continue
        if ch in ("r", "b") and i + 1 < n:
            k = i + 1
            if ch == "b" and k < n and text[k] == "r":
                k += 1
            if ch == "r" or (ch == "b" and k > i + 1):
                hashes = 0
                while k < n and text[k] == "#":
                    hashes += 1
                    k += 1
                if k < n and text[k] == '"':
                    end_pat = '"' + "#" * hashes
                    j = text.find(end_pat, k + 1)
                    i = n if j == -1 else j + len(end_pat)
                    continue
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            if i + 2 < n and text[i + 1] == "\\":
                j = text.find("'", i + 3)
                if j != -1 and j - i <= 12:
                    i = j + 1
                    continue
            elif i + 2 < n and text[i + 2] == "'":
                i += 3
                continue
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def strip_test_mod_region(text: str) -> list[tuple[int, int]]:
    """Return character ranges belonging to `#[cfg(test)] mod ... { ... }` blocks."""
    ranges: list[tuple[int, int]] = []
    for m in re.finditer(r"#\[cfg\(test\)\]\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+\w+\s*\{", text):
        open_idx = m.end() - 1
        close_idx = find_matching_brace(text, open_idx)
        if close_idx != -1:
            ranges.append((m.start(), close_idx + 1))
    return ranges


def find_free_fn_span(text: str, fn_name: str) -> tuple[int, int, str, str] | None:
    """Find a unique non-test `fn <fn_name>(<params>) [-> <ret>] { <body> }` span."""
    test_ranges = strip_test_mod_region(text)
    pat = re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?fn\s+"
        + re.escape(fn_name)
        + r"\s*\((?P<params>[^)]*)\)\s*(?:->\s*(?P<ret>[^{;]+?))?\s*\{"
    )
    matches = []
    for m in pat.finditer(text):
        pos = m.start()
        if any(a <= pos < b for a, b in test_ranges):
            continue
        open_idx = m.end() - 1
        close_idx = find_matching_brace(text, open_idx)
        if close_idx == -1:
            continue
        matches.append((open_idx, close_idx, m.group("params").strip(), (m.group("ret") or "").strip()))
    if len(matches) != 1:
        return None
    return matches[0]


def split_free_fn_name(fn_name: str) -> tuple[str | None, str] | None:
    """Split `mod::sub::foo` into (`mod/sub`, `foo`). Returns None for struct methods (`T.m`)."""
    if "." in fn_name:
        return None
    if "::" in fn_name:
        mod_part, short = fn_name.rsplit("::", 1)
        return mod_part.replace("::", "/"), short
    return None, fn_name


def resolve_rs_file(copy_dir: Path, rel_file: str, fn_name: str) -> Path | None:
    """Resolve `it['file']` and `fn_name` to a concrete `.rs` path inside `copy_dir`."""
    direct = copy_dir / rel_file
    if direct.is_file():
        return direct
    parts = split_free_fn_name(fn_name)
    if parts is None:
        return None
    mod_rel, short_name = parts
    if mod_rel:
        for cand in (copy_dir / "src" / f"{mod_rel}.rs", copy_dir / "src" / mod_rel / "mod.rs"):
            if cand.is_file():
                txt = cand.read_text(encoding="utf-8", errors="replace")
                if find_free_fn_span(txt, short_name) is not None:
                    return cand
    src_dir = copy_dir / "src"
    if not src_dir.is_dir():
        return None
    hits = []
    for p in sorted(src_dir.rglob("*.rs")):
        txt = p.read_text(encoding="utf-8", errors="replace")
        if find_free_fn_span(txt, short_name) is not None:
            hits.append(p)
    return hits[0] if len(hits) == 1 else None


def apply_replacements_to_copy(
    copy_dir: Path,
    candidates: list[dict[str, Any]],
    edition: str,
) -> list[str]:
    """Patch disposable `copy_dir` in place with extern call bodies for `candidates`.

    Returns the list of Rust extern declarations inserted.
    """
    by_file: dict[Path, list[dict[str, Any]]] = {}
    for c in candidates:
        resolved = resolve_rs_file(copy_dir, c["file"], c["name"])
        if resolved is not None:
            by_file.setdefault(resolved, []).append(c)

    extern_decls: list[str] = []
    for fpath, clist in by_file.items():
        txt = fpath.read_text(encoding="utf-8", errors="replace")
        repls: list[tuple[int, int, str]] = []
        for c in clist:
            sp = find_free_fn_span(txt, c.get("short_name", c["name"]))
            if sp is not None:
                repls.append((sp[0], sp[1], c["call_body"]))
                extern_decls.append(c["extern_decl"])
        for oi, ci, body in sorted(repls, key=lambda x: x[0], reverse=True):
            txt = txt[:oi] + body + txt[ci + 1:]
        if repls:
            ext_block = (
                f"\n{extern_block_open(edition)}\n    fn tfb_last_trap_code() -> i32;\n"
                + "\n".join(c["extern_decl"] for c in clist)
                + "\n}\n"
            )
            txt = txt + ext_block
        atomic(fpath, txt.encode("utf-8"))
    return extern_decls


# ---------------------------------------------------------------------------
# Compiler-backed DefId, span, and call-graph extraction (`rustc_spans.rs`)
# ---------------------------------------------------------------------------

def _normalize_span_file(raw_file: str) -> str:
    norm = raw_file.replace("\\", "/")
    if norm.startswith("/crate/"):
        return norm[len("/crate/"):]
    return norm


def extract_crate_spans(
    crate_dir: Path,
    *,
    image: str = "tf-sandbox:latest",
    include_tests: bool = False,
    timeout: int = 180,
) -> list[dict[str, Any]]:
    """Extract DefIds, exact UTF-8 byte spans, and callees via `rustc_spans.rs` in Docker.

    Runs inside a `--network=none` container using `RUSTC_WRAPPER` and the pinned
    toolchain (`nightly-2026-12-20`) on a disposable copy of `crate_dir`.
    """
    crate_dir = crate_dir.resolve()
    require(crate_dir.is_dir(), f"crate dir not found: {crate_dir}")
    with TemporaryDirectory(prefix="tf-rustc-spans-") as tmp:
        work = Path(tmp)
        crate_copy = work / "crate"
        shutil.copytree(
            crate_dir,
            crate_copy,
            ignore=shutil.ignore_patterns("target", ".git", "__pycache__"),
        )
        out_dir = work / "spans_out"
        out_dir.mkdir()
        tools = work / "tools"
        tools.mkdir()
        shutil.copyfile(RUSTC_SPANS_RS, tools / "rustc_spans.rs")
        (tools / "rustc_wrapper.sh").write_text(
            "#!/bin/sh\n"
            'RUSTC_BIN="$1"\n'
            "shift\n"
            'if [ "${CARGO_PRIMARY_PACKAGE:-0}" = "1" ]; then\n'
            '  case " $* " in\n'
            '    *" --crate-type proc-macro "*|*" build_script_build "*|*" --print "*) ;;\n'
            "    *)\n"
            "      SYSROOT=$(rustc --print sysroot)\n"
            '      LD_LIBRARY_PATH="$SYSROOT/lib" TRANSFUSION_SPANS_OUT_DIR=/spans_out '
            '/tmp/rustc_spans "$@" >/dev/null 2>/spans_out/err_$$.log || true\n'
            "      ;;\n"
            "  esac\n"
            "fi\n"
            'exec "$RUSTC_BIN" "$@"\n',
            encoding="utf-8",
            newline="\n",
        )
        if include_tests:
            targets = "--all-targets"
        else:
            has_lib = (crate_dir / "src" / "lib.rs").is_file()
            has_bin = (crate_dir / "src" / "main.rs").is_file() or (crate_dir / "src" / "bin").is_dir()
            if has_lib and has_bin:
                targets = "--lib --bins"
            elif has_lib:
                targets = "--lib"
            elif has_bin:
                targets = "--bins"
            else:
                targets = ""
        cmd = (
            "cp /tools/rustc_wrapper.sh /tmp/rustc_wrapper.sh && "
            "chmod +x /tmp/rustc_wrapper.sh && "
            "rustc /tools/rustc_spans.rs -o /tmp/rustc_spans && "
            "CARGO_TARGET_DIR=/tmp/spans_target RUSTC_WRAPPER=/tmp/rustc_wrapper.sh "
            f"cargo check --offline --workspace {targets}"
        )
        try:
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--network=none",
                    "-e", f"RUSTUP_TOOLCHAIN={PINNED_TOOLCHAIN}",
                    "-v", f"{crate_copy.resolve()}:/crate",
                    "-v", f"{out_dir.resolve()}:/spans_out",
                    "-v", f"{tools.resolve()}:/tools:ro",
                    "-w", "/crate",
                    image, "sh", "-c", cmd,
                ],
                capture_output=True, text=True, timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise Problem(f"Docker sandbox unavailable: {exc}") from exc

        json_files = sorted(out_dir.glob("*.json"))
        if not json_files:
            err_tail = (proc.stdout + proc.stderr).strip()
            raise Problem(f"rustc_spans produced no JSON output: {err_tail}")

        items_by_id: dict[str, dict[str, Any]] = {}
        for jf in json_files:
            payload = json.loads(jf.read_text(encoding="utf-8"))
            for item in payload.get("items", []):
                norm_item = dict(item)
                norm_item["file"] = _normalize_span_file(str(norm_item.get("file", "")))
                did = str(norm_item["def_id"])
                existing = items_by_id.get(did)
                if existing is None or (existing.get("is_test") and not norm_item.get("is_test")):
                    items_by_id[did] = norm_item
        return sorted(items_by_id.values(), key=lambda x: (x["file"], x["byte_start"], x["def_id"]))


# ---------------------------------------------------------------------------
# Self-contained module grouping (Tarjan SCC + closure)
# ---------------------------------------------------------------------------

def _callee_ref(entry: Any) -> tuple[str, bool]:
    if isinstance(entry, dict):
        return str(entry["def_id"]), bool(entry.get("local", True))
    return str(entry), True


def _tarjan_sccs(nodes: list[str], adj: dict[str, list[str]]) -> list[list[str]]:
    """Compute strongly connected components deterministically via iterative Tarjan."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    sccs: list[list[str]] = []

    for root in nodes:
        if root in indices:
            continue
        call_stack: list[tuple[str, int]] = [(root, 0)]
        indices[root] = lowlink[root] = index_counter
        index_counter += 1
        stack.append(root)
        on_stack.add(root)

        while call_stack:
            v, ni = call_stack[-1]
            neighbors = adj.get(v, [])
            if ni < len(neighbors):
                call_stack[-1] = (v, ni + 1)
                w = neighbors[ni]
                if w not in indices:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack:
                    if indices[w] < lowlink[v]:
                        lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
                if lowlink[v] == indices[v]:
                    comp: list[str] = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    comp.sort()
                    sccs.append(comp)
    return sccs


def find_self_contained_groups(
    items: list[dict[str, Any]],
    verified_def_ids: set[str] | frozenset[str],
    *,
    bridged_external_def_ids: set[str] | frozenset[str] = frozenset(),
) -> list[list[str]]:
    """Return maximal self-contained groups of verified DefIds.

    Builds the call/dependency graph between DefIds, computes SCCs (keeping mutually
    recursive items together), rejects any SCC containing or transitively depending on
    an unverified/blocked local DefId or an unbridged external DefId, and merges
    connected accepted SCCs into maximal self-contained groups.
    """
    by_id: dict[str, dict[str, Any]] = {}
    for it in items:
        did = str(it["def_id"])
        by_id[did] = it

    callable_ids = sorted(
        did for did, it in by_id.items()
        if it.get("kind", "fn") not in _NON_CALLABLE_KINDS and not it.get("is_test", False)
    )
    callable_set = set(callable_ids)

    adj: dict[str, list[str]] = {did: [] for did in callable_ids}
    has_bad_dep: dict[str, bool] = {did: False for did in callable_ids}

    for did in callable_ids:
        it = by_id[did]
        deps: set[str] = set()
        for raw_c in it.get("callees", []):
            cid, is_local = _callee_ref(raw_c)
            if cid == did:
                continue
            if not is_local:
                if cid not in bridged_external_def_ids:
                    has_bad_dep[did] = True
                continue
            target = by_id.get(cid)
            if target is not None:
                if target.get("kind", "fn") in _NON_CALLABLE_KINDS:
                    continue
                if target.get("is_test", False):
                    has_bad_dep[did] = True
                    continue
                if cid in callable_set:
                    deps.add(cid)
            else:
                if cid not in verified_def_ids and cid not in bridged_external_def_ids:
                    has_bad_dep[did] = True
        adj[did] = sorted(deps)

    sccs = _tarjan_sccs(callable_ids, adj)
    scc_of: dict[str, int] = {}
    for idx, comp in enumerate(sccs):
        for did in comp:
            scc_of[did] = idx

    # Tarjan emits SCCs in reverse topological order (callees before callers).
    accepted_scc: list[bool] = [False] * len(sccs)
    for idx, comp in enumerate(sccs):
        ok = True
        for did in comp:
            if did not in verified_def_ids or has_bad_dep[did]:
                ok = False
                break
            for dep in adj[did]:
                dep_scc = scc_of[dep]
                if dep_scc != idx and not accepted_scc[dep_scc]:
                    ok = False
                    break
            if not ok:
                break
        accepted_scc[idx] = ok

    accepted_ids = sorted(
        did
        for idx, comp in enumerate(sccs)
        if accepted_scc[idx]
        for did in comp
    )
    if not accepted_ids:
        return []

    # Merge accepted nodes into maximal weakly-connected components.
    accepted_set = set(accepted_ids)
    undirected: dict[str, set[str]] = {did: set() for did in accepted_ids}
    for did in accepted_ids:
        for dep in adj[did]:
            if dep in accepted_set:
                undirected[did].add(dep)
                undirected[dep].add(did)

    visited: set[str] = set()
    groups: list[list[str]] = []
    for start in accepted_ids:
        if start in visited:
            continue
        stack = [start]
        visited.add(start)
        group: list[str] = []
        while stack:
            cur = stack.pop()
            group.append(cur)
            for nb in undirected[cur]:
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
        group.sort()
        groups.append(group)

    groups.sort(key=lambda g: g[0])
    return groups


# ---------------------------------------------------------------------------
# DefId-keyed planning & exact UTF-8 byte-span replacement
# ---------------------------------------------------------------------------

def plan_module_group_replacements(
    groups: list[list[str]],
    span_index: dict[str, dict[str, Any]],
    *,
    call_bodies: dict[str, str] | None = None,
    extern_decls: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic, non-overlapping byte-span replacement plans keyed by DefId.

    Never performs regex or text matching on source files.
    """
    bodies = call_bodies or {}
    decls = extern_decls or {}
    plans: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for g_idx, group in enumerate(groups):
        for did in group:
            if did in seen_ids:
                continue
            seen_ids.add(did)
            item = span_index.get(did)
            if item is None:
                raise KeyError(f"DefId not found in span_index: {did}")
            if item.get("is_test", False):
                raise ValueError(f"Refusing to plan replacement for test item: {did}")
            b_start = item.get("body_byte_start")
            b_end = item.get("body_byte_end")
            if not isinstance(b_start, int) or not isinstance(b_end, int) or b_start < 0 or b_end <= b_start:
                raise ValueError(f"Invalid body byte span for DefId {did}: ({b_start}, {b_end})")
            plans.append({
                "def_id": did,
                "def_path": item.get("def_path", ""),
                "module_path": item.get("module_path", ""),
                "file": item["file"],
                "byte_start": item.get("byte_start", b_start),
                "byte_end": item.get("byte_end", b_end),
                "body_byte_start": b_start,
                "body_byte_end": b_end,
                "is_test": False,
                "call_body": bodies.get(did, ""),
                "extern_decl": decls.get(did, ""),
                "group_index": g_idx,
            })

    plans.sort(key=lambda p: (p["file"], p["body_byte_start"], p["def_id"]))

    # Verify non-overlap per file.
    last_by_file: dict[str, tuple[int, str]] = {}
    for p in plans:
        f = p["file"]
        prev = last_by_file.get(f)
        if prev is not None and p["body_byte_start"] < prev[0]:
            raise ValueError(
                f"Overlapping body byte spans in {f}: {prev[1]} ends at {prev[0]}, "
                f"{p['def_id']} starts at {p['body_byte_start']}"
            )
        last_by_file[f] = (p["body_byte_end"], p["def_id"])

    return plans


def apply_span_replacements(
    copy_dir: Path,
    replacements: list[dict[str, Any]],
    edition: str = "2021",
) -> list[str]:
    """Patch `copy_dir` using exact `[body_byte_start, body_byte_end)` UTF-8 byte slices.

    Applies replacements back-to-front per file after verifying:
    - no item is marked `is_test`
    - offsets are within file bounds
    - spans do not overlap
    - both start and end fall on valid UTF-8 character boundaries
    """
    copy_dir = copy_dir.resolve()
    by_file: dict[Path, list[dict[str, Any]]] = {}
    for r in replacements:
        if r.get("is_test", False):
            raise ValueError(f"Refusing to replace test item: {r.get('def_id')}")
        rel = _normalize_span_file(str(r["file"]))
        fpath = copy_dir / rel
        if not fpath.is_file():
            raise FileNotFoundError(f"Replacement target file not found: {fpath}")
        by_file.setdefault(fpath, []).append(r)

    applied_externs: list[str] = []
    for fpath in sorted(by_file.keys()):
        rlist = by_file[fpath]
        raw = fpath.read_bytes()
        n = len(raw)

        # Sort back-to-front so earlier byte offsets remain exact.
        ordered = sorted(rlist, key=lambda x: (int(x["body_byte_start"]), int(x["body_byte_end"])), reverse=True)
        prev_start = n + 1
        file_externs: list[str] = []

        for r in ordered:
            b_start = int(r["body_byte_start"])
            b_end = int(r["body_byte_end"])
            did = r.get("def_id", "<unknown>")
            if b_start < 0 or b_end <= b_start or b_end > n:
                raise ValueError(f"Byte span out of bounds for {did} in {fpath}: ({b_start}, {b_end}) len={n}")
            if b_end > prev_start:
                raise ValueError(f"Overlapping byte spans for {did} in {fpath}: end={b_end} > prev_start={prev_start}")
            # Verify valid UTF-8 character boundaries.
            try:
                raw[:b_start].decode("utf-8")
                raw[b_start:b_end].decode("utf-8")
                raw[b_end:].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"Byte span for {did} in {fpath} splits UTF-8 character: {exc}") from exc

            body_bytes = str(r["call_body"]).encode("utf-8")
            raw = raw[:b_start] + body_bytes + raw[b_end:]
            prev_start = b_start

            ext = str(r.get("extern_decl") or "").strip()
            if ext:
                file_externs.append(ext)

        if file_externs:
            # Preserve deterministic forward order for emitted extern decls.
            file_externs_fwd = [
                str(r["extern_decl"]).strip()
                for r in sorted(rlist, key=lambda x: (int(x["body_byte_start"]), str(x.get("def_id", ""))))
                if str(r.get("extern_decl") or "").strip()
            ]
            ext_block = (
                f"\n{extern_block_open(edition)}\n    fn tfb_last_trap_code() -> i32;\n"
                + "\n".join(f"    {d}" for d in file_externs_fwd)
                + "\n}\n"
            )
            raw = raw + ext_block.encode("utf-8")
            applied_externs.extend(file_externs_fwd)

        atomic(fpath, raw)

    return applied_externs
