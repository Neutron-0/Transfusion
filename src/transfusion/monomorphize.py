"""Unified whole-program HIR monomorphization pass for Rust-to-Blood lowering.

Replaces ad-hoc generic/trait/closure special cases with one reachability-driven
worklist pass that:
  1. Specializes generic structs, enums, functions, and methods (including
     trait-bounded generics and associated types such as `Self::Item`,
     `I::Item`, and `<I as Trait>::Item`).
  2. Defunctionalizes stored and capturing closures into concrete capture
     structs (`_Closure_<id>`) with `.call(...)` methods so they can be stored
     inside generic iterator adapters (`Map<I, F>`, `Filter<I, P>`, etc.).
  3. Rewrites trait method calls to concrete monomorphized methods.
  4. Reports honest blockers in `monomorph_errors` for constructs Blood 0.0.25
     cannot express (e.g. returning `&mut T` / `Option<&mut T>`).

Zero app-specific code. Pure function over HIR JSON dicts.
"""
from __future__ import annotations

import copy
import re
from typing import Any

_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
_TYPE_ARG_SPLIT_CACHE: dict[str, tuple[str, list[str]]] = {}


def _sanitize(raw: str) -> str:
    return _IDENT_RE.sub("_", raw).strip("_") or "item"


def split_generic_type(ty: str) -> tuple[str, list[str]]:
    """Split `Foo<A, B<C>>` into `('Foo', ['A', 'B<C>'])`."""
    s = (ty or "").strip()
    if s in _TYPE_ARG_SPLIT_CACHE:
        base, args = _TYPE_ARG_SPLIT_CACHE[s]
        return base, list(args)
    if "<" not in s or not s.endswith(">"):
        return s, []
    depth = 0
    lt = -1
    for i, ch in enumerate(s):
        if ch == "<":
            if depth == 0:
                lt = i
            depth += 1
        elif ch == ">":
            depth -= 1
    if lt < 0 or depth != 0:
        return s, []
    base = s[:lt].strip()
    inner = s[lt + 1:-1]
    args: list[str] = []
    cur: list[str] = []
    d = 0
    for ch in inner:
        if ch == "<":
            d += 1
            cur.append(ch)
        elif ch == ">":
            d -= 1
            cur.append(ch)
        elif ch == "," and d == 0:
            part = "".join(cur).strip()
            if part:
                args.append(part)
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        args.append(tail)
    _TYPE_ARG_SPLIT_CACHE[s] = (base, args)
    return base, list(args)


def _strip_refs(ty: str) -> str:
    s = (ty or "").strip()
    while s.startswith("&"):
        s = s[1:].strip()
        if s.startswith("mut "):
            s = s[4:].strip()
    return s


def _strip_lifetimes(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("'")]


def _base_name(ty: str) -> str:
    clean = _strip_refs(ty)
    base, _ = split_generic_type(clean)
    return base.rsplit("::", 1)[-1]


def mangle_name(base: str, type_args: list[str]) -> str:
    clean_args = [_sanitize(a) for a in _strip_lifetimes(type_args) if a]
    if not clean_args:
        return _sanitize(base.rsplit("::", 1)[-1])
    return f"{_sanitize(base.rsplit('::', 1)[-1])}__{'_'.join(clean_args)}"


