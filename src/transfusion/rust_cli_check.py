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


def suggest_rust_rewrite(kind: str, reason: str = "") -> str:
    """Return a concise, actionable Rust rewrite suggestion for a converter blocker."""
    k = (kind or "").lower()
    r = (reason or "").lower()
    if k == "external_crate":
        return "Remove the external dependency from Cargo.toml and reimplement with `std`-only Rust."
    if k == "async_not_supported" or "async" in r:
        return "Convert `async fn`/`.await` to synchronous functions returning values directly."
    if k == "unsafe_not_supported" or "unsafe" in r or "raw pointer" in r or k == "raw_pointer_not_supported":
        return "Replace `unsafe`/raw pointers with safe Rust slices (`&[T]`/`&mut [T]`) or references."
    if k == "threads_not_supported" or "thread" in r or "mutex" in r or "arc" in r:
        return "Replace threads/locks with single-threaded sequential loops and local `mut` state."
    if k == "extern_ffi_not_supported" or "extern" in r:
        return "Remove `extern` FFI declarations and implement the logic in pure safe Rust."
    if k == "missing_manifest":
        return "Run `transfusion convert` on a directory containing a `Cargo.toml` file."
    if k == "missing_src":
        return "Place Rust source files under `src/` with a `src/main.rs` entry point."
    if k == "ir_extraction":
        return "Ensure `cargo check --offline --bins` succeeds cleanly with no syntax or type errors."
    if "view_escapes" in r:
        return "Clone borrowed indexed values (e.g. `s.to_string()` / `.clone()`) before returning or packing into a tuple/struct."
    if "label" in r:
        return "Replace labeled `break 'a`/`continue 'a` with a `bool` flag or helper function returning early."
    if "trait" in r or "generic" in r:
        return "Replace trait objects or trait-bounded generics with concrete types and direct functions."
    if "lifetime" in r:
        return "Use owned `String`/`Vec<T>` or plain `&str`/`&[T]` without explicit lifetime parameters."
    if "closure" in r or "iterator" in r or "iter" in r:
        return "Rewrite iterator/closure chains as explicit `for` or `while` loops."
    if "format" in r or "fmt" in r or "specifier" in r:
        return "Use plain `{}` placeholders in `format!`/`println!`/`eprintln!` (no width/precision/debug specifiers)."
    if "unsupported rust type" in r or "type " in r and "unsupported" in r:
        return "Use supported types (`i8..i64`, `u8..u64`, `usize`, `isize`, `f64`, `bool`, `char`, `String`/`&str`, `Vec<T>`, `Option<T>`, `Result<T, E>`, tuples, plain structs/enums)."
    if "unsupported path" in r:
        return "Rewrite using supported `std` APIs (`env::args`, `io::stdin`, `fs::read_to_string`, `fs::write`, `println!`, `eprintln!`, `process::exit`)."
    if "unsupported method" in r or "method:" in r:
        return "Rewrite using explicit loops or supported methods (`len`, `push`, `pop`, `contains`, `starts_with`, `ends_with`, `split`, `trim`, `parse`, `to_string`, `clone`)."
    if "unsupported pattern" in r or "pat" in r:
        return "Simplify pattern matching to literals, ranges, wildcards, bindings, tuples, or enum variants."
    if k == "blood_build":
        return "Simplify the flagged expression to owned values, explicit types, and safe `if`/`match` control flow."
    return "Simplify this item to safe, synchronous, `std`-only Rust using plain structs, enums, loops, and `Option`/`Result`."


def locate_symbol_in_crate(crate_dir: Path, name: str, kind: str = "") -> tuple[str, int]:
    """Best-effort lookup of (relative_file, 1-based line) for a Rust item name in src/."""
    src_dir = crate_dir / "src"
    if not src_dir.is_dir() or not name:
        return ("src/main.rs", 0)
    raw = name.replace("::", ".").split(".")
    # Match module prefix if available (e.g. `counter::count_text` -> `counter.rs`)
    short = raw[-1]
    mod_hint = raw[-2] if len(raw) >= 2 else ""
    if kind == "struct":
        pat = re.compile(rf"\bstruct\s+{re.escape(short)}\b")
    elif kind == "enum":
        pat = re.compile(rf"\benum\s+{re.escape(short)}\b")
    elif kind in ("fn", "method"):
        pat = re.compile(rf"\bfn\s+{re.escape(short)}\b")
    else:
        pat = re.compile(rf"\b(?:fn|struct|enum)\s+{re.escape(short)}\b")

    candidates = sorted(src_dir.rglob("*.rs"))
    # Prioritize matching module filename
    if mod_hint:
        candidates.sort(key=lambda p: (0 if p.stem == mod_hint else 1, p.as_posix()))
    for rs in candidates:
        rel = rs.relative_to(crate_dir).as_posix()
        try:
            for lineno, line in enumerate(rs.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if pat.search(line):
                    return (rel, lineno)
        except OSError:
            continue
    return ("src/main.rs", 0)


def enrich_blocker(crate_dir: Path, blocker: dict[str, Any]) -> dict[str, Any]:
    """Guarantee every blocker dict has file, line, kind, reason, and rewrite fields."""
    out = dict(blocker)
    kind = str(out.get("kind") or "blocker")
    reason = str(out.get("reason") or "")
    file_val = out.get("file")
    line_val = out.get("line")
    if not file_val or not isinstance(line_val, int) or line_val <= 0:
        name = str(out.get("name") or "")
        if name:
            found_file, found_line = locate_symbol_in_crate(crate_dir, name, kind)
            if not file_val:
                file_val = found_file
            if not isinstance(line_val, int) or line_val <= 0:
                line_val = found_line
    out["file"] = str(file_val or "src/main.rs")
    out["line"] = int(line_val) if isinstance(line_val, int) else 0
    out["kind"] = kind
    out["reason"] = reason
    if not out.get("rewrite"):
        out["rewrite"] = suggest_rust_rewrite(kind, reason)
    return out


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
                    "rewrite": suggest_rust_rewrite("external_crate"),
                })
    return blockers


def check_cli_crate_scope(crate_dir: Path) -> list[dict[str, Any]]:
    """Return a list of exact scope blockers; empty means the crate is in scope."""
    blockers: list[dict[str, Any]] = []
    manifest = crate_dir / "Cargo.toml"
    if not manifest.is_file():
        return [{
            "file": "Cargo.toml",
            "line": 0,
            "kind": "missing_manifest",
            "reason": "Cargo.toml not found",
            "rewrite": suggest_rust_rewrite("missing_manifest"),
        }]

    blockers.extend(_check_cargo_toml(manifest))

    src_dir = crate_dir / "src"
    if not src_dir.is_dir():
        blockers.append({
            "file": "src",
            "line": 0,
            "kind": "missing_src",
            "reason": "src/ directory not found",
            "rewrite": suggest_rust_rewrite("missing_src"),
        })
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
                        "rewrite": suggest_rust_rewrite(kind, m.group(0).strip()),
                    })
    return blockers
