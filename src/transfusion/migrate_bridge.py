"""C ABI bridge planning & wrapper generation for `transfusion migrate`.

Backward-compatible scalar/slice interface:
- `SCALAR_MAP`, `UNIT_TYPES`
- `parse_rust_params(params_str)` -> list of (name, rust_type) or None
- `c_abi_param_info(rust_ty)` -> param ABI descriptor dict or None
- `c_abi_ret_info(rust_ty)` -> return ABI descriptor dict or None
- `blood_sig_matches(blood_code, fn_name, expected_params)` -> (blood_fn, param_types, ret_type) or None
- `build_export_wrapper(...)` -> Blood `@export` wrapper source or None
- `build_rust_extern_decl(...)` -> Rust `extern "C"` declaration line
- `build_rust_call_body(...)` -> Rust call-site wrapper body checking `tfb_last_trap_code()`

Extended deterministic serialization + copy-back interface:
- `StructField`, `EnumVariant`, `AbiTypeDescriptor`, `SerializedBridgeSpec`
- `is_shared_ref_blocked(rust_ty, registry=None, *, self_ty=None)` -> (blocked, reason)
- `parse_rust_type(rust_ty, registry=None, *, self_ty=None, allow_mut_ref=True)` -> AbiTypeDescriptor or None
- `build_serialized_bridge_spec(sym, blood_fn, params_str, ret_ty, *, registry=None, self_ty=None)` -> SerializedBridgeSpec or None
- `build_rust_codec_helpers(types, *, registry=None)` -> pure deterministic Rust codec source
- `build_blood_codec_helpers(types, *, registry=None)` -> pure deterministic Blood codec source
- `build_mut_copyback_wrapper(spec)` -> dict with `blood_wrapper`, `rust_extern`, `rust_body`
- `explain_bridge_rejection(params_str, ret_ty, *, registry=None, self_ty=None)` -> reason string or None

Wire format (little-endian, deterministic, zero external dependencies):
- `()` : 0 bytes
- `i8`/`u8` : 1 byte
- `i16`/`u16` : 2 bytes LE
- `i32`/`u32`/`f32`/`char` : 4 bytes LE
- `i64`/`u64`/`isize`/`usize`/`f64` : 8 bytes LE (`isize`/`usize` widened to `i64`/`u64`)
- `bool` : 1 byte (`0` or `1`)
- `String`/`&str` : `u32` LE byte length + UTF-8 bytes
- `&[u8]` : `u32` LE byte length + raw bytes
- `Vec<T>` : `u32` LE element count + encoded elements in order
- `Option<T>` : `u8` tag (`0` = None, `1` = Some) + encoded payload
- `Result<T, E>` : `u8` tag (`0` = Ok, `1` = Err) + encoded payload
- `struct` : fields encoded sequentially in declared order
- `enum` : `u32` LE variant index + variant payload fields in declared order
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

# Safe C ABI scalar types (Rust name -> (Blood type, C/Rust extern type)).
SCALAR_MAP: dict[str, tuple[str, str]] = {
    "i8": ("i8", "i8"),
    "i16": ("i16", "i16"),
    "i32": ("i32", "i32"),
    "i64": ("i64", "i64"),
    "isize": ("i64", "i64"),
    "u8": ("u8", "u8"),
    "u16": ("u16", "u16"),
    "u32": ("u32", "u32"),
    "u64": ("u64", "u64"),
    "usize": ("u64", "u64"),
    "f32": ("f32", "f32"),
    "f64": ("f64", "f64"),
    "bool": ("u8", "u8"),
    "char": ("u32", "u32"),
}

UNIT_TYPES = {"()", ""}

_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_LIFETIME_RE = re.compile(r"'[a-zA-Z_][a-zA-Z0-9_]*")
_STD_TYPE_ALIASES: dict[str, str] = {
    "std::string::String": "String",
    "alloc::string::String": "String",
    "std::vec::Vec": "Vec",
    "alloc::vec::Vec": "Vec",
    "std::option::Option": "Option",
    "core::option::Option": "Option",
    "std::result::Result": "Result",
    "core::result::Result": "Result",
}


# ---------------------------------------------------------------------------
# Backward-compatible API (used directly by migrate.py)
# ---------------------------------------------------------------------------


def parse_rust_params(params_str: str) -> list[tuple[str, str]] | None:
    """Parse simple `name: Type, ...` parameter list (rejects self, generics, patterns)."""
    s = params_str.strip()
    if not s:
        return []
    out: list[tuple[str, str]] = []
    for part in _split_top_level(s, ","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part or "self" in part.split(":", 1)[0].split():
            return None
        name, ty = part.split(":", 1)
        name = name.strip()
        if name.startswith("mut "):
            name = name[4:].strip()
        if not _IDENT_RE.match(name):
            return None
        ty = re.sub(r"\s+", " ", ty.strip())
        out.append((name, ty))
    return out


def c_abi_param_info(rust_ty: str) -> dict[str, str] | None:
    """Map a Rust parameter type to C ABI bridge info, or None if not safe."""
    t = re.sub(r"\s+", " ", rust_ty.strip())
    if t in SCALAR_MAP:
        b_ty, c_ty = SCALAR_MAP[t]
        return {"kind": "scalar", "rust_ty": t, "blood_ty": b_ty, "c_ty": c_ty}
    if t in ("&str", "&'static str"):
        return {"kind": "str", "rust_ty": t, "blood_ty": "[u8]", "c_ty": "*const u8, usize"}
    if t in ("&[u8]", "&'static [u8]"):
        return {"kind": "bytes", "rust_ty": t, "blood_ty": "[u8]", "c_ty": "*const u8, usize"}
    return None


def c_abi_ret_info(rust_ty: str) -> dict[str, str] | None:
    """Map a Rust return type to C ABI bridge info, or None if not safe."""
    t = re.sub(r"\s+", " ", rust_ty.strip())
    if t in UNIT_TYPES:
        return {"kind": "unit", "rust_ty": "()", "blood_ty": "", "c_ty": "()"}
    if t in SCALAR_MAP:
        b_ty, c_ty = SCALAR_MAP[t]
        return {"kind": "scalar", "rust_ty": t, "blood_ty": b_ty, "c_ty": c_ty}
    return None


def blood_sig_matches(blood_code: str, fn_name: str, expected_params: int) -> tuple[str, list[str], str] | None:
    """Find `pub fn [port_][mod__]<fn_name>(...)` in lowered Blood code and confirm no needs/fails."""
    mangled = fn_name.replace("::", "__").replace(".", "__")
    short = fn_name.split("::")[-1].split(".")[-1]
    candidates: list[str] = []
    for base in (mangled, fn_name, short):
        if not base:
            continue
        for c in (f"port_{base}", base):
            if c not in candidates:
                candidates.append(c)

    def _parse_params_and_ret(params_raw: str, ret_raw: str) -> tuple[list[str], str] | None:
        raw_params = [p.strip() for p in _split_top_level(params_raw, ",") if p.strip()]
        if len(raw_params) != expected_params:
            return None
        ptypes: list[str] = []
        for rp in raw_params:
            if ":" not in rp:
                return None
            ptypes.append(rp.split(":", 1)[1].strip())
        return ptypes, (ret_raw or "").strip()

    for candidate_name in candidates:
        pat = re.compile(
            r"(?m)^(?:pub\s+)?fn\s+"
            + re.escape(candidate_name)
            + r"\s*\(([^)]*)\)\s*(?:->\s*([^\s{]+))?\s*([^{]*)\{"
        )
        m = pat.search(blood_code)
        if not m:
            continue
        tail = m.group(3) or ""
        if "needs" in tail or "fails" in tail:
            return None
        parsed = _parse_params_and_ret(m.group(1), m.group(2) or "")
        if parsed is None:
            continue
        ptypes, ret_ty = parsed
        return candidate_name, ptypes, ret_ty

    # Fallback: match module/type-mangled `port_<prefix>__<short>` when unique.
    if short:
        pat_mangled = re.compile(
            r"(?m)^(?:pub\s+)?fn\s+(port_(?:[A-Za-z0-9_]+__)+"
            + re.escape(short)
            + r")\s*\(([^)]*)\)\s*(?:->\s*([^\s{]+))?\s*([^{]*)\{"
        )
        matches = list(pat_mangled.finditer(blood_code))
        if len(matches) == 1:
            m = matches[0]
            tail = m.group(4) or ""
            if "needs" in tail or "fails" in tail:
                return None
            parsed = _parse_params_and_ret(m.group(2), m.group(3) or "")
            if parsed is not None:
                ptypes, ret_ty = parsed
                return m.group(1), ptypes, ret_ty
    return None


def build_export_wrapper(
    sym: str,
    blood_fn: str,
    params: list[tuple[str, dict[str, str]]],
    blood_ptypes: list[str],
    ret_info: dict[str, str],
    blood_ret: str,
) -> str | None:
    """Emit a Blood `@export` wrapper converting C ABI scalar/slice args cleanly."""
    sig_parts: list[str] = []
    call_args: list[str] = []
    pre_stmts: list[str] = []
    for idx, ((_pname, pinfo), b_orig_ty) in enumerate(zip(params, blood_ptypes)):
        arg_name = f"_p{idx}"
        if pinfo["kind"] == "scalar":
            sig_parts.append(f"{arg_name}: {pinfo['blood_ty']}")
            rt = pinfo["rust_ty"]
            if rt == "bool" and b_orig_ty == "bool":
                call_args.append(f"({arg_name} != 0)")
            elif rt == "char" and b_orig_ty == "char":
                return None
            elif rt in ("isize", "usize"):
                if b_orig_ty in ("i64", "u64", "isize", "usize"):
                    call_args.append(arg_name if b_orig_ty == pinfo["blood_ty"] else f"{arg_name}.to_{b_orig_ty}()")
                else:
                    return None
            elif b_orig_ty == pinfo["blood_ty"]:
                call_args.append(arg_name)
            else:
                return None
        elif pinfo["kind"] == "str":
            sig_parts.append(f"{arg_name}: [u8]")
            if b_orig_ty == "str":
                return None
            elif b_orig_ty == "[u8]":
                call_args.append(arg_name)
            else:
                return None
        elif pinfo["kind"] == "bytes":
            sig_parts.append(f"{arg_name}: [u8]")
            if b_orig_ty == "[u8]":
                call_args.append(arg_name)
            else:
                return None
        else:
            return None

    call_expr = f"{blood_fn}({', '.join(call_args)})"
    if ret_info["kind"] == "unit":
        if blood_ret != "":
            return None
        body = "\n".join(pre_stmts + [f"    {call_expr}"])
        return f'@export("{sym}")\npub fn {sym}({", ".join(sig_parts)}) {{\n{body}\n}}'

    ret_b = ret_info["blood_ty"]
    rt = ret_info["rust_ty"]
    if rt == "bool" and blood_ret == "bool":
        ret_expr = f"if {call_expr} {{ 1u8 }} else {{ 0u8 }}"
    elif rt == "char":
        return None
    elif rt in ("isize", "usize") and blood_ret in ("i64", "u64", "isize", "usize"):
        ret_expr = call_expr if blood_ret == ret_b else f"({call_expr}).to_{ret_b}()"
    elif blood_ret == ret_b:
        ret_expr = call_expr
    else:
        return None

    body = "\n".join(pre_stmts + [f"    return {ret_expr}"])
    return f'@export("{sym}")\npub fn {sym}({", ".join(sig_parts)}) -> {ret_b} {{\n{body}\n}}'


def build_rust_extern_decl(sym: str, params: list[tuple[str, dict[str, str]]], ret_info: dict[str, str]) -> str:
    ps = []
    for idx, (_pname, pinfo) in enumerate(params):
        if pinfo["kind"] == "scalar":
            ps.append(f"_p{idx}: {pinfo['c_ty']}")
        else:
            ps.append(f"_p{idx}_ptr: *const u8, _p{idx}_len: usize")
    ret_s = "" if ret_info["kind"] == "unit" else f" -> {ret_info['c_ty']}"
    return f"    fn {sym}({', '.join(ps)}){ret_s};"


def build_rust_call_body(sym: str, params: list[tuple[str, dict[str, str]]], ret_info: dict[str, str]) -> str:
    args = []
    for pname, pinfo in params:
        if pinfo["kind"] == "scalar":
            rt = pinfo["rust_ty"]
            if rt == "bool":
                args.append(f"if {pname} {{ 1u8 }} else {{ 0u8 }}")
            elif rt == "isize":
                args.append(f"{pname} as i64")
            elif rt == "usize":
                args.append(f"{pname} as u64")
            elif rt == "char":
                args.append(f"{pname} as u32")
            else:
                args.append(pname)
        elif pinfo["kind"] in ("str", "bytes"):
            args.append(f"{pname}.as_ptr(), {pname}.len()")
    call = f"{sym}({', '.join(args)})"
    if ret_info["kind"] == "unit":
        conv = "_r"
    else:
        rt = ret_info["rust_ty"]
        if rt == "bool":
            conv = "_r != 0"
        elif rt == "isize":
            conv = "_r as isize"
        elif rt == "usize":
            conv = "_r as usize"
        elif rt == "char":
            conv = 'char::from_u32(_r).expect("invalid char from Blood")'
        else:
            conv = "_r"
    return (
        "{\n"
        "    unsafe {\n"
        f"        let _r = {call};\n"
        "        let _tf_code = tfb_last_trap_code();\n"
        f'        if _tf_code != 0 {{ panic!("blood trap code={{}} in {sym}", _tf_code); }}\n'
        f"        {conv}\n"
        "    }\n"
        "}"
    )


# ---------------------------------------------------------------------------
# Extended deterministic serialization & copy-back types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StructField:
    name: str
    ty: AbiTypeDescriptor


@dataclass(frozen=True)
class EnumVariant:
    name: str
    kind: str  # "unit" | "tuple" | "struct"
    fields: tuple[StructField, ...] = ()
    tuple_tys: tuple[AbiTypeDescriptor, ...] = ()


@dataclass(frozen=True)
class AbiTypeDescriptor:
    kind: str  # unit|scalar|string|str|bytes|vec|option|result|struct|enum|mut_ref
    rust_ty: str
    blood_ty: str
    name: str = ""
    args: tuple[AbiTypeDescriptor, ...] = ()
    fields: tuple[StructField, ...] = ()
    variants: tuple[EnumVariant, ...] = ()
    is_mut: bool = False
    is_ref: bool = False

    @property
    def inner(self) -> AbiTypeDescriptor | None:
        return self.args[0] if self.is_mut and self.args else None

    @property
    def codec_name(self) -> str:
        """Deterministic identifier stem for encode/decode helper functions."""
        base = self.args[0].rust_ty if self.is_mut and self.args else self.rust_ty
        return _sanitize_codec_id(base)

    @property
    def needs_serde(self) -> bool:
        return self.kind not in ("unit", "scalar")


@dataclass(frozen=True)
class SerializedParam:
    name: str
    ty: AbiTypeDescriptor
    is_self: bool = False
    self_mode: str = ""  # "" | "ref" | "mut" | "val"


@dataclass(frozen=True)
class SerializedBridgeSpec:
    sym: str
    blood_fn: str
    params: tuple[SerializedParam, ...]
    ret_ty: AbiTypeDescriptor
    self_ty: str | None = None
    registry: dict[str, Any] = field(default_factory=dict)

    @property
    def mut_params(self) -> tuple[SerializedParam, ...]:
        return tuple(p for p in self.params if p.ty.kind == "mut_ref")

    @property
    def has_copyback(self) -> bool:
        return bool(self.mut_params)

    @property
    def uses_out_buffer(self) -> bool:
        return self.has_copyback or self.ret_ty.kind not in ("unit", "scalar")

    @property
    def all_types(self) -> tuple[AbiTypeDescriptor, ...]:
        out: list[AbiTypeDescriptor] = []
        seen: set[str] = set()

        def _visit(t: AbiTypeDescriptor) -> None:
            if t.kind == "mut_ref" and t.args:
                _visit(t.args[0])
                return
            if t.rust_ty in seen:
                return
            seen.add(t.rust_ty)
            for a in t.args:
                _visit(a)
            for f in t.fields:
                _visit(f.ty)
            for v in t.variants:
                for f in v.fields:
                    _visit(f.ty)
                for tt in v.tuple_tys:
                    _visit(tt)
            out.append(t)

        for p in self.params:
            _visit(p.ty)
        _visit(self.ret_ty)
        return tuple(out)


def _sanitize_codec_id(rust_ty: str) -> str:
    s = rust_ty.strip()
    s = s.replace("&'static ", "ref_").replace("&mut ", "mut_").replace("&", "ref_")
    s = s.replace("::", "_").replace("<", "_of_").replace(">", "")
    s = s.replace(",", "_and_").replace("[", "slice_").replace("]", "")
    s = s.replace("(", "unit").replace(")", "")
    s = re.sub(r"[^a-zA-Z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "unit"


def _normalize_ty(rust_ty: str) -> str:
    t = re.sub(r"\s+", " ", rust_ty.strip())
    # Canonicalize spacing around angle brackets and commas.
    t = re.sub(r"\s*<\s*", "<", t)
    t = re.sub(r"\s*>\s*", ">", t)
    t = re.sub(r"\s*,\s*", ", ", t)
    t = re.sub(r"&\s+", "&", t)
    return t


def _alias_std_path(name: str) -> str:
    return _STD_TYPE_ALIASES.get(name, name)


def _split_top_level(s: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth_angle = 0
    depth_paren = 0
    depth_bracket = 0
    for ch in s:
        if ch == "<":
            depth_angle += 1
        elif ch == ">" and depth_angle > 0:
            depth_angle -= 1
        elif ch == "(":
            depth_paren += 1
        elif ch == ")" and depth_paren > 0:
            depth_paren -= 1
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]" and depth_bracket > 0:
            depth_bracket -= 1
        if ch == sep and depth_angle == 0 and depth_paren == 0 and depth_bracket == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur or parts:
        parts.append("".join(cur))
    return parts


def _split_generic(t: str) -> tuple[str, list[str]] | None:
    if "<" not in t:
        return None
    idx = t.index("<")
    if not t.endswith(">"):
        return None
    head = t[:idx].strip()
    inner = t[idx + 1 : -1].strip()
    if not head or not inner:
        return None
    return head, [a.strip() for a in _split_top_level(inner, ",") if a.strip()]


def _rust_ty_to_blood_scalar(rt: str) -> str:
    return "bool" if rt == "bool" else ("char" if rt == "char" else ("i64" if rt == "isize" else ("u64" if rt == "usize" else rt)))


# ---------------------------------------------------------------------------
# Safety gate: block unpreservable references, pointers, closures, generics
# ---------------------------------------------------------------------------


def is_shared_ref_blocked(
    rust_ty: str,
    registry: dict[str, Any] | None = None,
    *,
    self_ty: str | None = None,
) -> tuple[bool, str]:
    """Return `(True, reason)` if `rust_ty` cannot safely cross the C ABI boundary."""
    t = _normalize_ty(rust_ty)
    if not t:
        return False, ""

    # Raw pointers.
    if t.startswith("*const ") or t.startswith("*mut ") or t in ("*const", "*mut"):
        return True, "raw_pointer"

    # Trait objects / impl Trait.
    if re.search(r"\bdyn\b", t):
        return True, "trait_object"
    if re.search(r"\bimpl\b", t):
        return True, "impl_trait"

    # Closures and function pointers.
    if (
        re.match(r"^(?:unsafe\s+)?(?:extern\s+\"[^\"]*\"\s+)?fn\s*\(", t)
        or re.search(r"\b(?:Fn|FnMut|FnOnce)\s*\(", t)
        or t.startswith("|")
    ):
        return True, "closure_or_fn_ptr"

    # Explicit lifetimes (only &'static str and &'static [u8] are permitted).
    if t not in ("&'static str", "&'static [u8]") and _LIFETIME_RE.search(t):
        return True, "explicit_lifetime"

    # Unresolved Self.
    if t == "Self" or t in ("&Self", "&mut Self"):
        if not self_ty:
            return True, "unresolved_self"
        if t == "&Self":
            return True, "shared_reference"
        target = f"&mut {self_ty}" if t == "&mut Self" else self_ty
        return is_shared_ref_blocked(target, registry, self_ty=None)

    # Mut ref checks.
    if t.startswith("&mut "):
        inner = t[5:].strip()
        if inner in ("str", "[u8]"):
            return True, "unsized_mut_ref"
        if inner.startswith("&"):
            return True, "nested_reference"
        if inner.startswith("[") and inner.endswith("]"):
            return True, "unsized_mut_ref"
        if re.search(r"\bdyn\b", inner):
            return True, "trait_object"
        if re.search(r"\bimpl\b", inner):
            return True, "impl_trait"
        return is_shared_ref_blocked(inner, registry, self_ty=self_ty)

    # Shared references.
    if t.startswith("&"):
        if t in ("&str", "&'static str", "&[u8]", "&'static [u8]"):
            return False, ""
        inner = t[1:].strip()
        if inner.startswith("&") or re.search(r"&\s*", inner):
            return True, "nested_reference"
        return True, "shared_reference"

    # Generic containers: recurse and block nested references.
    gen = _split_generic(t)
    if gen is not None:
        head, args = gen
        head = _alias_std_path(head)
        if head in ("Vec", "Option", "Result"):
            for arg in args:
                if arg.startswith("&"):
                    return True, "nested_reference"
                blocked, reason = is_shared_ref_blocked(arg, registry, self_ty=self_ty)
                if blocked:
                    return True, reason
            return False, ""
        # Box, Rc, Arc, HashMap, RefCell, Mutex, arbitrary generic types.
        if head in ("Box", "Rc", "Arc", "RefCell", "Cell", "Mutex", "RwLock"):
            return True, "unsupported_container"
        return True, "generic_type"

    # Bare generic type parameter (e.g. T, U, E, K, V) unless explicitly registered.
    t_alias = _alias_std_path(t)
    if registry and (t in registry or t_alias in registry):
        return False, ""
    if t_alias in SCALAR_MAP or t_alias in UNIT_TYPES or t_alias == "String":
        return False, ""
    if re.match(r"^[A-Z]$", t):
        return True, "generic_param"

    # Arrays / tuples / slices without &.
    if t.startswith("[") or (t.startswith("(") and t != "()"):
        return True, "unsupported_type"

    # Unregistered nominal type.
    if registry is None or t not in registry:
        return True, "unknown_type"
    return False, ""


# ---------------------------------------------------------------------------
# Type parsing & registry resolution
# ---------------------------------------------------------------------------


def parse_rust_type(
    rust_ty: str,
    registry: dict[str, Any] | None = None,
    *,
    self_ty: str | None = None,
    allow_mut_ref: bool = True,
    _visiting: frozenset[str] = frozenset(),
) -> AbiTypeDescriptor | None:
    """Parse a Rust type string into a deterministic `AbiTypeDescriptor`, or None if blocked."""
    t = _normalize_ty(rust_ty)
    if t == "Self":
        if not self_ty:
            return None
        t = _normalize_ty(self_ty)
    elif t == "&mut Self":
        if not self_ty or not allow_mut_ref:
            return None
        t = f"&mut {_normalize_ty(self_ty)}"

    if not allow_mut_ref and t.startswith("&mut "):
        return None

    blocked, _reason = is_shared_ref_blocked(t, registry, self_ty=self_ty)
    if blocked:
        return None

    if t in UNIT_TYPES:
        return AbiTypeDescriptor(kind="unit", rust_ty="()", blood_ty="()")

    if t in SCALAR_MAP:
        return AbiTypeDescriptor(kind="scalar", rust_ty=t, blood_ty=_rust_ty_to_blood_scalar(t))

    if t in ("String", "std::string::String", "alloc::string::String"):
        return AbiTypeDescriptor(kind="string", rust_ty="String", blood_ty="str")

    if t in ("&str", "&'static str"):
        return AbiTypeDescriptor(kind="str", rust_ty="&str", blood_ty="str", is_ref=True)

    if t in ("&[u8]", "&'static [u8]"):
        return AbiTypeDescriptor(kind="bytes", rust_ty="&[u8]", blood_ty="Vec<u8>", is_ref=True)

    if t.startswith("&mut "):
        inner_ty = t[5:].strip()
        inner = parse_rust_type(
            inner_ty,
            registry,
            self_ty=self_ty,
            allow_mut_ref=False,
            _visiting=_visiting,
        )
        if inner is None or inner.kind in ("unit", "str", "bytes"):
            return None
        return AbiTypeDescriptor(
            kind="mut_ref",
            rust_ty=f"&mut {inner.rust_ty}",
            blood_ty=inner.blood_ty,
            args=(inner,),
            is_mut=True,
            is_ref=True,
        )

    gen = _split_generic(t)
    if gen is not None:
        head, args = gen
        head = _alias_std_path(head)
        if head == "Vec" and len(args) == 1:
            elem = parse_rust_type(args[0], registry, self_ty=self_ty, allow_mut_ref=False, _visiting=_visiting)
            if elem is None or elem.kind in ("str", "bytes"):
                return None
            return AbiTypeDescriptor(
                kind="vec",
                rust_ty=f"Vec<{elem.rust_ty}>",
                blood_ty=f"Vec<{elem.blood_ty}>",
                args=(elem,),
            )
        if head == "Option" and len(args) == 1:
            inner = parse_rust_type(args[0], registry, self_ty=self_ty, allow_mut_ref=False, _visiting=_visiting)
            if inner is None or inner.kind in ("str", "bytes"):
                return None
            return AbiTypeDescriptor(
                kind="option",
                rust_ty=f"Option<{inner.rust_ty}>",
                blood_ty=f"Option<{inner.blood_ty}>",
                args=(inner,),
            )
        if head == "Result" and len(args) == 2:
            ok_t = parse_rust_type(args[0], registry, self_ty=self_ty, allow_mut_ref=False, _visiting=_visiting)
            err_t = parse_rust_type(args[1], registry, self_ty=self_ty, allow_mut_ref=False, _visiting=_visiting)
            if ok_t is None or err_t is None or ok_t.kind in ("str", "bytes") or err_t.kind in ("str", "bytes"):
                return None
            return AbiTypeDescriptor(
                kind="result",
                rust_ty=f"Result<{ok_t.rust_ty}, {err_t.rust_ty}>",
                blood_ty=f"Result<{ok_t.blood_ty}, {err_t.blood_ty}>",
                args=(ok_t, err_t),
            )
        return None

    # Nominal struct or enum from registry.
    if registry and t in registry:
        if t in _visiting:
            return None  # Cycle without indirection
        spec = registry[t]
        if not isinstance(spec, dict):
            return None
        kind = spec.get("kind")
        next_visiting = _visiting | {t}
        if kind == "struct":
            raw_fields = spec.get("fields") or []
            fields: list[StructField] = []
            for f in raw_fields:
                if isinstance(f, dict):
                    fname, fty = f["name"], f["ty"]
                else:
                    fname, fty = f
                parsed_f = parse_rust_type(fty, registry, self_ty=self_ty, allow_mut_ref=False, _visiting=next_visiting)
                if parsed_f is None or parsed_f.kind in ("str", "bytes"):
                    return None
                fields.append(StructField(name=fname, ty=parsed_f))
            return AbiTypeDescriptor(
                kind="struct",
                rust_ty=t,
                blood_ty=t,
                name=t,
                fields=tuple(fields),
            )
        if kind == "enum":
            raw_variants = spec.get("variants") or []
            if not raw_variants:
                return None
            variants: list[EnumVariant] = []
            for v in raw_variants:
                vname = v["name"]
                vfields = v.get("fields")
                vtuple = v.get("tuple_tys")
                if vfields is not None:
                    parsed_fields: list[StructField] = []
                    for f in vfields:
                        if isinstance(f, dict):
                            fname, fty = f["name"], f["ty"]
                        else:
                            fname, fty = f
                        pf = parse_rust_type(fty, registry, self_ty=self_ty, allow_mut_ref=False, _visiting=next_visiting)
                        if pf is None or pf.kind in ("str", "bytes"):
                            return None
                        parsed_fields.append(StructField(name=fname, ty=pf))
                    variants.append(EnumVariant(name=vname, kind="struct", fields=tuple(parsed_fields)))
                elif vtuple is not None:
                    parsed_tuple: list[AbiTypeDescriptor] = []
                    for fty in vtuple:
                        pt = parse_rust_type(fty, registry, self_ty=self_ty, allow_mut_ref=False, _visiting=next_visiting)
                        if pt is None or pt.kind in ("str", "bytes"):
                            return None
                        parsed_tuple.append(pt)
                    variants.append(EnumVariant(name=vname, kind="tuple", tuple_tys=tuple(parsed_tuple)))
                else:
                    variants.append(EnumVariant(name=vname, kind="unit"))
            return AbiTypeDescriptor(
                kind="enum",
                rust_ty=t,
                blood_ty=t,
                name=t,
                variants=tuple(variants),
            )
    return None


# ---------------------------------------------------------------------------
# Extended signature planning (functions, methods, &mut copy-back)
# ---------------------------------------------------------------------------


def _parse_params_ext(
    params_str: str,
    *,
    registry: dict[str, Any] | None = None,
    self_ty: str | None = None,
) -> tuple[list[SerializedParam] | None, str]:
    s = params_str.strip()
    if not s:
        return [], ""
    out: list[SerializedParam] = []
    for idx, raw in enumerate(_split_top_level(s, ",")):
        part = raw.strip()
        if not part:
            continue
        # Method receiver forms.
        if part in ("self", "mut self"):
            if idx != 0 or not self_ty:
                return None, "unresolved_self"
            ty = parse_rust_type(self_ty, registry, self_ty=self_ty, allow_mut_ref=False)
            if ty is None:
                return None, "unsupported_self_type"
            out.append(SerializedParam(name="self", ty=ty, is_self=True, self_mode="val"))
            continue
        if part == "&self":
            if idx != 0 or not self_ty:
                return None, "unresolved_self"
            # Treat &self as immutable serialized value copy of self_ty (blocked if self_ty is unsupported).
            ty = parse_rust_type(self_ty, registry, self_ty=self_ty, allow_mut_ref=False)
            if ty is None:
                return None, "unsupported_self_type"
            out.append(SerializedParam(name="self", ty=ty, is_self=True, self_mode="ref"))
            continue
        if part == "&mut self":
            if idx != 0 or not self_ty:
                return None, "unresolved_self"
            ty = parse_rust_type(f"&mut {self_ty}", registry, self_ty=self_ty, allow_mut_ref=True)
            if ty is None:
                return None, "unsupported_self_type"
            out.append(SerializedParam(name="self", ty=ty, is_self=True, self_mode="mut"))
            continue
        if re.match(r"^&'[a-zA-Z_][a-zA-Z0-9_]*\s+(?:mut\s+)?self$", part):
            return None, "explicit_lifetime"
        if ":" not in part:
            return None, "invalid_param"
        name, ty_str = part.split(":", 1)
        name = name.strip()
        if name.startswith("mut "):
            name = name[4:].strip()
        if not _IDENT_RE.match(name):
            return None, "invalid_param"
        if name == "self":
            return None, "unresolved_self"
        blocked, reason = is_shared_ref_blocked(ty_str, registry, self_ty=self_ty)
        if blocked:
            return None, reason
        ty = parse_rust_type(ty_str, registry, self_ty=self_ty, allow_mut_ref=True)
        if ty is None:
            return None, "unsupported_type"
        out.append(SerializedParam(name=name, ty=ty))

    # Safety rule: reject multiple &mut parameters that could alias (same inner type).
    mut_inners: list[str] = [p.ty.args[0].rust_ty for p in out if p.ty.kind == "mut_ref" and p.ty.args]
    if len(mut_inners) != len(set(mut_inners)):
        return None, "potential_mut_aliasing"

    # Reject returning/accepting &mut T alongside a value/ref of the same type if aliasing is ambiguous.
    return out, ""


def explain_bridge_rejection(
    params_str: str,
    ret_ty: str,
    *,
    registry: dict[str, Any] | None = None,
    self_ty: str | None = None,
) -> str | None:
    """Return deterministic rejection reason string, or None if signature is bridgeable."""
    params, reason = _parse_params_ext(params_str, registry=registry, self_ty=self_ty)
    if params is None:
        return reason or "unsupported_param"
    r_str = _normalize_ty(ret_ty)
    if r_str in ("Self", "&mut Self") and not self_ty:
        return "unresolved_self"
    blocked, r_reason = is_shared_ref_blocked(r_str, registry, self_ty=self_ty)
    if blocked:
        return r_reason
    r_parsed = parse_rust_type(r_str, registry, self_ty=self_ty, allow_mut_ref=False)
    if r_parsed is None:
        if r_str.startswith("&mut "):
            return "mut_ref_return"
        return "unsupported_return_type"
    if r_parsed.kind in ("str", "bytes"):
        return "borrowed_return"
    return None


def build_serialized_bridge_spec(
    sym: str,
    blood_fn: str,
    params_str: str,
    ret_ty: str,
    *,
    registry: dict[str, Any] | None = None,
    self_ty: str | None = None,
) -> SerializedBridgeSpec | None:
    """Plan a deterministic serialized C ABI bridge spec (or None if unsafe/blocked)."""
    if explain_bridge_rejection(params_str, ret_ty, registry=registry, self_ty=self_ty) is not None:
        return None
    params, _ = _parse_params_ext(params_str, registry=registry, self_ty=self_ty)
    if params is None:
        return None
    ret_desc = parse_rust_type(ret_ty, registry, self_ty=self_ty, allow_mut_ref=False)
    if ret_desc is None or ret_desc.kind in ("str", "bytes"):
        return None
    return SerializedBridgeSpec(
        sym=sym,
        blood_fn=blood_fn,
        params=tuple(params),
        ret_ty=ret_desc,
        self_ty=self_ty,
        registry=dict(registry) if registry else {},
    )


# ---------------------------------------------------------------------------
# Pure deterministic Rust codec generation
# ---------------------------------------------------------------------------


def _rust_codec_base_helpers() -> str:
    return """\
