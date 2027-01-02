"""Function/module replacement planning and patching for `transfusion migrate`.

Interface:
- `split_free_fn_name(fn_name)` -> `(mod_rel | None, short_name) | None`
- `resolve_rs_file(copy_dir, rel_file, fn_name)` -> `Path | None`
- `find_free_fn_span(text, fn_name)` -> `(open_idx, close_idx, params_str, ret_str) | None`
- `apply_replacements_to_copy(copy_dir, candidates, edition)` -> `list[str]` (extern decls applied)
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .core import atomic
from .migrate_common import extern_block_open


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
