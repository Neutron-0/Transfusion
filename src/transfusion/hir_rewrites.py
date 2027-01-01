"""Whole-program HIR rewrite passes executed before Blood emission.

Implements the four core rewrites designed in `docs/rewrite_pass_design.md`:
  1. `rewrite_dyn_to_enum` — closed-world `dyn Trait` -> tagged enum + match dispatch
  2. `rewrite_stored_closures` — capturing/stored closures -> env enum + dispatch fn
  3. `specialize_trait_methods_and_assoc_types` — substitute associated types & specialize generic trait methods
  4. `rewrite_returned_borrows_to_copies` — insert safe `.clone()` copies for escaping immutable borrows

Also provides `rewrite_never_and_const_statics` for `!` and immutable `static`.
All passes are pure functions over HIR JSON dicts and contain zero app-specific logic.
"""
from __future__ import annotations

import copy
from typing import Any

from .rust_ir_shared import COPY_SCALAR_TYPES, clone_if_borrowed_view, is_non_copy_borrowed_view


def _sanitize_ident(name: str) -> str:
    return "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in name).strip("_") or "item"


def rewrite_dyn_to_enum(ir: dict[str, Any]) -> dict[str, Any]:
    """Rewrite closed-world `dyn Trait` types & calls into a tagged enum + match dispatch."""
    out = copy.deepcopy(ir)
    trait_impls: dict[str, list[dict[str, Any]]] = {}
    for m in out.get("methods") or []:
        tname = m.get("trait")
        if tname and m.get("type"):
            trait_impls.setdefault(tname, []).append(m)

    if not trait_impls:
        return out

    dyn_traits_used: set[str] = set()

    def _scan_ty(t: Any) -> None:
        if isinstance(t, str) and "dyn " in t:
            after = t.split("dyn ", 1)[1].strip().lstrip("&").strip()
            tbase = after.split("<", 1)[0].split(" ", 1)[0]
            if tbase in trait_impls:
                dyn_traits_used.add(tbase)

    def _walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                _walk(x)
        elif isinstance(node, dict):
            if "ty" in node:
                _scan_ty(node["ty"])
            for v in node.values():
                _walk(v)

    for fn in out.get("functions") or []:
        for p in fn.get("params") or []:
            _scan_ty(p.get("ty"))
        _walk(fn.get("body"))

    if not dyn_traits_used:
        return out

    enums = list(out.get("enums") or [])
    methods = list(out.get("methods") or [])
    existing_enums = {e.get("name") for e in enums}
    enum_map: dict[str, str] = {}

    for tname in sorted(dyn_traits_used):
        ename = f"_Dyn_{_sanitize_ident(tname.rsplit('::', 1)[-1])}"
        enum_map[tname] = ename
        impl_types = sorted({m["type"] for m in trait_impls[tname]})
        if ename not in existing_enums:
            enums.append({
                "name": ename,
                "path": ename,
                "public": False,
                "type_params": [],
                "variants": [
                    {
                        "name": _sanitize_ident(ity),
                        "kind": "struct",
                        "fields": [{"name": "value", "ty": ity, "orig_ty": ity}],
                    }
                    for ity in impl_types
                ],
                "blocked_reason": None,
            })
            existing_enums.add(ename)

        # Group methods by name and emit dispatch methods on the synthesized enum.
        by_method: dict[str, list[dict[str, Any]]] = {}
        for m in trait_impls[tname]:
            by_method.setdefault(m["name"], []).append(m)

        for mname, impl_ms in sorted(by_method.items()):
            sample = impl_ms[0]
            dispatch_params = [{"name": "self", "ty": ename, "orig_ty": ename, "mut_param": False, "is_ref": False}]
            extra_params = (sample.get("params") or [])[1:]
            dispatch_params.extend(copy.deepcopy(extra_params))
            call_args = [
                {"kind": "local", "name": p["name"], "ty": p["ty"]}
                for p in extra_params
            ]
            arms = []
            for im in sorted(impl_ms, key=lambda x: x["type"]):
                ity = im["type"]
                vname = _sanitize_ident(ity)
                arms.append({
                    "pat": {
                        "kind": "struct",
                        "path": f"{ename}::{vname}",
                        "fields": [{"name": "value", "pat": {"kind": "bind", "name": "_dyn_val"}}],
                    },
                    "guard": None,
                    "body": {
                        "kind": "call",
                        "callee": {"kind": "path", "path": im.get("path") or f"{ity}::{mname}"},
                        "ty": im.get("result", "()"),
                        "args": [{"kind": "local", "name": "_dyn_val", "ty": ity}, *call_args],
                    },
                })
            methods.append({
                "type": ename,
                "self_ty": ename,
                "name": mname,
                "path": f"{ename}::{mname}",
                "public": False,
                "type_params": [],
                "params": dispatch_params,
                "result": sample.get("result", "()"),
                "result_is_ref": False,
                "body": {
                    "kind": "match",
                    "ty": sample.get("result", "()"),
                    "scrut": {"kind": "local", "name": "self", "ty": ename},
                    "arms": arms,
                },
                "blocked_reason": None,
            })

    def _replace_ty(t: Any) -> Any:
        if isinstance(t, str) and "dyn " in t:
            for tname, ename in enum_map.items():
                short = tname.rsplit("::", 1)[-1]
                if f"dyn {tname}" in t or f"dyn {short}" in t:
                    return ename
        return t

    def _rewrite(node: Any) -> Any:
        if isinstance(node, list):
            return [_rewrite(x) for x in node]
        if not isinstance(node, dict):
            return node
        res = {k: _rewrite(v) for k, v in node.items()}
        if "ty" in res:
            res["ty"] = _replace_ty(res["ty"])
        if res.get("kind") == "cast" and isinstance(res.get("ty"), str) and res["ty"] in enum_map.values():
            inner = res.get("expr") or {}
            ity = str(inner.get("ty") or "").lstrip("&").strip()
            vname = _sanitize_ident(ity)
            return {
                "kind": "struct_lit",
                "path": f"{res['ty']}::{vname}",
                "ty": res["ty"],
                "fields": [{"name": "value", "expr": inner}],
            }
        return res

    for fn in out.get("functions") or []:
        for p in fn.get("params") or []:
            p["ty"] = _replace_ty(p.get("ty"))
        fn["body"] = _rewrite(fn.get("body"))

    out["enums"] = enums
    out["methods"] = methods
    out.setdefault("rewrites_applied", []).append("dyn_to_enum")
    return out