fn _tf_enc_u8(buf: &mut Vec<u8>, v: u8) { buf.push(v); }
fn _tf_enc_i8(buf: &mut Vec<u8>, v: i8) { buf.push(v as u8); }
fn _tf_enc_u16(buf: &mut Vec<u8>, v: u16) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_i16(buf: &mut Vec<u8>, v: i16) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_u32(buf: &mut Vec<u8>, v: u32) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_i32(buf: &mut Vec<u8>, v: i32) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_u64(buf: &mut Vec<u8>, v: u64) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_i64(buf: &mut Vec<u8>, v: i64) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_usize(buf: &mut Vec<u8>, v: usize) { buf.extend_from_slice(&(v as u64).to_le_bytes()); }
fn _tf_enc_isize(buf: &mut Vec<u8>, v: isize) { buf.extend_from_slice(&(v as i64).to_le_bytes()); }
fn _tf_enc_f32(buf: &mut Vec<u8>, v: f32) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_f64(buf: &mut Vec<u8>, v: f64) { buf.extend_from_slice(&v.to_le_bytes()); }
fn _tf_enc_bool(buf: &mut Vec<u8>, v: bool) { buf.push(if v { 1u8 } else { 0u8 }); }
fn _tf_enc_char(buf: &mut Vec<u8>, v: char) { buf.extend_from_slice(&(v as u32).to_le_bytes()); }
fn _tf_enc_str(buf: &mut Vec<u8>, v: &str) {
    let b = v.as_bytes();
    _tf_enc_u32(buf, b.len() as u32);
    buf.extend_from_slice(b);
}
fn _tf_enc_bytes(buf: &mut Vec<u8>, v: &[u8]) {
    _tf_enc_u32(buf, v.len() as u32);
    buf.extend_from_slice(v);
}

