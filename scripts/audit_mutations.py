#!/usr/bin/env python3
"""Stage 1 audit: re-verify every verified function and mutation-test the harness.

For each verified function in rewind and Spine:
1. Capture the exact generated Blood code, signature, and oracle cases.
2. Re-verify the unmodified Blood code in --network=none Docker (must PASS).
3. Generate semantic mutants of the Blood code and verify each mutant in
   --network=none Docker using _verify_blood_package:
   - "killed": blood check succeeded, blood test failed (harness caught the bug!)
   - "compile_err": blood check failed (mutant didn't compile; not counted as killed)
   - "survived": blood check AND blood test PASSED (HARNESS WEAKNESS!)
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from transfusion.core import atomic, mkdir
import transfusion.crate_port as cp
from transfusion.port import DEFAULT_SANDBOX_IMAGE, PortCase, _verify_blood_package


def _find_fn_body_span(code: str, fn_name: str) -> tuple[int, int, str, str] | None:
    """Find (open_brace_idx, close_brace_idx, ret_type, full_header) for a Blood fn/method.

    Note: Blood converter emits methods as flat `pub fn Type.method(...) -> T { ... }`.
    """
    candidates = [fn_name]
    if "." in fn_name:
        candidates.append(fn_name.split(".")[-1])
    for name in candidates:
        pat = rf"\b(?:pub\s+)?fn\s+{re.escape(name)}(?:<[^>]*>)?\s*\([^)]*\)\s*(?:->\s*([^\{{]+?))?\s*\{{"
        fn_m = re.search(pat, code)
        if fn_m:
            ob = fn_m.end() - 1
            d = 0
            j = ob
            while j < len(code):
                if code[j] == "{":
                    d += 1
                elif code[j] == "}":
                    d -= 1
                    if d == 0:
                        return ob, j, (fn_m.group(1) or "()").strip(), fn_m.group(0)
                j += 1
    return None


def _alt_constant_for_case(expected: object, ty: str, code: str) -> str | None:
    """Return a valid Blood expression different from expected for type ty."""
    if isinstance(expected, dict):
        if "__option__" in expected:
            if expected["__option__"] == "None":
                # Can't easily know arbitrary inner value, skip or try default
                inner = expected.get("ty")
                return None
            return ".None"
        if "__struct__" in expected:
            return None
        if "__enum__" in expected:
            return None
        if "__vec__" in expected:
            return None
        if "__tuple__" in expected:
            return None
        return None
    if ty == "bool":
        return "false" if expected else "true"
    if ty in ("i8", "i16", "i32", "i64", "isize"):
        bty = "i64" if ty == "isize" else ty
        val = 1 if expected == 0 else 0
        return f"{val}{bty}"
    if ty in ("u8", "u16", "u32", "u64", "usize"):
        bty = "u64" if ty == "usize" else ty
        val = 1 if expected == 0 else 0
        return f"{val}{bty}"
    if ty in ("str", "String", "&str"):
        return '"__mutated__"' if expected != "__mutated__" else '"__other__"'
    if ty == "f64":
        return "1.25f64" if expected != 1.25 else "2.5f64"
    return None


def generate_mutants(code: str, symbol: str, params: list[str], result_ty: str, cases: list[PortCase]) -> list[tuple[str, str]]:
    """Return list of (mutation_kind, mutated_blood_code)."""
    span = _find_fn_body_span(code, symbol)
    if span is None:
        return []
    ob, cb, ret_ty, _hdr = span
    body = code[ob + 1:cb]
    mutants: list[tuple[str, str]] = []

    def _wrap(new_body: str) -> str:
        return code[:ob + 1] + new_body + code[cb:]

    # 1. Flip first bool literal inside body
    bm = re.search(r"\b(true|false)\b", body)
    if bm:
        repl = "false" if bm.group(1) == "true" else "true"
        mutants.append(("flip_bool", _wrap(body[:bm.start()] + repl + body[bm.end():])))

    # 2. Swap first == / !=
    em = re.search(r"(==|!=)", body)
    if em:
        repl = "!=" if em.group(1) == "==" else "=="
        mutants.append(("swap_eq", _wrap(body[:em.start()] + repl + body[em.end():])))

    # Strip dead constant-shift guard lines (`if _sh < 0i32 || _sh >= 32i32 ...`) when searching for relational/literal mutants
    def _is_in_dead_shift_guard(pos: int) -> bool:
        line_start = body.rfind("\n", 0, pos) + 1
        line_end = body.find("\n", pos)
        if line_end == -1:
            line_end = len(body)
        return "if _sh < 0" in body[line_start:line_end]

    # 3. Swap first < / <= / > / >= (avoid ->, =>, and constant _sh guard)
    for om in re.finditer(r"(?<![-<=!>])(<=|>=|<|>)(?![=>])", body):
        if _is_in_dead_shift_guard(om.start()):
            continue
        swap_map = {"<": "<=", "<=": "<", ">": ">=", ">=": ">"}
        repl = swap_map[om.group(1)]
        mutants.append(("swap_ord", _wrap(body[:om.start()] + repl + body[om.end():])))
        break

    # 4. Perturb first integer literal (avoid constant _sh guard bound)
    for im in re.finditer(r"\b(\d+)(i8|i16|i32|i64|u8|u16|u32|u64)\b", body):
        if _is_in_dead_shift_guard(im.start()):
            continue
        n = int(im.group(1))
        suf = im.group(2)
        new_n = 1 if n == 0 else n - 1
        mutants.append(("perturb_int", _wrap(body[:im.start()] + f"{new_n}{suf}" + body[im.end():])))
        break

    # 5. Swap first string literal
    sm = re.search(r'"([^"\\]*)"', body)
    if sm:
        orig_s = sm.group(1)
        new_s = orig_s + "X"
        mutants.append(("perturb_str", _wrap(body[:sm.start()] + f'"{new_s}"' + body[sm.end():])))

    # 6. Swap first + <-> - (avoid -> and negative literal)
    am = re.search(r"(\s)(\+|-)(\s)", body)
    if am:
        repl = "-" if am.group(2) == "+" else "+"
        mutants.append(("swap_arith", _wrap(body[:am.start()] + am.group(1) + repl + am.group(3) + body[am.end():])))

    # 7. Fallback body mutation: constant return override or drop body for &mut
    if cases:
        c0 = cases[0]
        exp0 = c0.expected["__ret__"] if isinstance(c0.expected, dict) and "__ret__" in c0.expected else c0.expected
        alt = _alt_constant_for_case(exp0, result_ty, code)
        if alt is not None:
            mutants.append(("const_override", _wrap(f" {alt} ")))
        elif result_ty == "()" and body.strip() and body.strip() != "()":
            mutants.append(("noop_mut", _wrap(" () ")))
        elif isinstance(exp0, dict) and "__option__" in exp0 and exp0["__option__"] == "Some":
            mutants.append(("force_none", _wrap(" .None ")))
        elif isinstance(exp0, dict) and "__struct__" in exp0:
            # Mutate first assignment/field expr inside struct literal
            # Try changing first field expr in body using parameter or flipping bool/int
            if "me.0" in body or "self.0" in body:
                mutants.append(("drop_mut_body", _wrap(" me ")))
        elif isinstance(exp0, dict) and "__enum__" in exp0:
            # Swap two match arms if present
            arms = list(re.finditer(r"=>\s*([^,\n}]+)", body))
            if len(arms) >= 2 and arms[0].group(1).strip() != arms[1].group(1).strip():
                a0, a1 = arms[0], arms[1]
                new_body = body[:a0.start(1)] + a1.group(1) + body[a0.end(1):a1.start(1)] + a0.group(1) + body[a1.end(1):]
                mutants.append(("swap_arms", _wrap(new_body)))
            else:
                # Pick a different variant of the same enum from the code
                ename = exp0["__enum__"]
                em2 = re.search(rf"\benum\s+{re.escape(ename)}\s*\{{([^}}]+)\}}", code)
                if em2:
                    vnames = re.findall(r"^\s*([A-Z]\w*)\s*,?\s*$", em2.group(1), re.M)
                    diff = [v for v in vnames if v != exp0["variant"]]
                    if diff:
                        mutants.append(("wrong_variant", _wrap(f" {ename}.{diff[0]} ")))

    # Special guarantee for struct-returning identity/constructor fns like `zero`, `empty`, `initial`, `new`, `value`
    if not mutants and result_ty != "()":
        # Flip any bitwise op | <-> &, ^ <-> |
        bw = re.search(r"(\s)(\||&|\^)(\s)", body)
        if bw:
            rep = "&" if bw.group(2) == "|" else "|"
            mutants.append(("swap_bitwise", _wrap(body[:bw.start()] + bw.group(1) + rep + bw.group(3) + body[bw.end():])))
        # Swap match arms
        arms = list(re.finditer(r"=>\s*([^,\n}]+)", body))
        if len(arms) >= 2:
            for k in range(1, len(arms)):
                if arms[0].group(1).strip() != arms[k].group(1).strip():
                    a0, ak = arms[0], arms[k]
                    new_body = body[:a0.start(1)] + ak.group(1) + body[a0.end(1):ak.start(1)] + a0.group(1) + body[ak.end(1):]
                    mutants.append(("swap_arms", _wrap(new_body)))
                    break
        # Mutate first return expr of a struct/array constructor
        arr_m = re.search(r"\[([^\]]+)\]", body)
        if arr_m and not mutants:
            first = arr_m.group(1).split(",")[0].strip()
            if re.fullmatch(r"\d+(?:u8|i8|u16|i16|u32|i32|u64|i64)", first):
                suf = re.search(r"[ui]\d+", first).group(0)
                val = int(first[:-len(suf)])
                rep = f"{1 if val == 0 else 0}{suf}"
                new_inner = rep + arr_m.group(1)[len(first):]
                mutants.append(("perturb_arr", _wrap(body[:arr_m.start(1)] + new_inner + body[arr_m.end(1):])))
        # Mutate `Struct { field: expr }` by flipping/overriding first mutable field expression
        st_m_iter = list(re.finditer(r"(\w+)\s*:\s*([^,}]+)", body))
        if not mutants and st_m_iter and re.search(r"\b[A-Z]\w*\s*\{", body):
            st_def_m = re.search(rf"\bstruct\s+{re.escape(result_ty)}\s*\{{([^}}]+)\}}", code)
            for fm in st_m_iter:
                fname = fm.group(1)
                fexpr = fm.group(2).strip()
                fty = ""
                if st_def_m:
                    ftm = re.search(rf"\b{re.escape(fname)}\s*:\s*([^\n,}}]+)", st_def_m.group(1))
                    if ftm:
                        fty = ftm.group(1).strip()
                if fty in ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"):
                    mutants.append(("xor_field", _wrap(body[:fm.start(2)] + f"({fexpr} ^ 1{fty})" + body[fm.end(2):])))
                    break
                elif fty == "Option<u64>":
                    mutants.append(("flip_opt_field", _wrap(body[:fm.start(2)] + ".Some(1u64)" + body[fm.end(2):])))
                    break
                elif fty.startswith("[u8;"):
                    nm = re.search(r"\[u8;\s*(\d+)\]", fty)
                    n = int(nm.group(1)) if nm else 20
                    zeros = "[" + ", ".join(["0u8"] * n) + "]"
                    mutants.append(("wrong_bytes_field", _wrap(body[:fm.start(2)] + zeros + body[fm.end(2):])))
                    break
        # Mutate slice/array getter returning `[u8; N]` or `&[u8]`
        if not mutants and result_ty in ("[u8; 20]", "[u8; 32]", "&[u8]", "[u8]"):
            if "me.f0" in body or "me.0" in body:
                mutants.append(("wrong_slice_ret", _wrap(" [0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8] " if "20" in result_ty else " [0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8] ")))
        # Mutate identity scalar expr
        if not mutants and "{" not in body and result_ty in ("u64", "i64", "u32", "i32", "u16", "i16", "u8", "i8"):
            mutants.append(("inc_ret", _wrap(f" ({body.strip()}) + 1{result_ty} ")))
        # Mutate 1-line delegating constructor wrapper (e.g., `Adler32.default()`, `SeaHasher.default()`)
        if not mutants and cases and isinstance(cases[0].expected, dict) and "__struct__" in cases[0].expected:
            sname = cases[0].expected["__struct__"]
            fdict = cases[0].expected["fields"]
            if fdict:
                first_k = next(iter(fdict))
                fval, fty = fdict[first_k]
                lit_parts = []
                for k, (v, t) in fdict.items():
                    if k == first_k and t in ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"):
                        alt_v = 1 if int(v) == 0 else 0
                        lit_parts.append(f"{k}: {alt_v}{t}")
                    elif k == first_k and isinstance(v, dict) and "__tuple__" in v:
                        te = []
                        for ti, (tv, tt) in enumerate(v["__tuple__"]):
                            if ti == 0 and tt in ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"):
                                te.append(f"{1 if int(tv) == 0 else 0}{tt}")
                            else:
                                te.append(f"{int(tv)}{tt}")
                        lit_parts.append(f"{k}: ({', '.join(te)})")
                    elif t in ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64"):
                        lit_parts.append(f"{k}: {int(v)}{t}")
                    elif isinstance(v, dict) and "__tuple__" in v:
                        te = [f"{int(tv)}{tt}" for tv, tt in v["__tuple__"]]
                        lit_parts.append(f"{k}: ({', '.join(te)})")
                if len(lit_parts) == len(fdict):
                    mutants.append(("wrong_ctor_ret", _wrap(f" {sname} {{ {', '.join(lit_parts)} }} ")))

    # Deduplicate while preserving order
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for mk, mc in mutants:
        if mc != code and mc not in seen:
            seen.add(mc)
            out.append((mk, mc))
    return out


def main() -> int:
    captured: list[dict] = []
    orig_read = cp._read_json_cache
    orig_verify = cp._verify_blood_package

    def patched_read(path: Path, expected_key: str):
        # Skip eval/eval_code/blood cache so _verify_blood_package captures every verified fn, while keeping oracle cache!
        if path.parent.name in ("eval", "eval_code", "blood"):
            return None
        return orig_read(path, expected_key)

    def patched_verify(pkg_dir: Path, symbol: str, param_types: list[str], result_type: str, cases: list[PortCase], **kwargs):
        ok, diag = orig_verify(pkg_dir, symbol, param_types, result_type, cases, **kwargs)
        if ok:
            blood_file = pkg_dir / "port.blood"
            captured.append({
                "symbol": symbol,
                "params": param_types,
                "result": result_type,
                "mut_ref_params": kwargs.get("mut_ref_params"),
                "moved_params": kwargs.get("moved_params"),
                "cases": cases,
                "blood_code": blood_file.read_text(encoding="utf-8") if blood_file.is_file() else "",
            })
        return ok, diag

    targets = [
        ("Neutron-0/rewind", ROOT.parent / "rewind"),
        ("Spine/git-alternative", ROOT.parent.parent / "Spine" / "git-alternative"),
        ("adler2 2.0.1", Path.home() / ".cache" / "transfusion" / "second-test-set" / "adler2-2.0.1"),
        ("fnv 1.0.7", Path.home() / ".cache" / "transfusion" / "second-test-set" / "fnv-1.0.7"),
        ("strsim 0.11.1", Path.home() / ".cache" / "transfusion" / "second-test-set" / "strsim-0.11.1"),
        ("fastrand 2.3.0", Path.home() / ".cache" / "transfusion" / "held-out-set" / "fastrand-2.3.0"),
        ("seahash 4.1.0", Path.home() / ".cache" / "transfusion" / "held-out-set-r27" / "seahash-4.1.0"),
    ]
    eval_cache = cp.default_eval_cache_dir()
    vendor_cache = cp.default_vendor_cache_dir()
    snap_path = ROOT / ".cache" / "stage1_verified_all_snapshot.json"

    freshly_captured = not (snap_path.is_file() and "--recapture" not in sys.argv)
    if not freshly_captured:
        print(f"Step 1: Loading snapshot {snap_path}...", flush=True)
        raw = json.loads(snap_path.read_text(encoding="utf-8"))
        for item in raw:
            item["cases"] = [PortCase(args=c["args"], expected=c["expected"]) for c in item["cases"]]
            captured.append(item)
    else:
        print("Step 1: Capturing verified functions and oracle cases across ALL sets...", flush=True)
        with patch.object(cp, "_read_json_cache", side_effect=patched_read), \
             patch.object(cp, "_verify_blood_package", side_effect=patched_verify):
            for label, cpath in targets:
                if not cpath.is_dir():
                    print(f"  [SKIP missing] {label}: {cpath}", flush=True)
                    continue
                for croot in cp.find_cargo_roots(cpath.resolve()):
                    sub = label if croot == cpath.resolve() else f"{label}/{croot.relative_to(cpath.resolve()).as_posix()}"
                    res = cp.evaluate_cargo_root(
                        sub, croot,
                        vendor_cache_dir=vendor_cache,
                        eval_cache_dir=eval_cache,
                        use_cache=True,
                    )
                    print(f"  {sub}: {res['verified']}/{res['total']} verified", flush=True)
        snap_path.parent.mkdir(parents=True, exist_ok=True)
        snap_path.write_text(
            json.dumps(
                [
                    {
                        **item,
                        "cases": [{"args": c.args, "expected": c.expected} for c in item["cases"]],
                    }
                    for item in captured
                ],
                indent=2,
            ),
            encoding="utf-8",
        )

    print(f"Captured {len(captured)} verified functions.", flush=True)

    results = []
    total_mutants = 0
    total_killed = 0
    total_compile_err = 0
    total_survived = 0
    baseline_failed = 0
    no_mutant_fns = []

    # Run mutations in parallel across 4 threads for fast feedback
    from concurrent.futures import ThreadPoolExecutor

    def _audit_one(item_tuple: tuple[int, dict]) -> dict:
        idx, item = item_tuple
        sym = item["symbol"]
        code = item["blood_code"]
        params = item["params"]
        res_ty = item["result"]
        cases = item["cases"]
        mut_ref = item["mut_ref_params"]
        moved_params = item.get("moved_params")

        with TemporaryDirectory(prefix=f"tf-mut-{idx}-") as tmp:
            tmp_root = Path(tmp)
            base_dir = tmp_root / "base"
            mkdir(base_dir)
            atomic(base_dir / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
            atomic(base_dir / "port.blood", code.encode("utf-8"))
            if freshly_captured:
                base_ok, base_diag = True, ""
            else:
                base_ok, base_diag = orig_verify(
                    base_dir, sym, params, res_ty, cases,
                    image=DEFAULT_SANDBOX_IMAGE, mut_ref_params=mut_ref, moved_params=moved_params,
                )
            muts = generate_mutants(code, sym, params, res_ty, cases)
            fn_mut_results = []
            for m_idx, (mk, mcode) in enumerate(muts[:4]):
                mdir = tmp_root / f"mut_{m_idx}"
                mkdir(mdir)
                atomic(mdir / "package.blood", b'Package {\n    name: "port"\n    version: "0.1.0"\n}\n')
                atomic(mdir / "port.blood", mcode.encode("utf-8"))
                mok, mdiag = orig_verify(
                    mdir, sym, params, res_ty, cases,
                    image=DEFAULT_SANDBOX_IMAGE, mut_ref_params=mut_ref, moved_params=moved_params,
                )
                if mok:
                    status = "survived"
                elif "rejected" in mdiag or "syntax_error" in mdiag or "type_mismatch" in mdiag or "unbound_name" in mdiag:
                    status = "compile_err"
                else:
                    status = "killed"
                fn_mut_results.append({"kind": mk, "status": status, "diag_head": "" if mok else mdiag[:120]})
            return {"idx": idx, "symbol": sym, "base_ok": base_ok, "base_diag": base_diag[:120], "cases": len(cases), "mutants": fn_mut_results}

    with ThreadPoolExecutor(max_workers=4) as pool:
        for r in pool.map(_audit_one, list(enumerate(captured))):
            if not r["base_ok"]:
                baseline_failed += 1
                print(f"  [BASE FAIL] {r['symbol']}: {r['base_diag']}", flush=True)
            if not r["mutants"]:
                no_mutant_fns.append(r["symbol"])
            for mr in r["mutants"]:
                total_mutants += 1
                if mr["status"] == "survived":
                    total_survived += 1
                    print(f"  [SURVIVED!] {r['symbol']} :: {mr['kind']}", flush=True)
                elif mr["status"] == "compile_err":
                    total_compile_err += 1
                else:
                    total_killed += 1
            statuses = ",".join(f"{mr['kind']}={mr['status']}" for mr in r["mutants"])
            print(f"[{r['idx']+1:2d}/{len(captured)}] {r['symbol']} ({r['cases']} cases, base={'OK' if r['base_ok'] else 'FAIL'}): {statuses}", flush=True)
            results.append({"symbol": r["symbol"], "base_ok": r["base_ok"], "cases": r["cases"], "mutants": r["mutants"]})

    report = {
        "verified_captured": len(captured),
        "baseline_failed": baseline_failed,
        "total_mutants": total_mutants,
        "killed": total_killed,
        "compile_err": total_compile_err,
        "survived": total_survived,
        "no_mutant_fns": no_mutant_fns,
        "results": results,
    }
    out_path = ROOT / "docs" / "reports" / "stage1_mutation_audit.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"\nSUMMARY: captured={len(captured)} base_fail={baseline_failed} "
        f"mutants={total_mutants} killed={total_killed} compile_err={total_compile_err} "
        f"survived={total_survived} no_mutant_fns={len(no_mutant_fns)}",
        flush=True,
    )
    if no_mutant_fns:
        print("NO MUTANT GENERATED FOR:", no_mutant_fns, flush=True)
    return 1 if (baseline_failed > 0 or total_survived > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