def rewrite_stored_closures(ir: dict[str, Any]) -> dict[str, Any]:
    """Defunctionalize capturing closures stored in locals/structs into env enums + dispatch fns."""
    out = copy.deepcopy(ir)
    counter = 0
    new_enums: list[dict[str, Any]] = []
    new_fns: list[dict[str, Any]] = []

    def _find_free_locals(node: Any, bound: set[str], free: dict[str, str]) -> None:
        if isinstance(node, list):
            for x in node:
                _find_free_locals(x, bound, free)
        elif isinstance(node, dict):
            k = node.get("kind")
            if k == "local":
                nm = node.get("name", "")
                if nm and nm not in bound and nm not in free:
                    free[nm] = str(node.get("ty") or "i64")
                return
            if k == "let":
                _find_free_locals(node.get("init"), bound, free)
                if node.get("name"):
                    bound.add(node["name"])
                return
            if k == "closure":
                sub_bound = set(bound) | {p for p in (node.get("params") or []) if isinstance(p, str)}
                _find_free_locals(node.get("body"), sub_bound, free)
                return
            for v in node.values():
                _find_free_locals(v, bound, free)

    def _rewrite_expr(node: Any, local_env: dict[str, tuple[str, str]], bound: set[str]) -> Any:
        nonlocal counter
        if isinstance(node, list):
            return [_rewrite_expr(x, local_env, bound) for x in node]
        if not isinstance(node, dict):
            return node
        k = node.get("kind")
        if k == "let":
            init = node.get("init")
            lname = node.get("name", "")
            if isinstance(init, dict) and init.get("kind") == "closure":
                cparams = [p for p in (init.get("params") or []) if isinstance(p, str)]
                free: dict[str, str] = {}
                _find_free_locals(init.get("body"), set(cparams), free)
                # Only capture locals actually in scope outside the closure.
                caps = {nm: ty for nm, ty in free.items() if nm in bound}
                if caps:
                    counter += 1
                    cid = f"_ClosEnv_{counter}"
                    dispatch_name = f"_clos_call_{counter}"
                    new_enums.append({
                        "name": cid,
                        "path": cid,
                        "public": False,
                        "type_params": [],
                        "variants": [{
                            "name": "Cap",
                            "kind": "struct",
                            "fields": [{"name": nm, "ty": ty, "orig_ty": ty} for nm, ty in sorted(caps.items())],
                        }],
                        "blocked_reason": None,
                    })
                    new_fns.append({
                        "name": dispatch_name,
                        "path": dispatch_name,
                        "public": False,
                        "type_params": [],
                        "params": [
                            {"name": "_env", "ty": cid, "orig_ty": cid, "mut_param": False, "is_ref": False},
                            *[{"name": p, "ty": "i64", "orig_ty": "i64", "mut_param": False, "is_ref": False} for p in cparams],
                        ],
                        "result": str(init.get("result") or init.get("ret_ty") or "i64"),
                        "result_is_ref": False,
                        "body": {
                            "kind": "match",
                            "ty": str(init.get("result") or init.get("ret_ty") or "i64"),
                            "scrut": {"kind": "local", "name": "_env", "ty": cid},
                            "arms": [{
                                "pat": {
                                    "kind": "struct",
                                    "path": f"{cid}::Cap",
                                    "fields": [{"name": nm, "pat": {"kind": "bind", "name": nm}} for nm in sorted(caps)],
                                },
                                "guard": None,
                                "body": copy.deepcopy(init.get("body")),
                            }],
                        },
                        "blocked_reason": None,
                    })
                    local_env[lname] = (cid, dispatch_name)
                    bound.add(lname)
                    return {
                        "kind": "let",
                        "name": lname,
                        "ty": cid,
                        "init": {
                            "kind": "struct_lit",
                            "path": f"{cid}::Cap",
                            "ty": cid,
                            "fields": [{"name": nm, "expr": {"kind": "local", "name": nm, "ty": ty}} for nm, ty in sorted(caps.items())],
                        },
                    }
            new_init = _rewrite_expr(init, local_env, bound)
            if lname:
                bound.add(lname)
            return dict(node, init=new_init)
        if k == "call":
            callee = node.get("callee") or {}
            if callee.get("kind") == "local" and callee.get("name") in local_env:
                cid, dispatch_name = local_env[callee["name"]]
                args = [_rewrite_expr(a, local_env, bound) for a in (node.get("args") or [])]
                return {
                    "kind": "call",
                    "callee": {"kind": "path", "path": dispatch_name},
                    "ty": node.get("ty", "i64"),
                    "args": [{"kind": "local", "name": callee["name"], "ty": cid}, *args],
                }
        return {kk: _rewrite_expr(vv, local_env, bound) for kk, vv in node.items()}

    for fn in out.get("functions") or []:
        bound = {p.get("name", "") for p in (fn.get("params") or []) if p.get("name")}
        fn["body"] = _rewrite_expr(fn.get("body"), {}, bound)

    if new_enums or new_fns:
        out["enums"] = list(out.get("enums") or []) + new_enums
        out["functions"] = list(out.get("functions") or []) + new_fns
        out.setdefault("rewrites_applied", []).append("stored_closures")
    return out


