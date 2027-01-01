"""Scope validator for whole-program std-only Rust CLI conversion."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any


_BLOCKED_TOML_SECTIONS = {
    "dependencies",
    "target",
    "build-dependencies",
}

_BLOCKED_SOURCE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("async_not_supported", re.compile(r"\basync\s+(?:fn|block|move|\{)")),
    ("unsafe_not_supported", re.compile(r"\bunsafe\s+(?:fn|impl|trait|extern|\{)")),
    ("threads_not_supported", re.compile(r"\b(?:std::thread|thread::spawn|std::sync::(?:Mutex|RwLock|Arc|Condvar|Barrier|mpsc))")),
    ("raw_pointer_not_supported", re.compile(r"\*(?:const|mut)\s+\w")),
    ("extern_ffi_not_supported", re.compile(r"\bextern\s+(?:\"[^\"]+\"\s*)?(?:\{|fn\b)")),
]


def _strip_rust_comments_and_strings(text: str) -> str:
    """Replace comments and string/char literal bodies with spaces, preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
        elif ch == '"':
            out.append('"')
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
            if i < n:
                out.append('"')
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _check_cargo_toml(manifest: Path) -> list[dict[str, Any]]:
    blockers: list[dict[str, Any]] = []
    section = ""
    for lineno, raw in enumerate(manifest.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        base_section = section.split(".", 1)[0]
        if base_section in _BLOCKED_TOML_SECTIONS or section == "workspace.dependencies":
            dep_name = line.split("=", 1)[0].strip()
            if dep_name:
                blockers.append({
                    "file": "Cargo.toml",
                    "line": lineno,
                    "kind": "external_crate",
                    "reason": f"external dependency not supported: {dep_name} (in [{section}])",
                })
    return blockers


def check_cli_crate_scope(crate_dir: Path) -> list[dict[str, Any]]:
    """Return a list of exact scope blockers; empty means the crate is in scope."""
    blockers: list[dict[str, Any]] = []
    manifest = crate_dir / "Cargo.toml"
    if not manifest.is_file():
        return [{"file": "Cargo.toml", "line": 0, "kind": "missing_manifest", "reason": "Cargo.toml not found"}]

    blockers.extend(_check_cargo_toml(manifest))

    src_dir = crate_dir / "src"
    if not src_dir.is_dir():
        blockers.append({"file": "src", "line": 0, "kind": "missing_src", "reason": "src/ directory not found"})
        return blockers

    for rs in sorted(src_dir.rglob("*.rs")):
        rel = rs.relative_to(crate_dir).as_posix()
        raw = rs.read_text(encoding="utf-8", errors="replace")
        cleaned = _strip_rust_comments_and_strings(raw)
        for lineno, line in enumerate(cleaned.splitlines(), 1):
            for kind, pat in _BLOCKED_SOURCE_PATTERNS:
                m = pat.search(line)
                if m:
                    blockers.append({
                        "file": rel,
                        "line": lineno,
                        "kind": kind,
                        "reason": f"{kind}: `{m.group(0).strip()}`",
                    })
    return blockers
