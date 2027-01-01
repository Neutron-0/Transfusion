"""Compiler DefId-based name resolution for whole-program Rust-to-Blood conversion.

Resolves every struct, enum, variant, function, method, and const by compiler
`def_id` (never by path text), handling modules, re-exports, aliases, lib+bin
crates, and duplicate names across modules.
"""
from __future__ import annotations

import copy
import re
from typing import Any

_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
_BLOOD_RESERVED = frozenset({"region"})


def _sanitize_segment(raw: str) -> str:
    s = _IDENT_RE.sub("_", raw).strip("_")
    return s or "item"


def _unique_blood_name(preferred: str, used: set[str], fallback_key: str) -> str:
    base = _sanitize_segment(preferred)
    if base in _BLOOD_RESERVED:
        base = f"r#{base}"
    if base not in used:
        used.add(base)
        return base
    # Deterministic collision suffix derived from def_id hash tail.
    suffix = _sanitize_segment(fallback_key[-8:])
    cand = f"{base}_{suffix}"
    n = 2
    while cand in used:
        cand = f"{base}_{suffix}_{n}"
        n += 1
    used.add(cand)
    return cand


def _preferred_from_def_path(def_path: str, short_name: str, *, is_main: bool = False) -> str:
    if is_main:
        return "main"
    if not def_path:
        return short_name or "item"
    # Strip leading crate name only when unambiguous; otherwise keep full path mangled.
    parts = [p for p in def_path.split("::") if p and not p.startswith("{")]
    if not parts:
        return short_name or "item"
    return "__".join(_sanitize_segment(p) for p in parts)


def merge_crate_irs(loaded: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge HIR JSON outputs from lib+bin targets using `def_id` deduplication."""
    if not loaded:
        return {}
    ordered = sorted(loaded, key=lambda d: (0 if d.get("crate_type") == "bin" else 1, d.get("crate", "")))
    merged = copy.deepcopy(ordered[0])
    for key in ("structs", "enums", "functions", "methods", "consts", "custom_default_types"):
        merged.setdefault(key, [])

    seen_def_ids: dict[str, set[str]] = {}
    for key in ("structs", "enums", "functions", "methods", "consts"):
        s: set[str] = set()
        for item in merged.get(key) or []:
            did = str(item.get("def_id") or "")
            if did:
                s.add(did)
        seen_def_ids[key] = s

    seen_custom_default = set(merged.get("custom_default_types") or [])

    for extra in ordered[1:]:
        for key in ("structs", "enums", "functions", "methods", "consts"):
            s = seen_def_ids[key]
            for item in extra.get(key) or []:
                did = str(item.get("def_id") or "")
                if did and did in s:
                    continue
                if did:
                    s.add(did)
                merged[key].append(copy.deepcopy(item))
        for t in extra.get("custom_default_types") or []:
            if t not in seen_custom_default:
                seen_custom_default.add(t)
                merged["custom_default_types"].append(t)

    return merged


def build_def_id_tables(ir: dict[str, Any]) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """Return `(def_id_to_blood_name, const_defs_by_def_id)` across the merged IR."""
    used_names: set[str] = set()
    did_to_name: dict[str, str] = {}
    const_defs: dict[str, dict[str, Any]] = {}

    def _register_items(items: list[dict[str, Any]], *, allow_main: bool = False) -> None:
        # First pass: reserve `main` and short names when globally unique.
        counts: dict[str, int] = {}
        for it in items:
            nm = str(it.get("name") or "")
            if nm:
                counts[nm] = counts.get(nm, 0) + 1
        for it in items:
            did = str(it.get("def_id") or "")
            if not did or did in did_to_name:
                continue
            nm = str(it.get("name") or "")
            dpath = str(it.get("def_path") or it.get("path") or nm)
            is_main = allow_main and nm == "main" and counts.get("main", 0) >= 1 and "main" not in used_names
            if is_main:
                preferred = "main"
            elif nm and counts.get(nm, 0) == 1:
                preferred = nm
            else:
                preferred = _preferred_from_def_path(dpath, nm, is_main=False)
            did_to_name[did] = _unique_blood_name(preferred, used_names, did)

    _register_items(ir.get("structs") or [])
    _register_items(ir.get("enums") or [])
    for en in ir.get("enums") or []:
        en_did = str(en.get("def_id") or "")
        en_name = did_to_name.get(en_did, str(en.get("name") or ""))
        for v in en.get("variants") or []:
            vdid = str(v.get("def_id") or "")
            if vdid and vdid not in did_to_name:
                vname = str(v.get("name") or "")
                did_to_name[vdid] = f"{en_name}::{vname}"

    _register_items(ir.get("functions") or [], allow_main=True)
    for m in ir.get("methods") or []:
        mdid = str(m.get("def_id") or "")
        if mdid and mdid not in did_to_name:
            mtype = str(m.get("type") or "")
            mname = str(m.get("name") or "")
            # Inherent/trait methods use Blood's `Type.method` notation in `rust_ir.py`.
            did_to_name[mdid] = f"{mtype}.{mname}"

    for c in ir.get("consts") or []:
        cdid = str(c.get("def_id") or "")
        if cdid:
            const_defs[cdid] = c

    return did_to_name, const_defs


def resolve_ir_node_by_def_id(
    node: Any,
    did_to_name: dict[str, str],
    const_defs: dict[str, dict[str, Any]],
) -> Any:
    """Resolve references inside an HIR expression/pattern node by `def_id`."""
    if isinstance(node, list):
        return [resolve_ir_node_by_def_id(x, did_to_name, const_defs) for x in node]
    if not isinstance(node, dict):
        return node

    k = node.get("kind")
    did = str(node.get("def_id") or "")

    # Inline cross-crate const references by DefId.
    if k == "path" and did and did in const_defs:
        c = const_defs[did]
        return {
            "kind": "const_ref",
            "path": c.get("def_path", node.get("path", "")),
            "def_id": did,
            "ty": node.get("ty") or c.get("ty", ""),
            "expr": copy.deepcopy(c["expr"]),
        }

    if k in ("path", "ctor", "struct_lit") and did and did in did_to_name:
        out = {kk: resolve_ir_node_by_def_id(vv, did_to_name, const_defs) for kk, vv in node.items()}
        out["path"] = did_to_name[did]
        return out

    if k in ("tuple_struct", "struct") and did and did in did_to_name:
        out = {kk: resolve_ir_node_by_def_id(vv, did_to_name, const_defs) for kk, vv in node.items()}
        out["path"] = did_to_name[did]
        return out

    return {kk: resolve_ir_node_by_def_id(vv, did_to_name, const_defs) for kk, vv in node.items()}