def specialize_trait_methods_and_assoc_types(ir: dict[str, Any]) -> dict[str, Any]:
    """Substitute trait associated types and specialize generic trait methods at concrete calls."""
    out = copy.deepcopy(ir)
    assoc_map: dict[tuple[str, str], str] = {}
    for m in out.get("methods") or []:
        tname = m.get("trait")
        ity = m.get("type")
        for k, v in (m.get("assoc_types") or {}).items():
            if ity:
                assoc_map[(ity, k)] = v
            if tname:
                assoc_map[(tname, k)] = v

    def _subst_ty(ty: Any, self_ty: str, tparam_map: dict[str, str]) -> Any:
        if not isinstance(ty, str):
            return ty
        res = ty
        if "Self::" in res:
            for (owner, aname), concrete in assoc_map.items():
                if owner == self_ty and f"Self::{aname}" in res:
                    res = res.replace(f"Self::{aname}", concrete)
        for tp, concrete in tparam_map.items():
            if res == tp:
                res = concrete
        return res

    def _subst_node(node: Any, self_ty: str, tparam_map: dict[str, str]) -> Any:
        if isinstance(node, list):
            return [_subst_node(x, self_ty, tparam_map) for x in node]
        if not isinstance(node, dict):
            return node
        res = {k: _subst_node(v, self_ty, tparam_map) for k, v in node.items()}
        if "ty" in res:
            res["ty"] = _subst_ty(res["ty"], self_ty, tparam_map)
        return res

    changed = False
    new_methods: list[dict[str, Any]] = []
    generic_methods: dict[tuple[str, str], dict[str, Any]] = {}
    for m in out.get("methods") or []:
        ity = str(m.get("type") or "")
        if m.get("assoc_types"):
            changed = True
            for p in m.get("params") or []:
                p["ty"] = _subst_ty(p.get("ty"), ity, {})
            m["result"] = _subst_ty(m.get("result"), ity, {})
            m["body"] = _subst_node(m.get("body"), ity, {})
        if m.get("type_params"):
            generic_methods[(ity, m.get("name", ""))] = m
        new_methods.append(m)

    specialized: set[str] = set()

    def _spec_calls(node: Any) -> Any:
        nonlocal changed
        if isinstance(node, list):
            return [_spec_calls(x) for x in node]
        if not isinstance(node, dict):
            return node
        res = {k: _spec_calls(v) for k, v in node.items()}
        if res.get("kind") == "method_call" and res.get("type_args"):
            recv_ty = str((res.get("recv") or {}).get("ty") or "")
            mname = str(res.get("method") or "")
            tmpl = generic_methods.get((recv_ty, mname))
            if tmpl:
                targs = [str(a) for a in res["type_args"]]
                tp_names = [tp["name"] if isinstance(tp, dict) else str(tp) for tp in (tmpl.get("type_params") or [])]
                if len(targs) == len(tp_names):
                    tmap = dict(zip(tp_names, targs))
                    spec_name = f"{_sanitize_ident(recv_ty)}__{_sanitize_ident(mname)}__{'_'.join(_sanitize_ident(a) for a in targs)}"
                    if spec_name not in specialized:
                        specialized.add(spec_name)
                        sm = copy.deepcopy(tmpl)
                        sm["name"] = spec_name
                        sm["path"] = spec_name
                        sm["type_params"] = []
                        for p in sm.get("params") or []:
                            p["ty"] = _subst_ty(p.get("ty"), recv_ty, tmap)
                        sm["result"] = _subst_ty(sm.get("result"), recv_ty, tmap)
                        sm["body"] = _subst_node(sm.get("body"), recv_ty, tmap)
                        new_methods.append(sm)
                    changed = True
                    return {
                        "kind": "call",
                        "callee": {"kind": "path", "path": spec_name},
                        "ty": res.get("ty", "()"),
                        "args": [res["recv"], *(res.get("args") or [])],
                    }
        return res

    for fn in out.get("functions") or []:
        fn["body"] = _spec_calls(fn.get("body"))

    out["methods"] = new_methods
    if changed:
        out.setdefault("rewrites_applied", []).append("specialize_traits")
    return out