fn _tf_dec_u8(src: &[u8], pos: &mut usize) -> u8 {
    let v = src[*pos]; *pos += 1; v
}
fn _tf_dec_i8(src: &[u8], pos: &mut usize) -> i8 { _tf_dec_u8(src, pos) as i8 }
fn _tf_dec_u16(src: &[u8], pos: &mut usize) -> u16 {
    let b = [src[*pos], src[*pos + 1]]; *pos += 2; u16::from_le_bytes(b)
}
fn _tf_dec_i16(src: &[u8], pos: &mut usize) -> i16 { _tf_dec_u16(src, pos) as i16 }
fn _tf_dec_u32(src: &[u8], pos: &mut usize) -> u32 {
    let b = [src[*pos], src[*pos + 1], src[*pos + 2], src[*pos + 3]]; *pos += 4; u32::from_le_bytes(b)
}
fn _tf_dec_i32(src: &[u8], pos: &mut usize) -> i32 { _tf_dec_u32(src, pos) as i32 }
fn _tf_dec_u64(src: &[u8], pos: &mut usize) -> u64 {
    let mut b = [0u8; 8]; b.copy_from_slice(&src[*pos..*pos + 8]); *pos += 8; u64::from_le_bytes(b)
}
fn _tf_dec_i64(src: &[u8], pos: &mut usize) -> i64 { _tf_dec_u64(src, pos) as i64 }
fn _tf_dec_usize(src: &[u8], pos: &mut usize) -> usize { _tf_dec_u64(src, pos) as usize }
fn _tf_dec_isize(src: &[u8], pos: &mut usize) -> isize { _tf_dec_i64(src, pos) as isize }
fn _tf_dec_f32(src: &[u8], pos: &mut usize) -> f32 { f32::from_bits(_tf_dec_u32(src, pos)) }
fn _tf_dec_f64(src: &[u8], pos: &mut usize) -> f64 { f64::from_bits(_tf_dec_u64(src, pos)) }
fn _tf_dec_bool(src: &[u8], pos: &mut usize) -> bool {
    match _tf_dec_u8(src, pos) { 0 => false, 1 => true, b => panic!("invalid bool byte {}", b) }
}
fn _tf_dec_char(src: &[u8], pos: &mut usize) -> char {
    char::from_u32(_tf_dec_u32(src, pos)).expect("invalid char code")
}
fn _tf_dec_String(src: &[u8], pos: &mut usize) -> String {
    let n = _tf_dec_u32(src, pos) as usize;
    let s = std::str::from_utf8(&src[*pos..*pos + n]).expect("invalid utf-8").to_string();
    *pos += n;
    s
}
"""


def _rust_enc_call(ty: AbiTypeDescriptor, expr: str, *, is_ref: bool = False) -> str:
    if ty.kind == "unit":
        return "/* unit */"
    if ty.kind == "scalar":
        val = f"*{expr}" if is_ref else expr
        return f"_tf_enc_{ty.rust_ty}(_buf, {val});"
    if ty.kind == "string":
        return f"_tf_enc_str(_buf, {expr}.as_str());"
    if ty.kind == "str":
        return f"_tf_enc_str(_buf, {expr});"
    if ty.kind == "bytes":
        return f"_tf_enc_bytes(_buf, {expr});"
    ref_expr = expr if is_ref else f"&{expr}"
    return f"_tf_enc_{ty.codec_name}(_buf, {ref_expr});"


def _rust_dec_call(ty: AbiTypeDescriptor) -> str:
    if ty.kind == "unit":
        return "()"
    if ty.kind == "scalar":
        return f"_tf_dec_{ty.rust_ty}(_src, _pos)"
    if ty.kind == "string":
        return "_tf_dec_String(_src, _pos)"
    return f"_tf_dec_{ty.codec_name}(_src, _pos)"


def _collect_deps(types: list[AbiTypeDescriptor]) -> list[AbiTypeDescriptor]:
    ordered: list[AbiTypeDescriptor] = []
    seen: set[str] = set()

    def _visit(t: AbiTypeDescriptor) -> None:
        if t.kind == "mut_ref" and t.args:
            _visit(t.args[0])
            return
        if t.rust_ty in seen:
            return
        seen.add(t.rust_ty)
        for a in t.args:
            _visit(a)
        for f in t.fields:
            _visit(f.ty)
        for v in t.variants:
            for f in v.fields:
                _visit(f.ty)
            for tt in v.tuple_tys:
                _visit(tt)
        ordered.append(t)

    for t in types:
        _visit(t)
    return ordered


def build_rust_codec_helpers(
    types: list[AbiTypeDescriptor],
    *,
    registry: dict[str, Any] | None = None,
) -> str:
    """Emit pure deterministic Rust encode/decode helpers for the given types."""
    del registry
    parts = [_rust_codec_base_helpers().rstrip()]
    for t in _collect_deps(types):
        if t.kind in ("unit", "scalar", "string", "str", "bytes"):
            continue
        cid = t.codec_name
        if t.kind == "vec":
            elem = t.args[0]
            enc_elem = _rust_enc_call(elem, "_el", is_ref=True)
            dec_elem = _rust_dec_call(elem)
            parts.append(
                f"fn _tf_enc_{cid}(_buf: &mut Vec<u8>, _v: &{t.rust_ty}) {{\n"
                "    _tf_enc_u32(_buf, _v.len() as u32);\n"
                f"    for _el in _v.iter() {{ {enc_elem} }}\n"
                "}\n"
                f"fn _tf_dec_{cid}(_src: &[u8], _pos: &mut usize) -> {t.rust_ty} {{\n"
                "    let _n = _tf_dec_u32(_src, _pos) as usize;\n"
                "    let mut _out = Vec::with_capacity(_n);\n"
                f"    for _ in 0.._n {{ _out.push({dec_elem}); }}\n"
                "    _out\n"
                "}"
            )
        elif t.kind == "option":
            inner = t.args[0]
            enc_inner = _rust_enc_call(inner, "_x", is_ref=True)
            dec_inner = _rust_dec_call(inner)
            parts.append(
                f"fn _tf_enc_{cid}(_buf: &mut Vec<u8>, _v: &{t.rust_ty}) {{\n"
                "    match _v {\n"
                "        None => _tf_enc_u8(_buf, 0u8),\n"
                f"        Some(_x) => {{ _tf_enc_u8(_buf, 1u8); {enc_inner} }}\n"
                "    }\n"
                "}\n"
                f"fn _tf_dec_{cid}(_src: &[u8], _pos: &mut usize) -> {t.rust_ty} {{\n"
                "    match _tf_dec_u8(_src, _pos) {\n"
                "        0 => None,\n"
                f"        1 => Some({dec_inner}),\n"
                '        b => panic!("invalid Option tag {}", b),\n'
                "    }\n"
                "}"
            )
        elif t.kind == "result":
            ok_t, err_t = t.args
            enc_ok = _rust_enc_call(ok_t, "_x", is_ref=True)
            enc_err = _rust_enc_call(err_t, "_e", is_ref=True)
            dec_ok = _rust_dec_call(ok_t)
            dec_err = _rust_dec_call(err_t)
            parts.append(
                f"fn _tf_enc_{cid}(_buf: &mut Vec<u8>, _v: &{t.rust_ty}) {{\n"
                "    match _v {\n"
                f"        Ok(_x) => {{ _tf_enc_u8(_buf, 0u8); {enc_ok} }}\n"
                f"        Err(_e) => {{ _tf_enc_u8(_buf, 1u8); {enc_err} }}\n"
                "    }\n"
                "}\n"
                f"fn _tf_dec_{cid}(_src: &[u8], _pos: &mut usize) -> {t.rust_ty} {{\n"
                "    match _tf_dec_u8(_src, _pos) {\n"
                f"        0 => Ok({dec_ok}),\n"
                f"        1 => Err({dec_err}),\n"
                '        b => panic!("invalid Result tag {}", b),\n'
                "    }\n"
                "}"
            )
        elif t.kind == "struct":
            enc_lines = [f"    {_rust_enc_call(f.ty, f'_v.{f.name}')}" for f in t.fields]
            dec_fields = [f"        {f.name}: {_rust_dec_call(f.ty)}," for f in t.fields]
            parts.append(
                f"fn _tf_enc_{cid}(_buf: &mut Vec<u8>, _v: &{t.rust_ty}) {{\n"
                + ("\n".join(enc_lines) if enc_lines else "    let _ = _v;")
                + "\n}\n"
                f"fn _tf_dec_{cid}(_src: &[u8], _pos: &mut usize) -> {t.rust_ty} {{\n"
                f"    {t.rust_ty} {{\n"
                + "\n".join(dec_fields)
                + "\n    }\n}"
            )
        elif t.kind == "enum":
            enc_arms: list[str] = []
            dec_arms: list[str] = []
            for vidx, v in enumerate(t.variants):
                if v.kind == "unit":
                    enc_arms.append(f"        {t.rust_ty}::{v.name} => _tf_enc_u32(_buf, {vidx}u32),")
                    dec_arms.append(f"        {vidx} => {t.rust_ty}::{v.name},")
                elif v.kind == "tuple":
                    bnames = [f"_f{i}" for i in range(len(v.tuple_tys))]
                    e_stmts = [
                        _rust_enc_call(vt, bn, is_ref=True)
                        for vt, bn in zip(v.tuple_tys, bnames)
                    ]
                    d_exprs = [_rust_dec_call(vt) for vt in v.tuple_tys]
                    enc_arms.append(
                        f"        {t.rust_ty}::{v.name}({', '.join(bnames)}) => {{ _tf_enc_u32(_buf, {vidx}u32); {' '.join(e_stmts)} }}"
                    )
                    dec_arms.append(
                        f"        {vidx} => {t.rust_ty}::{v.name}({', '.join(d_exprs)}),"
                    )
                else:
                    bnames = [f.name for f in v.fields]
                    e_stmts = [
                        _rust_enc_call(f.ty, f.name, is_ref=True)
                        for f in v.fields
                    ]
                    d_fields = [f"{f.name}: {_rust_dec_call(f.ty)}" for f in v.fields]
                    enc_arms.append(
                        f"        {t.rust_ty}::{v.name} {{ {', '.join(bnames)} }} => {{ _tf_enc_u32(_buf, {vidx}u32); {' '.join(e_stmts)} }}"
                    )
                    dec_arms.append(
                        f"        {vidx} => {t.rust_ty}::{v.name} {{ {', '.join(d_fields)} }},"
                    )
            parts.append(
                f"fn _tf_enc_{cid}(_buf: &mut Vec<u8>, _v: &{t.rust_ty}) {{\n"
                "    match _v {\n"
                + "\n".join(enc_arms)
                + "\n    }\n}\n"
                f"fn _tf_dec_{cid}(_src: &[u8], _pos: &mut usize) -> {t.rust_ty} {{\n"
                "    match _tf_dec_u32(_src, _pos) {\n"
                + "\n".join(dec_arms)
                + f'\n        t => panic!("invalid {t.rust_ty} tag {{}}", t),\n'
                "    }\n}"
            )
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# Pure deterministic Blood codec generation
# ---------------------------------------------------------------------------


def _blood_codec_base_helpers() -> str:
    return """\