def _tp_names(item: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for tp in item.get("type_params") or []:
        if isinstance(tp, dict):
            nm = str(tp.get("name") or "")
        else:
            nm = str(tp)
        if nm and not nm.startswith("'"):
            out.append(nm)
    return out


def _subst_ty_str(ty: str, tmap: dict[str, str], assoc_resolver: Any) -> str:
    """Substitute type parameters, `Self`, and associated types inside a type string."""
    if not isinstance(ty, str) or not ty:
        return ty
    s = ty.strip()

    # Handle `<T as Trait>::Assoc` projections.
    def _repl_qproj(m: re.Match[str]) -> str:
        inner_ty = _subst_ty_str(m.group(1).strip(), tmap, assoc_resolver)
        trait_name = m.group(2).strip()
        assoc_name = m.group(3).strip()
        resolved = assoc_resolver(inner_ty, trait_name, assoc_name)
        return resolved if resolved is not None else m.group(0)

    s = re.sub(r"<([^<>]+?)\s+as\s+([^<>]+?)>::([A-Za-z_][A-Za-z0-9_]*)", _repl_qproj, s)

    # Handle `T::Assoc` and `Self::Assoc`.
    def _repl_proj(m: re.Match[str]) -> str:
        owner = m.group(1)
        assoc = m.group(2)
        if owner in tmap:
            concrete = tmap[owner]
            resolved = assoc_resolver(concrete, None, assoc)
            if resolved is not None:
                return resolved
        return m.group(0)

    s = re.sub(r"\b([A-Za-z_][A-Za-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*)\b", _repl_proj, s)

    if s in tmap:
        return tmap[s]

    if s.startswith("&mut "):
        return "&mut " + _subst_ty_str(s[5:], tmap, assoc_resolver)
    if s.startswith("&"):
        return "&" + _subst_ty_str(s[1:], tmap, assoc_resolver)

    if s.startswith("(") and s.endswith(")") and len(s) > 2:
        inner = s[1:-1]
        parts: list[str] = []
        cur: list[str] = []
        d = 0
        for ch in inner:
            if ch in "<([":
                d += 1
            elif ch in ">)]":
                d -= 1
            if ch == "," and d == 0:
                parts.append(_subst_ty_str("".join(cur).strip(), tmap, assoc_resolver))
                cur = []
            else:
                cur.append(ch)
        if cur:
            parts.append(_subst_ty_str("".join(cur).strip(), tmap, assoc_resolver))
        return "(" + ", ".join(parts) + ")"

    base, args = split_generic_type(s)
    if args:
        new_args = [_subst_ty_str(a, tmap, assoc_resolver) for a in _strip_lifetimes(args)]
        # Preserve wrapper generics supported natively by Blood (`Option`, `Result`, `Vec`).
        bshort = base.rsplit("::", 1)[-1]
        if bshort in ("Option", "Result", "Vec"):
            return f"{bshort}<{', '.join(new_args)}>"
        if new_args:
            return f"{bshort}<{', '.join(new_args)}>"
    return tmap.get(s, s)


def _match_pattern_ty(pattern: str, concrete: str, out: dict[str, str], known_params: set[str]) -> bool:
    """Unify a generic impl pattern type like `Peekable<I>` against `Peekable<Chars>`."""
    p = _strip_refs(pattern).strip()
    c = _strip_refs(concrete).strip()
    if p in known_params:
        if p in out and out[p] != c:
            return False
        out[p] = c
        return True
    pb, pargs = split_generic_type(p)
    cb, cargs = split_generic_type(c)
    pargs = _strip_lifetimes(pargs)
    cargs = _strip_lifetimes(cargs)
    if pb.rsplit("::", 1)[-1] != cb.rsplit("::", 1)[-1]:
        return False
    if len(pargs) != len(cargs):
        return False
    for pa, ca in zip(pargs, cargs):
        if not _match_pattern_ty(pa, ca, out, known_params):
            return False
    return True


def _collect_free_vars(node: Any, bound: set[str], out: list[str]) -> None:
    if isinstance(node, list):
        for x in node:
            _collect_free_vars(x, bound, out)
        return
    if not isinstance(node, dict):
        return
    k = node.get("kind")
    if k == "local":
        nm = str(node.get("name") or "")
        if nm and nm not in bound and nm not in out:
            out.append(nm)
        return
    if k == "let":
        _collect_free_vars(node.get("init"), bound, out)
        nm = str(node.get("name") or "")
        if nm:
            bound.add(nm)
        return
    if k == "block":
        inner_bound = set(bound)
        for st in node.get("stmts") or []:
            _collect_free_vars(st, inner_bound, out)
        _collect_free_vars(node.get("tail"), inner_bound, out)
        return
    if k == "closure":
        inner_bound = set(bound) | {str(p) for p in (node.get("params") or [])}
        _collect_free_vars(node.get("body"), inner_bound, out)
        return
    for v in node.values():
        _collect_free_vars(v, bound, out)


def _has_mut_ref_return(ty: str) -> bool:
    s = (ty or "").strip()
    return "&mut " in s


def monomorphize_hir(ir: dict[str, Any]) -> dict[str, Any]:
    """Run one unified monomorphization + closure-defunctionalization pass over HIR JSON.

    Returns a new HIR JSON dict containing concrete specialized structs, enums,
    functions, and methods, plus `monomorph_errors` listing anything Blood
    cannot express directly (such as `Option<&mut T>` returns).
    """
    out = copy.deepcopy(ir)
    errors: list[dict[str, str]] = []

    generic_structs: dict[str, dict[str, Any]] = {}
    generic_enums: dict[str, dict[str, Any]] = {}
    generic_fns: dict[str, dict[str, Any]] = {}
    generic_methods: dict[tuple[str, str], list[dict[str, Any]]] = {}
    trait_impls: list[dict[str, Any]] = []

    concrete_structs: list[dict[str, Any]] = []
    concrete_enums: list[dict[str, Any]] = []
    concrete_fns: list[dict[str, Any]] = []
    concrete_methods: list[dict[str, Any]] = []

    for st in out.get("structs") or []:
        if st.get("blocked_reason"):
            concrete_structs.append(st)
            continue
        if _tp_names(st):
            generic_structs[st["name"]] = st
        else:
            concrete_structs.append(st)

    for en in out.get("enums") or []:
        if en.get("blocked_reason"):
            concrete_enums.append(en)
            continue
        if _tp_names(en):
            generic_enums[en["name"]] = en
        else:
            concrete_enums.append(en)

    for fn in out.get("functions") or []:
        if fn.get("blocked_reason") or fn.get("is_stub"):
            concrete_fns.append(fn)
            continue
        if _tp_names(fn):
            generic_fns[fn["name"]] = fn
        else:
            concrete_fns.append(fn)

    for m in out.get("methods") or []:
        if m.get("blocked_reason"):
            concrete_methods.append(m)
            continue
        if m.get("trait"):
            trait_impls.append(m)
        if _tp_names(m):
            key = (str(m.get("type") or ""), str(m.get("name") or ""))
            generic_methods.setdefault(key, []).append(m)
        else:
            concrete_methods.append(m)

    # Memo tables for already-emitted specializations.
    spec_structs: dict[str, str] = {}
    spec_enums: dict[str, str] = {}
    spec_fns: dict[str, str] = {}
    spec_methods: dict[tuple[str, str], str] = {}
    worklist: list[tuple[str, Any]] = []
    closure_counter = 0

    def _find_trait_impl(concrete_ty: str, trait_name: str | None, method_name: str | None) -> tuple[dict[str, Any], dict[str, str]] | None:
        for cand in trait_impls:
            if trait_name:
                ct = str(cand.get("trait") or "")
                if ct != trait_name and ct.rsplit("::", 1)[-1] != trait_name.rsplit("::", 1)[-1]:
                    continue
            if method_name and str(cand.get("name") or "") != method_name:
                continue
            pat = str(cand.get("self_ty") or cand.get("type") or "")
            kp = set(_tp_names(cand))
            tmap: dict[str, str] = {}
            if _match_pattern_ty(pat, concrete_ty, tmap, kp):
                tmap["Self"] = concrete_ty
                return cand, tmap
        return None

    def resolve_assoc(concrete_ty: str, trait_name: str | None, assoc_name: str) -> str | None:
        match = _find_trait_impl(concrete_ty, trait_name, None)
        if not match:
            return None
        cand, tmap = match
        raw_assoc = (cand.get("assoc_types") or {}).get(assoc_name)
        if not raw_assoc:
            return None
        return _subst_ty_str(str(raw_assoc), tmap, resolve_assoc)

    def ensure_struct(ty: str) -> str:
        raw_ty = (ty or "").strip()
        if raw_ty in ("&[u8]", "str", "&str", "()", "bool", "char", "f32", "f64") or raw_ty.startswith("&["):
            return raw_ty
        clean = _strip_refs(raw_ty)
        mut_prefix = "&mut " if raw_ty.startswith("&mut ") else ""
        base, args = split_generic_type(clean)
        bshort = base.rsplit("::", 1)[-1]
        if bshort in ("Option", "Result", "Vec"):
            res_ty = f"{bshort}<{', '.join(ensure_struct(a) for a in _strip_lifetimes(args))}>" if args else bshort
            return f"{mut_prefix}{res_ty}"
        if bshort not in generic_structs:
            return raw_ty
        args = _strip_lifetimes(args)
        tmpl = generic_structs[bshort]
        tps = _tp_names(tmpl)
        if len(args) != len(tps):
            return f"{mut_prefix}{clean}"
        mangled = mangle_name(bshort, args)
        if mangled in spec_structs:
            return f"{mut_prefix}{spec_structs[mangled]}"
        spec_structs[mangled] = mangled
        resolved_args = [ensure_struct(a) for a in args]
        tmap = dict(zip(tps, resolved_args))
        tmap["Self"] = mangled
        new_st = copy.deepcopy(tmpl)
        new_st["name"] = mangled
        new_st["path"] = mangled
        new_st["type_params"] = []
        for f in new_st.get("fields") or []:
            fty = _subst_ty_str(str(f.get("ty") or ""), tmap, resolve_assoc)
            f["ty"] = ensure_struct(fty)
            f["orig_ty"] = f["ty"]
        concrete_structs.append(new_st)
        return f"{mut_prefix}{mangled}"

    def ensure_enum(ty: str) -> str:
        clean = _strip_refs(ty)
        base, args = split_generic_type(clean)
        bshort = base.rsplit("::", 1)[-1]
        if bshort not in generic_enums:
            return clean
        args = _strip_lifetimes(args)
        tmpl = generic_enums[bshort]
        tps = _tp_names(tmpl)
        if len(args) != len(tps):
            return clean
        mangled = mangle_name(bshort, args)
        if mangled in spec_enums:
            return spec_enums[mangled]
        spec_enums[mangled] = mangled
        resolved_args = [ensure_struct(a) for a in args]
        tmap = dict(zip(tps, resolved_args))
        tmap["Self"] = mangled
        new_en = copy.deepcopy(tmpl)
        new_en["name"] = mangled
        new_en["path"] = mangled
        new_en["type_params"] = []
        for v in new_en.get("variants") or []:
            for f in v.get("fields") or []:
                fty = _subst_ty_str(str(f.get("ty") or ""), tmap, resolve_assoc)
                f["ty"] = ensure_struct(fty)
                f["orig_ty"] = f["ty"]
        concrete_enums.append(new_en)
        return mangled

    def ensure_closure_struct(closure_node: dict[str, Any], local_types: dict[str, str], tmap: dict[str, str]) -> tuple[str, str]:
        nonlocal closure_counter
        cid = f"_Closure_{closure_counter}"
        closure_counter += 1
        params = [str(p) for p in (closure_node.get("params") or [])]
        bound = set(params)
        free_vars: list[str] = []
        _collect_free_vars(closure_node.get("body"), bound, free_vars)
        caps = [(nm, local_types.get(nm, "i64")) for nm in free_vars if nm in local_types]
        fields = [{"name": nm, "ty": ensure_struct(ty), "orig_ty": ensure_struct(ty), "public": False} for nm, ty in caps]
        if not fields:
            fields = [{"name": "_empty", "ty": "u8", "orig_ty": "u8", "public": False}]
        concrete_structs.append({
            "name": cid,
            "path": cid,
            "public": False,
            "is_tuple": False,
            "type_params": [],
            "fields": fields,
            "blocked_reason": None,
        })
        ret_ty = _subst_ty_str(str(closure_node.get("ret_ty") or closure_node.get("ty") or "i64"), tmap, resolve_assoc)
        param_tys = [_subst_ty_str(str(t), tmap, resolve_assoc) for t in (closure_node.get("param_tys") or ["i64"] * len(params))]
        if len(param_tys) < len(params):
            param_tys.extend(["i64"] * (len(params) - len(param_tys)))
        call_params = [{"name": "_env", "ty": cid, "orig_ty": cid, "mut_param": False, "is_ref": False}]
        for pname, pty in zip(params, param_tys):
            pty_c = ensure_struct(pty)
            call_params.append({"name": pname, "ty": pty_c, "orig_ty": pty_c, "mut_param": False, "is_ref": False})
        body = copy.deepcopy(closure_node.get("body"))
        # Replace captured locals with `_env.<name>`.
        cap_names = {nm for nm, _ in caps}

        def _rw_cap(n: Any) -> Any:
            if isinstance(n, list):
                return [_rw_cap(x) for x in n]
            if not isinstance(n, dict):
                return n
            if n.get("kind") == "local" and n.get("name") in cap_names:
                return {
                    "kind": "field",
                    "base": {"kind": "local", "name": "_env", "ty": cid},
                    "field": n["name"],
                    "ty": local_types.get(n["name"], n.get("ty", "i64")),
                }
            return {kk: _rw_cap(vv) for kk, vv in n.items()}

        concrete_methods.append({
            "type": cid,
            "self_ty": cid,
            "name": "call",
            "path": f"{cid}::call",
            "public": False,
            "type_params": [],
            "params": call_params,
            "result": ensure_struct(ret_ty),
            "result_is_ref": False,
            "body": _rw_cap(body),
            "blocked_reason": None,
        })
        return cid, f"{cid}::call"

    def ensure_method(recv_ty: str, method_name: str) -> str | None:
        raw_clean = _strip_refs(recv_ty)
        base, args = split_generic_type(raw_clean)
        bshort = base.rsplit("::", 1)[-1]
        args = _strip_lifetimes(args)
        clean_recv = ensure_struct(raw_clean)
        key = (clean_recv, method_name)
        if key in spec_methods:
            return spec_methods[key]
        match_ty = f"{bshort}<{', '.join(args)}>" if args else bshort
        tmpl: dict[str, Any] | None = None
        tmap: dict[str, str] = {}
        # Prefer inherent generic method, then trait impl.
        cands = generic_methods.get((bshort, method_name)) or []
        for cand in cands:
            kp = set(_tp_names(cand))
            pat = str(cand.get("self_ty") or cand.get("type") or "")
            cand_map: dict[str, str] = {}
            if _match_pattern_ty(pat, match_ty, cand_map, kp):
                tmpl = cand
                tmap = cand_map
                tmap["Self"] = match_ty
                break
        if tmpl is None:
            match = _find_trait_impl(match_ty, None, method_name)
            if match:
                tmpl, tmap = match
        if tmpl is None:
            return None
        mangled_owner = mangle_name(bshort, args) if args else bshort
        spec_name = f"{mangled_owner}.{method_name}"
        spec_methods[key] = spec_name
        ret_raw = _subst_ty_str(str(tmpl.get("result") or "()"), tmap, resolve_assoc)
        if _has_mut_ref_return(ret_raw):
            errors.append({
                "kind": "blood_limit_mut_ref_return",
                "item": spec_name,
                "reason": f"Blood 0.0.25 cannot express returning mutable reference type `{ret_raw}` (no `&mut` in return types; only `mut param: T` parameters)",
            })
            return None
        new_m = copy.deepcopy(tmpl)
        new_m["type"] = mangled_owner
        new_m["self_ty"] = mangled_owner
        new_m["path"] = f"{mangled_owner}::{method_name}"
        new_m["type_params"] = []
        new_m["result"] = ensure_struct(ret_raw)
        for p in new_m.get("params") or []:
            pty = _subst_ty_str(str(p.get("ty") or ""), tmap, resolve_assoc)
            p["ty"] = ensure_struct(pty)
            p["orig_ty"] = p["ty"]
        concrete_methods.append(new_m)
        worklist.append(("method", (new_m, tmap)))
        return spec_name

    def _rewrite_body(node: Any, tmap: dict[str, str], local_types: dict[str, str]) -> Any:
        if isinstance(node, list):
            return [_rewrite_body(x, tmap, local_types) for x in node]
        if not isinstance(node, dict):
            return node
        k = node.get("kind")
        if k == "let":
            nm = str(node.get("name") or "")
            raw_ty = _subst_ty_str(str(node.get("ty") or ""), tmap, resolve_assoc)
            init = node.get("init")
            if isinstance(init, dict) and init.get("kind") == "closure":
                cid, _call_name = ensure_closure_struct(init, local_types, tmap)
                if nm:
                    local_types[nm] = cid
                # Build struct literal capturing local vars.
                st_def = next((s for s in concrete_structs if s["name"] == cid), None)
                lit_fields = []
                for f in (st_def or {}).get("fields") or []:
                    fname = f["name"]
                    if fname == "_empty":
                        lit_fields.append({"name": "_empty", "expr": {"kind": "lit", "ty": "u8", "value": "0"}})
                    else:
                        lit_fields.append({"name": fname, "expr": {"kind": "local", "name": fname, "ty": f["ty"]}})
                return {
                    "kind": "let",
                    "name": nm,
                    "ty": cid,
                    "init": {"kind": "struct_lit", "path": cid, "ty": cid, "fields": lit_fields},
                }
            new_init = _rewrite_body(init, tmap, local_types)
            if nm and raw_ty:
                local_types[nm] = ensure_struct(raw_ty)
            res = dict(node, init=new_init)
            if raw_ty:
                res["ty"] = ensure_struct(raw_ty)
            return res

        raw_recv_ty = ""
        if k == "method_call" and isinstance(node.get("recv"), dict):
            raw_recv_ty = _subst_ty_str(str(node["recv"].get("ty") or ""), tmap, resolve_assoc)
        res = {kk: _rewrite_body(vv, tmap, local_types) for kk, vv in node.items()}
        if "ty" in res and isinstance(res["ty"], str):
            new_ty = _subst_ty_str(res["ty"], tmap, resolve_assoc)
            res["ty"] = ensure_struct(new_ty)
        if k == "struct_lit":
            raw_path = str(res.get("ty") or res.get("path") or "")
            mangled = ensure_struct(raw_path)
            if mangled and mangled != raw_path:
                res["path"] = mangled
                res["ty"] = mangled
        elif k == "method_call":
            recv = res.get("recv") or {}
            recv_ty = raw_recv_ty or str(recv.get("ty") or "")
            mname = str(res.get("method") or "")
            if recv_ty and mname:
                if recv_ty.startswith("_Closure_"):
                    res["method"] = "call"
                else:
                    ensure_method(recv_ty, mname)
        return res

    # Seed worklist with existing concrete functions and methods.
    for fn in list(concrete_fns):
        if fn.get("blocked_reason"):
            continue
        if _has_mut_ref_return(str(fn.get("result") or "")):
            errors.append({
                "kind": "blood_limit_mut_ref_return",
                "item": str(fn.get("name") or ""),
                "reason": f"Blood 0.0.25 cannot express returning mutable reference type `{fn.get('result')}`",
            })
        worklist.append(("fn", (fn, {})))
    for m in list(concrete_methods):
        if m.get("blocked_reason"):
            continue
        if _has_mut_ref_return(str(m.get("result") or "")):
            errors.append({
                "kind": "blood_limit_mut_ref_return",
                "item": f"{m.get('type')}.{m.get('name')}",
                "reason": f"Blood 0.0.25 cannot express returning mutable reference type `{m.get('result')}`",
            })
        worklist.append(("method", (m, {})))

    processed = 0
    while processed < len(worklist) and processed < 2000:
        _kind, (item, tmap) = worklist[processed]
        processed += 1
        local_types: dict[str, str] = {}
        for p in item.get("params") or []:
            pname = str(p.get("name") or "")
            pty = ensure_struct(_subst_ty_str(str(p.get("ty") or ""), tmap, resolve_assoc))
            p["ty"] = pty
            if pname:
                local_types[pname] = pty
        if item.get("body"):
            item["body"] = _rewrite_body(item["body"], tmap, local_types)

    out["structs"] = concrete_structs
    out["enums"] = concrete_enums
    out["functions"] = concrete_fns
    out["methods"] = concrete_methods
    out["monomorph_errors"] = errors
    if errors or spec_structs or spec_enums or spec_methods or closure_counter:
        out.setdefault("rewrites_applied", []).append("monomorphize")
    return out
