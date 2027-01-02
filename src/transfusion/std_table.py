"""Single DefId/def_path-keyed table mapping Rust `std`/`core`/`alloc` items to Blood.

Connects `src/transfusion/runtime/rust_std.blood` and emits only the items
transitively referenced by a converted program. Zero app-specific entries.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

RUST_STD_BLOOD = Path(__file__).resolve().parent / "runtime" / "rust_std.blood"


@dataclass(frozen=True)
class StdMapping:
    """One std item lowered to a Blood helper call or an inline rewrite."""
    mode: str  # "helper" | "identity" | "const" | "return_call"
    helper: str = ""
    ret_ty: str = "()"
    params: tuple[dict[str, str], ...] = ()
    const_ty: str = ""
    const_val: str = ""
    needs_effect: str = ""


def _canon(def_path: str) -> str:
    """Normalize crate alias prefixes (`std::` / `alloc::` -> `core::`) for stable lookup."""
    p = (def_path or "").strip()
    # Normalize `rustc` def_path formatting variations like `<impl ...>` whitespace.
    p = re.sub(r"\s+", " ", p)
    # Strip generic parameter lists like `::<Idx>` while keeping inherent impls like `::<impl u8>`.
    p = re.sub(r"::<(?!impl\s)[^>]*>", "", p)
    for prefix in ("std::", "alloc::"):
        if p.startswith(prefix):
            p = "core::" + p[len(prefix):]
            break
    if p.startswith("core::ops::RangeInclusive::"):
        p = "core::ops::range::RangeInclusive::" + p[len("core::ops::RangeInclusive::"):]
    return p


# Keyed by canonical rustc `def_path` (with `core::` prefix for std/core/alloc).
STD_TABLE: dict[str, StdMapping] = {
    # --- str ---
    "core::str::<impl str>::chars": StdMapping(
        mode="helper", helper="_tf_str_chars", ret_ty="std::vec::Vec<char>",
        params=({"name": "s", "ty": "&str"},),
    ),
    "core::str::<impl str>::bytes": StdMapping(
        mode="helper", helper="_tf_str_bytes", ret_ty="std::vec::Vec<u8>",
        params=({"name": "s", "ty": "&str"},),
    ),
    "core::str::<impl str>::split_once": StdMapping(
        mode="helper", helper="_tf_str_split_once", ret_ty="std::option::Option<(&str, &str)>",
        params=({"name": "s", "ty": "&str"}, {"name": "pat", "ty": "&str"}),
    ),
    "core::str::<impl str>::strip_prefix": StdMapping(
        mode="helper", helper="_tf_str_strip_prefix", ret_ty="std::option::Option<str>",
        params=({"name": "s", "ty": "&str"}, {"name": "prefix", "ty": "&str"}),
    ),
    "core::str::<impl str>::strip_suffix": StdMapping(
        mode="helper", helper="_tf_str_strip_suffix", ret_ty="std::option::Option<str>",
        params=({"name": "s", "ty": "&str"}, {"name": "suffix", "ty": "&str"}),
    ),
    "core::str::<impl str>::to_ascii_lowercase": StdMapping(
        mode="helper", helper="_tf_str_to_ascii_lowercase", ret_ty="str",
        params=({"name": "s", "ty": "&str"},),
    ),
    "core::str::<impl str>::to_ascii_uppercase": StdMapping(
        mode="helper", helper="_tf_str_to_ascii_uppercase", ret_ty="str",
        params=({"name": "s", "ty": "&str"},),
    ),
    # --- char & u8 ASCII classification / case ---
    "core::char::methods::<impl char>::is_ascii_hexdigit": StdMapping(
        mode="helper", helper="_tf_is_ascii_hexdigit", ret_ty="bool",
        params=({"name": "ch", "ty": "char"},),
    ),
    "core::char::methods::<impl char>::is_ascii_alphabetic": StdMapping(
        mode="helper", helper="_tf_is_ascii_alphabetic", ret_ty="bool",
        params=({"name": "ch", "ty": "char"},),
    ),
    "core::char::methods::<impl char>::to_ascii_lowercase": StdMapping(
        mode="helper", helper="_tf_char_to_ascii_lowercase", ret_ty="char",
        params=({"name": "ch", "ty": "char"},),
    ),
    "core::char::methods::<impl char>::to_ascii_uppercase": StdMapping(
        mode="helper", helper="_tf_char_to_ascii_uppercase", ret_ty="char",
        params=({"name": "ch", "ty": "char"},),
    ),
    "core::string::String::as_str": StdMapping(mode="identity"),
    "core::num::<impl u8>::is_ascii_hexdigit": StdMapping(
        mode="helper", helper="_tf_is_ascii_hexdigit_u8", ret_ty="bool",
        params=({"name": "b", "ty": "u8"},),
    ),
    "core::num::<impl u8>::is_ascii_alphabetic": StdMapping(
        mode="helper", helper="_tf_is_ascii_alphabetic_u8", ret_ty="bool",
        params=({"name": "b", "ty": "u8"},),
    ),
    "core::num::<impl u8>::to_ascii_lowercase": StdMapping(
        mode="helper", helper="_tf_u8_to_ascii_lowercase", ret_ty="u8",
        params=({"name": "b", "ty": "u8"},),
    ),
    "core::num::<impl u8>::to_ascii_uppercase": StdMapping(
        mode="helper", helper="_tf_u8_to_ascii_uppercase", ret_ty="u8",
        params=({"name": "b", "ty": "u8"},),
    ),
    # --- slice & Vec ---
    "core::slice::<impl [T]>::copy_from_slice": StdMapping(
        mode="helper", helper="_tf_copy_from_slice_u8", ret_ty="()",
        params=({"name": "dst", "ty": "&mut std::vec::Vec<u8>"}, {"name": "src", "ty": "std::vec::Vec<u8>"}),
    ),
    "core::slice::Join::join": StdMapping(
        mode="helper", helper="_tf_vec_str_join", ret_ty="str",
        params=({"name": "parts", "ty": "std::vec::Vec<std::string::String>"}, {"name": "sep", "ty": "&str"}),
    ),
    # --- Path / PathBuf ---
    "core::path::Path::new": StdMapping(mode="identity"),
    "core::path::PathBuf::from": StdMapping(mode="identity"),
    "core::path::Path::to_path_buf": StdMapping(mode="identity"),
    "core::path::Path::extension": StdMapping(
        mode="helper", helper="_tf_path_extension", ret_ty="std::option::Option<str>",
        params=({"name": "path", "ty": "&str"},),
    ),
    "core::path::Path::join": StdMapping(
        mode="helper", helper="_tf_path_join", ret_ty="str",
        params=({"name": "base", "ty": "&str"}, {"name": "child", "ty": "&str"}),
    ),
    "core::path::Path::exists": StdMapping(
        mode="helper", helper="_tf_path_exists", ret_ty="bool",
        params=({"name": "path", "ty": "&str"},),
        needs_effect="std.sys.Fs",
    ),
    "core::path::Path::is_file": StdMapping(
        mode="helper", helper="_tf_path_is_file", ret_ty="bool",
        params=({"name": "path", "ty": "&str"},),
        needs_effect="std.sys.Fs",
    ),
    # --- RangeInclusive ---
    "core::ops::range::RangeInclusive::new": StdMapping(
        mode="helper", helper="_tf_range_inclusive_new", ret_ty="RangeInclusiveU64",
        params=({"name": "start", "ty": "u64"}, {"name": "end", "ty": "u64"}),
    ),
    # --- Option / Result ---
    "core::option::Option::as_deref": StdMapping(mode="identity"),
    # --- integer endian & checked ops ---
    "core::num::<impl u64>::from_le_bytes": StdMapping(
        mode="helper", helper="_tf_u64_from_le_bytes", ret_ty="u64",
        params=({"name": "b", "ty": "std::vec::Vec<u8>"},),
    ),
    "core::num::<impl i64>::checked_add": StdMapping(
        mode="helper", helper="_tf_checked_add_i64", ret_ty="std::option::Option<i64>",
        params=({"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}),
    ),
    "core::num::<impl i64>::checked_sub": StdMapping(
        mode="helper", helper="_tf_checked_sub_i64", ret_ty="std::option::Option<i64>",
        params=({"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}),
    ),
    "core::num::<impl i64>::checked_mul": StdMapping(
        mode="helper", helper="_tf_checked_mul_i64", ret_ty="std::option::Option<i64>",
        params=({"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}),
    ),
    "core::num::<impl i64>::checked_div": StdMapping(
        mode="helper", helper="_tf_checked_div_i64", ret_ty="std::option::Option<i64>",
        params=({"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}),
    ),
    "core::num::<impl i64>::checked_rem": StdMapping(
        mode="helper", helper="_tf_checked_rem_i64", ret_ty="std::option::Option<i64>",
        params=({"name": "a", "ty": "i64"}, {"name": "b", "ty": "i64"}),
    ),
    "core::num::<impl i64>::checked_neg": StdMapping(
        mode="helper", helper="_tf_checked_neg_i64", ret_ty="std::option::Option<i64>",
        params=({"name": "a", "ty": "i64"},),
    ),
    # --- env / fs / process ---
    "core::env::args": StdMapping(
        mode="helper", helper="_tf_env_args", ret_ty="std::vec::Vec<std::string::String>",
        needs_effect="std.sys.Env",
    ),
    "core::fs::read_to_string": StdMapping(
        mode="helper", helper="_tf_fs_read_to_string",
        ret_ty="std::result::Result<std::string::String, std::string::String>",
        params=({"name": "path", "ty": "&str"},),
        needs_effect="std.sys.Fs",
    ),
    "core::fs::write": StdMapping(
        mode="helper", helper="_tf_fs_write",
        ret_ty="std::result::Result<(), std::string::String>",
        params=({"name": "path", "ty": "&str"}, {"name": "content", "ty": "&str"}),
        needs_effect="std.sys.Fs",
    ),
    "core::process::exit": StdMapping(
        mode="return_call", helper="_tf_exit_u8", ret_ty="u8",
        params=({"name": "code", "ty": "i32"},),
    ),
    "core::process::ExitCode::from": StdMapping(mode="identity"),
    "core::process::ExitCode::SUCCESS": StdMapping(mode="const", const_ty="u8", const_val="0"),
    "core::process::ExitCode::FAILURE": StdMapping(mode="const", const_ty="u8", const_val="1"),
    # --- U128 ---
    "core::num::<impl u128>::to_string": StdMapping(
        mode="helper", helper="_tf_u128_to_str", ret_ty="str",
        params=({"name": "a", "ty": "U128"},),
    ),
    # --- BTreeMap / BTreeSet ---
    "core::collections::btree_map::BTreeMap::new": StdMapping(
        mode="helper", helper="_tf_btreemap_ss_new", ret_ty="BTreeMapSS",
    ),
    "core::collections::btree_map::BTreeMap::insert": StdMapping(
        mode="helper", helper="_tf_btreemap_ss_insert", ret_ty="std::option::Option<str>",
        params=({"name": "m", "ty": "&mut BTreeMapSS"}, {"name": "k", "ty": "str"}, {"name": "v", "ty": "str"}),
    ),
    "core::collections::btree_map::BTreeMap::get": StdMapping(
        mode="helper", helper="_tf_btreemap_ss_get", ret_ty="std::option::Option<str>",
        params=({"name": "m", "ty": "BTreeMapSS"}, {"name": "k", "ty": "str"}),
    ),
    "core::collections::btree_map::BTreeMap::keys": StdMapping(
        mode="helper", helper="_tf_btreemap_ss_keys", ret_ty="std::vec::Vec<str>",
        params=({"name": "m", "ty": "BTreeMapSS"},),
    ),
    "core::collections::btree_set::BTreeSet::new": StdMapping(
        mode="helper", helper="_tf_btreeset_s_new", ret_ty="BTreeSetS",
    ),
    "core::collections::btree_set::BTreeSet::insert": StdMapping(
        mode="helper", helper="_tf_btreeset_s_insert", ret_ty="bool",
        params=({"name": "s", "ty": "&mut BTreeSetS"}, {"name": "v", "ty": "str"}),
    ),
    "core::collections::btree_set::BTreeSet::contains": StdMapping(
        mode="helper", helper="_tf_btreeset_s_contains", ret_ty="bool",
        params=({"name": "s", "ty": "BTreeSetS"}, {"name": "v", "ty": "str"}),
    ),
    # --- Metadata / Path / BufRead ---
    "core::fs::metadata": StdMapping(
        mode="helper", helper="_tf_fs_metadata",
        ret_ty="std::result::Result<_TfMetadata, std::string::String>",
        params=({"name": "path", "ty": "&str"},),
        needs_effect="std.sys.Fs",
    ),
    "core::path::Path::is_dir": StdMapping(
        mode="helper", helper="_tf_path_is_dir", ret_ty="bool",
        params=({"name": "path", "ty": "&str"},),
        needs_effect="std.sys.Fs",
    ),
    "core::path::Path::file_name": StdMapping(
        mode="helper", helper="_tf_path_file_name", ret_ty="std::option::Option<str>",
        params=({"name": "path", "ty": "&str"},),
    ),
    "core::io::BufRead::lines": StdMapping(
        mode="helper", helper="_tf_buf_lines", ret_ty="std::vec::Vec<str>",
        params=({"name": "s", "ty": "&str"},),
    ),
    "core::io::Error::to_string": StdMapping(mode="identity"),
}


def lookup_std(def_path: str) -> StdMapping | None:
    """Look up a Rust std/core/alloc item by canonical `def_path`."""
    if not def_path:
        return None
    key = _canon(def_path)
    if key in STD_TABLE:
        return STD_TABLE[key]
    return None


def parse_rust_std_blood(path: Path = RUST_STD_BLOOD) -> dict[str, str]:
    """Parse `rust_std.blood` into `{symbol_name: blood_source_block}`."""
    src = path.read_text(encoding="utf-8")
    blocks: dict[str, str] = {}
    lines = src.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^(?:pub\s+)?(?:fn|struct|enum)\s+([A-Za-z_][A-Za-z0-9_]*)\b", line)
        if not m:
            i += 1
            continue
        name = m.group(1)
        depth = line.count("{") - line.count("}")
        chunk = [line]
        i += 1
        while i < len(lines) and depth > 0:
            chunk.append(lines[i])
            depth += lines[i].count("{") - lines[i].count("}")
            i += 1
        blocks[name] = "\n".join(chunk)
    return blocks


def select_used_std_blocks(used_names: set[str], path: Path = RUST_STD_BLOOD) -> dict[str, str]:
    """Return only the `rust_std.blood` declarations transitively needed by `used_names`."""
    all_blocks = parse_rust_std_blood(path)
    selected: dict[str, str] = {}
    queue = [n for n in sorted(used_names) if n in all_blocks]
    while queue:
        cur = queue.pop(0)
        if cur in selected:
            continue
        body = all_blocks[cur]
        selected[cur] = body
        for candidate in all_blocks:
            if candidate not in selected and re.search(rf"\b{re.escape(candidate)}\b", body):
                queue.append(candidate)
    return selected