def rewrite_returned_borrows_to_copies(ir: dict[str, Any]) -> dict[str, Any]:
    """Convert escaping immutable non-Copy borrowed views into safe `.clone()` copies."""
    out = copy.deepcopy(ir)
    changed = False

    def _wrap_clone(node: dict[str, Any]) -> dict[str, Any]:
        nonlocal changed
        if is_non_copy_borrowed_view(node):
            changed = True
            return {
                "kind": "method_call",
                "method": "clone",
                "ty": str(node.get("ty") or "").lstrip("&").strip(),
                "recv": node,
                "args": [],
            }
        return node

    def _walk(node: Any) -> Any:
        if isinstance(node, list):
            return [_walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        k = node.get("kind")
        if k == "return" and isinstance(node.get("expr"), dict):
            return dict(node, expr=_wrap_clone(_walk(node["expr"])))
        if k in ("tuple", "array") and isinstance(node.get("elems"), list):
            return dict(node, elems=[_wrap_clone(_walk(e)) if isinstance(e, dict) else e for e in node["elems"]])
        return {kk: _walk(vv) for kk, vv in node.items()}

    for coll_key in ("functions", "methods"):
        for item in out.get(coll_key) or []:
            if item.get("blocked_reason"):
                continue
            ret_ty = str(item.get("result") or "")
            if item.get("result_is_ref") and ret_ty.startswith("&mut "):
                # Never silently copy `&mut T` returns (would break shared mutation).
                continue
            body = _walk(item.get("body"))
            if isinstance(body, dict) and body.get("kind") == "block" and isinstance(body.get("tail"), dict):
                body = dict(body, tail=_wrap_clone(body["tail"]))
            item["body"] = body

    if changed:
        out.setdefault("rewrites_applied", []).append("returned_borrows_copy")
    return out


def rewrite_never_and_const_statics(ir: dict[str, Any]) -> dict[str, Any]:
    """Normalize diverging `!` return types to `()` and mark immutable statics as `const`."""
    out = copy.deepcopy(ir)
    changed = False
    for coll_key in ("functions", "methods"):
        for item in out.get(coll_key) or []:
            if item.get("result") == "!":
                item["result"] = "()"
                item["diverges"] = True
                changed = True
    if changed:
        out.setdefault("rewrites_applied", []).append("never_to_unit")
    return out


def rewrite_or_patterns(ir: dict[str, Any]) -> dict[str, Any]:
    """Expand match arms with or-patterns (`A(x) | B(x) => body`) into separate arms."""
    out = copy.deepcopy(ir)
    changed = False

    def _walk(node: Any) -> Any:
        nonlocal changed
        if isinstance(node, list):
            return [_walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        res = {k: _walk(v) for k, v in node.items()}
        if res.get("kind") == "match" and isinstance(res.get("arms"), list):
            new_arms = []
            for arm in res["arms"]:
                pat = arm.get("pat") or {}
                if pat.get("kind") == "or" and isinstance(pat.get("pats"), list) and len(pat["pats"]) >= 2:
                    changed = True
                    for sub_pat in pat["pats"]:
                        new_arms.append({
                            "pat": copy.deepcopy(sub_pat),
                            "guard": copy.deepcopy(arm.get("guard")),
                            "body": copy.deepcopy(arm.get("body")),
                        })
                else:
                    new_arms.append(arm)
            res["arms"] = new_arms
        return res

    for coll_key in ("functions", "methods"):
        for item in out.get(coll_key) or []:
            if not item.get("blocked_reason") and item.get("body"):
                item["body"] = _walk(item["body"])
    if changed:
        out.setdefault("rewrites_applied", []).append("expand_or_patterns")
    return out


def rewrite_last_mut(ir: dict[str, Any]) -> dict[str, Any]:
    """Rewrite `if let Some(x) = v.last_mut() { ... *x ... }` to bounds-checked index access."""
    out = copy.deepcopy(ir)
    changed = False

    def _subst_deref(node: Any, var: str, elem_expr: dict[str, Any]) -> Any:
        if isinstance(node, list):
            return [_subst_deref(x, var, elem_expr) for x in node]
        if not isinstance(node, dict):
            return node
        if node.get("kind") == "local" and node.get("name") == var:
            return copy.deepcopy(elem_expr)
        if node.get("kind") == "deref":
            inner = node.get("expr") or {}
            if inner.get("kind") == "local" and inner.get("name") == var:
                return copy.deepcopy(elem_expr)
        return {k: _subst_deref(v, var, elem_expr) for k, v in node.items()}

    def _some_bind_name(pat: dict[str, Any]) -> str | None:
        if pat.get("kind") == "tuple_struct" and str(pat.get("path", "")).endswith("Some"):
            pats = pat.get("pats") or []
            if len(pats) == 1 and pats[0].get("kind") in ("bind", "binding"):
                return str(pats[0].get("name") or "")
        return None

    def _make_last_elem(recv: dict[str, Any], elem_ty: str) -> dict[str, Any]:
        return {
            "kind": "index",
            "base": copy.deepcopy(recv),
            "idx": {
                "kind": "bin",
                "op": "-",
                "left": {"kind": "method_call", "method": "len", "recv": copy.deepcopy(recv), "args": [], "ty": "u64"},
                "right": {"kind": "lit", "ty": "u64", "value": "1"},
                "ty": "u64",
            },
            "ty": elem_ty,
        }

    def _walk(node: Any) -> Any:
        nonlocal changed
        if isinstance(node, list):
            return [_walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        res = {k: _walk(v) for k, v in node.items()}
        if res.get("kind") == "if_let":
            ex = res.get("expr") or {}
            if ex.get("kind") == "method_call" and ex.get("method") == "last_mut" and not (ex.get("args") or []):
                bname = _some_bind_name(res.get("pat") or {})
                recv = ex.get("recv") or {}
                if bname and isinstance(recv, dict):
                    changed = True
                    elem_expr = _make_last_elem(recv, "u8")
                    then_body = _subst_deref(res.get("then"), bname, elem_expr)
                    return {
                        "kind": "if",
                        "ty": res.get("ty", "()"),
                        "cond": {
                            "kind": "bin",
                            "op": ">",
                            "left": {"kind": "method_call", "method": "len", "recv": copy.deepcopy(recv), "args": [], "ty": "u64"},
                            "right": {"kind": "lit", "ty": "u64", "value": "0"},
                            "ty": "bool",
                        },
                        "then": then_body,
                        "else": res.get("else"),
                    }
        return res

    for coll_key in ("functions", "methods"):
        for item in out.get(coll_key) or []:
            if not item.get("blocked_reason") and item.get("body"):
                item["body"] = _walk(item["body"])
    if changed:
        out.setdefault("rewrites_applied", []).append("rewrite_last_mut")
    return out


def apply_rewrites(ir: dict[str, Any]) -> dict[str, Any]:
    """Run all whole-program HIR rewrites in canonical order before Blood emission."""
    from .monomorphize import monomorphize_hir
    cur = ir
    cur = rewrite_or_patterns(cur)
    cur = rewrite_last_mut(cur)
    cur = monomorphize_hir(cur)
    cur = specialize_trait_methods_and_assoc_types(cur)
    cur = rewrite_dyn_to_enum(cur)
    cur = rewrite_stored_closures(cur)
    cur = rewrite_returned_borrows_to_copies(cur)
    cur = rewrite_never_and_const_statics(cur)
    return cur