fn _tf_enc_u8(mut buf: Vec<u8>, v: u8) { buf.push(v); }
fn _tf_enc_i8(mut buf: Vec<u8>, v: i8) { buf.push(v.to_u8()); }
fn _tf_enc_u16(mut buf: Vec<u8>, v: u16) {
    buf.push((v & 255u16).to_u8());
    buf.push(((v >> 8u16) & 255u16).to_u8());
}
fn _tf_enc_i16(mut buf: Vec<u8>, v: i16) { _tf_enc_u16(mut buf, v.to_u16()); }
fn _tf_enc_u32(mut buf: Vec<u8>, v: u32) {
    buf.push((v & 255u32).to_u8());
    buf.push(((v >> 8u32) & 255u32).to_u8());
    buf.push(((v >> 16u32) & 255u32).to_u8());
    buf.push(((v >> 24u32) & 255u32).to_u8());
}
fn _tf_enc_i32(mut buf: Vec<u8>, v: i32) { _tf_enc_u32(mut buf, v.to_u32()); }
fn _tf_enc_u64(mut buf: Vec<u8>, v: u64) {
    let i: u64 = 0u64;
    while i < 8u64 {
        buf.push(((v >> (i * 8u64)) & 255u64).to_u8());
        i = i + 1u64;
    }
}
fn _tf_enc_i64(mut buf: Vec<u8>, v: i64) { _tf_enc_u64(mut buf, v.to_u64()); }
fn _tf_enc_usize(mut buf: Vec<u8>, v: u64) { _tf_enc_u64(mut buf, v); }
fn _tf_enc_isize(mut buf: Vec<u8>, v: i64) { _tf_enc_i64(mut buf, v); }
fn _tf_enc_f32(mut buf: Vec<u8>, v: f32) { _tf_enc_u32(mut buf, v.to_bits()); }
fn _tf_enc_f64(mut buf: Vec<u8>, v: f64) { _tf_enc_u64(mut buf, v.to_bits()); }
fn _tf_enc_bool(mut buf: Vec<u8>, v: bool) { buf.push(if v { 1u8 } else { 0u8 }); }
fn _tf_enc_str(mut buf: Vec<u8>, v: str) {
    let n = v.len();
    _tf_enc_u32(mut buf, n.to_u32());
    let i: u64 = 0u64;
    while i < n {
        buf.push(v.byte(i));
        i = i + 1u64;
    }
}
fn _tf_enc_bytes(mut buf: Vec<u8>, v: Vec<u8>) {
    let n = v.len();
    _tf_enc_u32(mut buf, n.to_u32());
    let i: u64 = 0u64;
    while i < n {
        buf.push(v[i]);
        i = i + 1u64;
    }
}

fn _tf_dec_u8(src: [u8], mut pos: Vec<u64>) -> u8 {
    let i = pos[0u64];
    pos[0u64] = i + 1u64;
    src[i]
}
fn _tf_dec_i8(src: [u8], mut pos: Vec<u64>) -> i8 { _tf_dec_u8(src, mut pos).to_i8() }
fn _tf_dec_u16(src: [u8], mut pos: Vec<u64>) -> u16 {
    let b0 = _tf_dec_u8(src, mut pos).to_u16();
    let b1 = _tf_dec_u8(src, mut pos).to_u16();
    b0 | (b1 << 8u16)
}
fn _tf_dec_i16(src: [u8], mut pos: Vec<u64>) -> i16 { _tf_dec_u16(src, mut pos).to_i16() }
fn _tf_dec_u32(src: [u8], mut pos: Vec<u64>) -> u32 {
    let b0 = _tf_dec_u8(src, mut pos).to_u32();
    let b1 = _tf_dec_u8(src, mut pos).to_u32();
    let b2 = _tf_dec_u8(src, mut pos).to_u32();
    let b3 = _tf_dec_u8(src, mut pos).to_u32();
    b0 | (b1 << 8u32) | (b2 << 16u32) | (b3 << 24u32)
}
fn _tf_dec_i32(src: [u8], mut pos: Vec<u64>) -> i32 { _tf_dec_u32(src, mut pos).to_i32() }
fn _tf_dec_u64(src: [u8], mut pos: Vec<u64>) -> u64 {
    let acc: u64 = 0u64;
    let i: u64 = 0u64;
    while i < 8u64 {
        let b = _tf_dec_u8(src, mut pos).to_u64();
        acc = acc | (b << (i * 8u64));
        i = i + 1u64;
    }
    acc
}
fn _tf_dec_i64(src: [u8], mut pos: Vec<u64>) -> i64 { _tf_dec_u64(src, mut pos).to_i64() }
fn _tf_dec_usize(src: [u8], mut pos: Vec<u64>) -> u64 { _tf_dec_u64(src, mut pos) }
fn _tf_dec_isize(src: [u8], mut pos: Vec<u64>) -> i64 { _tf_dec_i64(src, mut pos) }
fn _tf_dec_f32(src: [u8], mut pos: Vec<u64>) -> f32 { f32.from_bits(_tf_dec_u32(src, mut pos)) }
fn _tf_dec_f64(src: [u8], mut pos: Vec<u64>) -> f64 { f64.from_bits(_tf_dec_u64(src, mut pos)) }
fn _tf_dec_bool(src: [u8], mut pos: Vec<u64>) -> bool { _tf_dec_u8(src, mut pos) != 0u8 }
fn _tf_dec_String(src: [u8], mut pos: Vec<u64>) -> str {
    let n = _tf_dec_u32(src, mut pos).to_u64();
    let b = std.bytes.Bytes.new();
    let i: u64 = 0u64;
    while i < n {
        b.push_byte(_tf_dec_u8(src, mut pos));
        i = i + 1u64;
    }
    try { b.to_str()? } catch { _ => "" }
}
fn _tf_dec_bytes(src: [u8], mut pos: Vec<u64>) -> Vec<u8> {
    let n = _tf_dec_u32(src, mut pos).to_u64();
    let out: Vec<u8> = Vec.new();
    let i: u64 = 0u64;
    while i < n {
        out.push(_tf_dec_u8(src, mut pos));
        i = i + 1u64;
    }
    out
}
"""


def _blood_enc_call(ty: AbiTypeDescriptor, expr: str) -> str:
    if ty.kind == "unit":
        return "()"
    if ty.kind == "scalar":
        return f"_tf_enc_{ty.rust_ty}(mut _buf, {expr});"
    if ty.kind in ("string", "str"):
        return f"_tf_enc_str(mut _buf, {expr});"
    if ty.kind == "bytes":
        return f"_tf_enc_bytes(mut _buf, {expr});"
    return f"_tf_enc_{ty.codec_name}(mut _buf, {expr});"


def _blood_dec_call(ty: AbiTypeDescriptor) -> str:
    if ty.kind == "unit":
        return "()"
    if ty.kind == "scalar":
        return f"_tf_dec_{ty.rust_ty}(_src, mut _pos)"
    if ty.kind in ("string", "str"):
        return "_tf_dec_String(_src, mut _pos)"
    if ty.kind == "bytes":
        return "_tf_dec_bytes(_src, mut _pos)"
    return f"_tf_dec_{ty.codec_name}(_src, mut _pos)"


def build_blood_codec_helpers(
    types: list[AbiTypeDescriptor],
    *,
    registry: dict[str, Any] | None = None,
) -> str:
    """Emit pure deterministic Blood encode/decode helpers for the given types."""
    del registry
    parts = [_blood_codec_base_helpers().rstrip()]
    for t in _collect_deps(types):
        if t.kind in ("unit", "scalar", "string", "str", "bytes"):
            continue
        cid = t.codec_name
        if t.kind == "vec":
            elem = t.args[0]
            parts.append(
                f"fn _tf_enc_{cid}(mut _buf: Vec<u8>, _v: {t.blood_ty}) {{\n"
                "    let _n = _v.len();\n"
                "    _tf_enc_u32(mut _buf, _n.to_u32());\n"
                "    let _i: u64 = 0u64;\n"
                "    while _i < _n {\n"
                f"        {_blood_enc_call(elem, '_v[_i]')}\n"
                "        _i = _i + 1u64;\n"
                "    }\n"
                "}\n"
                f"fn _tf_dec_{cid}(_src: [u8], mut _pos: Vec<u64>) -> {t.blood_ty} {{\n"
                "    let _n = _tf_dec_u32(_src, mut _pos).to_u64();\n"
                f"    let _out: {t.blood_ty} = Vec.new();\n"
                "    let _i: u64 = 0u64;\n"
                "    while _i < _n {\n"
                f"        _out.push({_blood_dec_call(elem)});\n"
                "        _i = _i + 1u64;\n"
                "    }\n"
                "    _out\n"
                "}"
            )
        elif t.kind == "option":
            inner = t.args[0]
            parts.append(
                f"fn _tf_enc_{cid}(mut _buf: Vec<u8>, _v: {t.blood_ty}) {{\n"
                "    match _v {\n"
                "        .None => _tf_enc_u8(mut _buf, 0u8),\n"
                f"        .Some {{ value: _x }} => {{ _tf_enc_u8(mut _buf, 1u8); {_blood_enc_call(inner, '_x')} }}\n"
                "    }\n"
                "}\n"
                f"fn _tf_dec_{cid}(_src: [u8], mut _pos: Vec<u64>) -> {t.blood_ty} {{\n"
                "    if _tf_dec_u8(_src, mut _pos) == 0u8 {\n"
                "        .None\n"
                "    } else {\n"
                f"        .Some {{ value: {_blood_dec_call(inner)} }}\n"
                "    }\n"
                "}"
            )
        elif t.kind == "result":
            ok_t, err_t = t.args
            parts.append(
                f"fn _tf_enc_{cid}(mut _buf: Vec<u8>, _v: {t.blood_ty}) {{\n"
                "    match _v {\n"
                f"        .Ok {{ value: _x }} => {{ _tf_enc_u8(mut _buf, 0u8); {_blood_enc_call(ok_t, '_x')} }}\n"
                f"        .Err {{ error: _e }} => {{ _tf_enc_u8(mut _buf, 1u8); {_blood_enc_call(err_t, '_e')} }}\n"
                "    }\n"
                "}\n"
                f"fn _tf_dec_{cid}(_src: [u8], mut _pos: Vec<u64>) -> {t.blood_ty} {{\n"
                "    if _tf_dec_u8(_src, mut _pos) == 0u8 {\n"
                f"        .Ok {{ value: {_blood_dec_call(ok_t)} }}\n"
                "    } else {\n"
                f"        .Err {{ error: {_blood_dec_call(err_t)} }}\n"
                "    }\n"
                "}"
            )
        elif t.kind == "struct":
            enc_lines = [f"    {_blood_enc_call(f.ty, f'_v.{f.name}')}" for f in t.fields]
            dec_lets = [f"    let _f_{f.name} = {_blood_dec_call(f.ty)};" for f in t.fields]
            dec_fields = [f"        {f.name}: _f_{f.name}," for f in t.fields]
            parts.append(
                f"fn _tf_enc_{cid}(mut _buf: Vec<u8>, _v: {t.blood_ty}) {{\n"
                + ("\n".join(enc_lines) if enc_lines else "    ()")
                + "\n}\n"
                f"fn _tf_dec_{cid}(_src: [u8], mut _pos: Vec<u64>) -> {t.blood_ty} {{\n"
                + ("\n".join(dec_lets) + "\n" if dec_lets else "")
                + f"    {t.blood_ty} {{\n"
                + "\n".join(dec_fields)
                + "\n    }\n}"
            )
        elif t.kind == "enum":
            enc_arms: list[str] = []
            dec_arms: list[str] = []
            for vidx, v in enumerate(t.variants):
                if v.kind == "unit":
                    enc_arms.append(f"        .{v.name} => _tf_enc_u32(mut _buf, {vidx}u32),")
                    dec_arms.append(f"        {vidx}u32 => .{v.name},")
                elif v.kind == "tuple":
                    bnames = [f"_f{i}" for i in range(len(v.tuple_tys))]
                    e_stmts = [_blood_enc_call(vt, bn) for vt, bn in zip(v.tuple_tys, bnames)]
                    d_lets = [f"let {bn} = {_blood_dec_call(vt)};" for bn, vt in zip(bnames, v.tuple_tys)]
                    enc_arms.append(
                        f"        .{v.name}({', '.join(bnames)}) => {{ _tf_enc_u32(mut _buf, {vidx}u32); {' '.join(e_stmts)} }}"
                    )
                    dec_arms.append(f"        {vidx}u32 => {{ {' '.join(d_lets)} .{v.name}({', '.join(bnames)}) }},")
                else:
                    bnames = [f.name for f in v.fields]
                    e_stmts = [_blood_enc_call(f.ty, f.name) for f in v.fields]
                    d_lets = [f"let _f_{f.name} = {_blood_dec_call(f.ty)};" for f in v.fields]
                    d_fields = [f"{f.name}: _f_{f.name}" for f in v.fields]
                    enc_arms.append(
                        f"        .{v.name} {{ {', '.join(bnames)} }} => {{ _tf_enc_u32(mut _buf, {vidx}u32); {' '.join(e_stmts)} }}"
                    )
                    dec_arms.append(f"        {vidx}u32 => {{ {' '.join(d_lets)} .{v.name} {{ {', '.join(d_fields)} }} }},")
            parts.append(
                f"fn _tf_enc_{cid}(mut _buf: Vec<u8>, _v: {t.blood_ty}) {{\n"
                "    match _v {\n"
                + "\n".join(enc_arms)
                + "\n    }\n}\n"
                f"fn _tf_dec_{cid}(_src: [u8], mut _pos: Vec<u64>) -> {t.blood_ty} {{\n"
                "    match _tf_dec_u32(_src, mut _pos) {\n"
                + "\n".join(dec_arms)
                + f'\n        _ => assert(false),\n'
                "    }\n}"
            )
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# Serialized & &mut copy-back wrapper generation
# ---------------------------------------------------------------------------


def build_mut_copyback_wrapper(spec: SerializedBridgeSpec) -> dict[str, str]:
    """Generate Blood `@export` wrapper, Rust `extern "C"` decl, and Rust call body.

    Guarantees:
    - All `&mut` parameters are serialized before crossing into Blood.
    - Blood returns serialized `(ret_value, updated_mut_params...)` via `mut _out: [u8], mut _out_len: [u64]`.
    - Rust checks `tfb_last_trap_code() == 0` BEFORE deserializing or writing back
      into any `&mut` caller binding.
    """
    sym = spec.sym
    blood_sig_parts: list[str] = []
    blood_pre: list[str] = []
    blood_call_args: list[str] = []
    blood_post: list[str] = []

    rust_ext_parts: list[str] = []
    rust_pre: list[str] = []
    rust_call_args: list[str] = []
    rust_post_copyback: list[str] = []

    for idx, p in enumerate(spec.params):
        pt = p.ty
        if pt.kind == "mut_ref":
            inner = pt.args[0]
            blood_sig_parts.append(f"_p{idx}: [u8]")
            blood_pre.append(f"    let _pos_{idx}: Vec<u64> = Vec.new();")
            blood_pre.append(f"    _pos_{idx}.push(0u64);")
            blood_pre.append(f"    let _a{idx} = {_blood_dec_call(inner).replace('_src', f'_p{idx}').replace('mut _pos', f'mut _pos_{idx}')};")
            blood_call_args.append(f"mut _a{idx}")
            blood_post.append(f"    {_blood_enc_call(inner, f'_a{idx}')}")

            rust_ext_parts.append(f"_p{idx}_ptr: *const u8, _p{idx}_len: usize")
            rust_pre.append(f"    let mut _in_{idx}: Vec<u8> = Vec::new();")
            rust_pre.append(f"    {{ let _buf = &mut _in_{idx}; {_rust_enc_call(inner, f'(*{p.name})')} }}")
            rust_call_args.append(f"_in_{idx}.as_ptr(), _in_{idx}.len()")
            rust_post_copyback.append(
                f"        *{p.name} = {_rust_dec_call(inner).replace('_src', '_out_slice').replace('_pos', '&mut _out_pos')};"
            )
        elif pt.kind == "scalar":
            b_ty, c_ty = SCALAR_MAP[pt.rust_ty]
            blood_sig_parts.append(f"_p{idx}: {b_ty}")
            if pt.rust_ty == "bool":
                blood_call_args.append(f"(_p{idx} != 0u8)")
                rust_call_args.append(f"if {p.name} {{ 1u8 }} else {{ 0u8 }}")
            elif pt.rust_ty == "isize":
                blood_call_args.append(f"_p{idx}")
                rust_call_args.append(f"{p.name} as i64")
            elif pt.rust_ty == "usize":
                blood_call_args.append(f"_p{idx}")
                rust_call_args.append(f"{p.name} as u64")
            elif pt.rust_ty == "char":
                blood_call_args.append(f"_p{idx}.to_char()")
                rust_call_args.append(f"{p.name} as u32")
            else:
                blood_call_args.append(f"_p{idx}")
                rust_call_args.append(p.name)
            rust_ext_parts.append(f"_p{idx}: {c_ty}")
        else:
            blood_sig_parts.append(f"_p{idx}: [u8]")
            blood_pre.append(f"    let _pos_{idx}: Vec<u64> = Vec.new();")
            blood_pre.append(f"    _pos_{idx}.push(0u64);")
            blood_pre.append(f"    let _a{idx} = {_blood_dec_call(pt).replace('_src', f'_p{idx}').replace('mut _pos', f'mut _pos_{idx}')};")
            blood_call_args.append(f"_a{idx}")

            rust_ext_parts.append(f"_p{idx}_ptr: *const u8, _p{idx}_len: usize")
            rust_pre.append(f"    let mut _in_{idx}: Vec<u8> = Vec::new();")
            rust_pre.append(
                f"    {{ let _buf = &mut _in_{idx}; {_rust_enc_call(pt, p.name, is_ref=(p.is_self and p.self_mode == 'ref'))} }}"
            )
            rust_call_args.append(f"_in_{idx}.as_ptr(), _in_{idx}.len()")

    # Call target Blood function/method.
    call_expr = f"{spec.blood_fn}({', '.join(blood_call_args)})"
    blood_body: list[str] = list(blood_pre)

    if spec.uses_out_buffer:
        blood_sig_parts.append("mut _out: [u8], mut _out_len: [u64]")
        rust_ext_parts.append("_out_ptr: *mut u8, _out_cap: usize, _out_len_ptr: *mut u64, _out_len_cap: usize")
        rust_call_args.append("_out.as_mut_ptr(), _out.len(), _out_len_arr.as_mut_ptr(), 1")

        blood_body.append("    let _buf: Vec<u8> = Vec.new();")
        if spec.ret_ty.kind == "unit":
            blood_body.append(f"    {call_expr};")
        else:
            blood_body.append(f"    let _ret = {call_expr};")
            blood_body.append(f"    {_blood_enc_call(spec.ret_ty, '_ret')}")
        blood_body.extend(blood_post)
        blood_body.append("    let _needed = _buf.len();")
        blood_body.append("    _out_len[0u64] = _needed;")
        blood_body.append("    if _needed > _out.len() { return 1i32; }")
        blood_body.append("    let _i: u64 = 0u64;")
        blood_body.append("    while _i < _needed { _out[_i] = _buf[_i]; _i = _i + 1u64; }")
        blood_body.append("    return 0i32;")
        blood_wrapper = (
            f'@export("{sym}")\n'
            f'pub fn {sym}({", ".join(blood_sig_parts)}) -> i32 {{\n'
            + "\n".join(blood_body)
            + "\n}"
        )
        rust_extern = f"    fn {sym}({', '.join(rust_ext_parts)}) -> i32;"
        ret_decode = (
            ""
            if spec.ret_ty.kind == "unit"
            else f"        let _ret = {_rust_dec_call(spec.ret_ty).replace('_src', '_out_slice').replace('_pos', '&mut _out_pos')};\n"
        )
        ret_expr = "()" if spec.ret_ty.kind == "unit" else "_ret"
        rust_body = (
            "{\n"
            + ("\n".join(rust_pre) + "\n" if rust_pre else "")
            + "    let mut _out: Vec<u8> = vec![0u8; 256];\n"
            + "    let mut _out_len_arr: [u64; 1] = [0u64];\n"
            + "    unsafe {\n"
            + f"        let mut _rc = {sym}({', '.join(rust_call_args)});\n"
            + "        let _tf_code = tfb_last_trap_code();\n"
            + f'        if _tf_code != 0 {{ panic!("blood trap code={{}} in {sym}", _tf_code); }}\n'
            + "        if _rc == 1 {\n"
            + "            _out.resize(_out_len_arr[0] as usize, 0u8);\n"
            + f"            _rc = {sym}({', '.join(rust_call_args)});\n"
            + "            let _tf_code2 = tfb_last_trap_code();\n"
            + f'            if _tf_code2 != 0 {{ panic!("blood trap code={{}} in {sym}", _tf_code2); }}\n'
            + "        }\n"
            + f'        if _rc != 0 {{ panic!("bridge status {{}} in {sym}", _rc); }}\n'
            + "        let _out_slice = &_out[..(_out_len_arr[0] as usize)];\n"
            + "        let mut _out_pos: usize = 0;\n"
            + ret_decode
            + ("\n".join(rust_post_copyback) + "\n" if rust_post_copyback else "")
            + f"        {ret_expr}\n"
            + "    }\n"
            + "}"
        )
        return {"blood_wrapper": blood_wrapper, "rust_extern": rust_extern, "rust_body": rust_body}

    # No output buffer needed (unit/scalar return and no &mut params).
    if spec.ret_ty.kind == "unit":
        blood_body.append(f"    {call_expr}")
        blood_wrapper = (
            f'@export("{sym}")\n'
            f'pub fn {sym}({", ".join(blood_sig_parts)}) {{\n'
            + "\n".join(blood_body)
            + "\n}"
        )
        rust_extern = f"    fn {sym}({', '.join(rust_ext_parts)});"
        ret_conv = "_r"
    else:
        b_ret, c_ret = SCALAR_MAP[spec.ret_ty.rust_ty]
        if spec.ret_ty.rust_ty == "bool":
            blood_body.append(f"    return if {call_expr} {{ 1u8 }} else {{ 0u8 }}")
            ret_conv = "_r != 0"
        elif spec.ret_ty.rust_ty == "isize":
            blood_body.append(f"    return {call_expr}")
            ret_conv = "_r as isize"
        elif spec.ret_ty.rust_ty == "usize":
            blood_body.append(f"    return {call_expr}")
            ret_conv = "_r as usize"
        elif spec.ret_ty.rust_ty == "char":
            blood_body.append(f"    return ({call_expr}).to_u32()")
            ret_conv = 'char::from_u32(_r).expect("invalid char from Blood")'
        else:
            blood_body.append(f"    return {call_expr}")
            ret_conv = "_r"
        blood_wrapper = (
            f'@export("{sym}")\n'
            f'pub fn {sym}({", ".join(blood_sig_parts)}) -> {b_ret} {{\n'
            + "\n".join(blood_body)
            + "\n}"
        )
        rust_extern = f"    fn {sym}({', '.join(rust_ext_parts)}) -> {c_ret};"

    rust_body = (
        "{\n"
        + ("\n".join(rust_pre) + "\n" if rust_pre else "")
        + "    unsafe {\n"
        + f"        let _r = {sym}({', '.join(rust_call_args)});\n"
        + "        let _tf_code = tfb_last_trap_code();\n"
        + f'        if _tf_code != 0 {{ panic!("blood trap code={{}} in {sym}", _tf_code); }}\n'
        + f"        {ret_conv}\n"
        + "    }\n"
        + "}"
    )
    return {"blood_wrapper": blood_wrapper, "rust_extern": rust_extern, "rust_body": rust_body}
