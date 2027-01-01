"""Blood effect analysis, Host wiring, and ownership post-passes for `transfusion convert`."""
from __future__ import annotations

import re

from .rust_cli_helpers import CLI_IO_HELPERS, STD_VALUE_HELPERS
from .std_table import select_used_std_blocks

EFFECT_MAP: dict[str, set[str]] = {
    "_tf_print": {"std.sys.Stdio"},
    "_tf_eprint": {"std.sys.Stdio"},
    "_tf_stdin_read_to_string": {"std.sys.Stdio"},
    "_tf_fs_read_to_string": {"std.sys.Fs"},
    "_tf_fs_write": {"std.sys.Fs"},
    "_tf_path_exists": {"std.sys.Fs"},
    "_tf_path_is_file": {"std.sys.Fs"},
    "std.os.args": {"std.sys.Env"},
}


def strip_stub_defs(blood_code: str) -> str:
    """Remove generated empty stub bodies for _tf_* helpers before appending real implementations."""
    lines = blood_code.splitlines()
    out: list[str] = []
    skip = False
    depth = 0
    for line in lines:
        if not skip and re.match(r"^(?:pub\s+)?fn\s+(?:port_)?_tf_[a-zA-Z0-9_]+\s*[<(]", line):
            skip = True
            depth = line.count("{") - line.count("}")
            if depth <= 0 and "{" in line:
                skip = False
            continue
        if skip:
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                skip = False
            continue
        out.append(line)
    return "\n".join(out)


def fix_port_prefixes(blood_code: str) -> str:
    """Remove rust_ir's `port_` prefix from our generic `_tf_*` helper and `std.os.args` references."""
    code = re.sub(r"\bport__tf_([a-zA-Z0-9_]+)\b", r"_tf_\1", blood_code)
    code = code.replace("port_std.os.args()", "std.os.args()")
    for h in ("_tf_stdin_read_to_string", "_tf_push_char", "_tf_vec_remove", "_tf_vec_pop_front"):
        code = re.sub(rf"\b{h}\((?!mut\s)", f"{h}(mut ", code)
    return code


def compute_effects(blood_code: str) -> dict[str, set[str]]:
    """Compute transitive Blood effect sets for every function in generated code."""
    fn_bodies: dict[str, str] = {}
    lines = blood_code.splitlines()
    cur_name: str | None = None
    cur_lines: list[str] = []
    depth = 0
    for line in lines:
        if cur_name is None:
            m = re.match(r"^(?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[<(]", line)
            if m:
                cur_name = m.group(1)
                cur_lines = [line]
                depth = line.count("{") - line.count("}")
                if depth <= 0 and "{" in line:
                    fn_bodies[cur_name] = "\n".join(cur_lines)
                    cur_name = None
        else:
            cur_lines.append(line)
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                fn_bodies[cur_name] = "\n".join(cur_lines)
                cur_name = None

    effects: dict[str, set[str]] = {n: set() for n in fn_bodies}
    for name, body in fn_bodies.items():
        for callee, effs in EFFECT_MAP.items():
            if callee in body:
                effects[name].update(effs)

    changed = True
    while changed:
        changed = False
        for name, body in fn_bodies.items():
            for other, o_effs in effects.items():
                if other != name and o_effs and re.search(rf"\b{re.escape(other)}\s*\(", body):
                    before = len(effects[name])
                    effects[name].update(o_effs)
                    if len(effects[name]) > before:
                        changed = True
    return effects


def inject_effects_and_host(blood_code: str, effects: dict[str, set[str]]) -> str:
    """Annotate functions with `needs { ... }` and wrap main() body in `provide { std.sys.Host }`."""
    out_lines: list[str] = []
    in_main = False
    main_depth = 0
    main_opened = False
    for line in blood_code.splitlines():
        m = re.match(r"^((?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[<(].*?)(\s*\{)\s*$", line)
        if m and not in_main:
            head, name, brace = m.group(1), m.group(2), m.group(3)
            effs = sorted(effects.get(name) or set())
            if name in ("main", "port_main"):
                in_main = True
                main_depth = 1
                main_opened = True
                out_lines.append("pub fn main() -> u8 {")
                out_lines.append("    provide { std.sys.Host } {")
                continue
            if effs and "needs {" not in head:
                line = f"{head} needs {{ {', '.join(effs)} }}{brace}"
        if in_main and main_opened:
            main_depth += line.count("{") - line.count("}")
            if main_depth <= 0:
                out_lines.append("    }")
                out_lines.append("}")
                in_main = False
                main_opened = False
                continue
            out_lines.append("    " + line)
            continue
        out_lines.append(line)
    return "\n".join(out_lines)


def _split_top_level_args(s: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            cur.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            cur.append(ch)
        elif ch in "([{<":
            depth += 1
            cur.append(ch)
        elif ch in ")]}>":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


def annotate_mut_call_sites(blood_code: str) -> str:
    """Generically insert `mut ` at call sites for any function parameter declared `mut`."""
    mut_params: dict[str, set[int]] = {}
    for m in re.finditer(r"(?m)^(?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)", blood_code):
        fname, params_str = m.group(1), m.group(2)
        if not params_str.strip():
            continue
        parts = [p.strip() for p in _split_top_level_args(params_str)]
        idxs = {i for i, p in enumerate(parts) if p.startswith("mut ")}
        if idxs:
            mut_params[fname] = idxs

    if not mut_params:
        return blood_code

    out_lines: list[str] = []
    for line in blood_code.splitlines():
        if re.match(r"^(?:pub\s+)?fn\s+", line):
            out_lines.append(line)
            continue
        for fname, idxs in mut_params.items():
            pos = 0
            while True:
                m = re.search(rf"\b{re.escape(fname)}\(", line[pos:])
                if not m:
                    break
                start = pos + m.end()
                depth = 1
                i = start
                while i < len(line) and depth > 0:
                    if line[i] == "(":
                        depth += 1
                    elif line[i] == ")":
                        depth -= 1
                    i += 1
                if depth != 0:
                    break
                args = _split_top_level_args(line[start:i - 1])
                changed = False
                for idx in idxs:
                    if idx < len(args):
                        stripped = args[idx].lstrip()
                        if stripped and not stripped.startswith("mut ") and not stripped.startswith("move "):
                            lead = args[idx][:len(args[idx]) - len(stripped)]
                            args[idx] = f"{lead}mut {stripped}"
                            changed = True
                if changed:
                    new_args = ",".join(args)
                    line = line[:start] + new_args + line[i - 1:]
                    pos = start + len(new_args) + 1
                else:
                    pos = i
        out_lines.append(line)
    return "\n".join(out_lines)


def relax_borrowed_str_moves(blood_code: str) -> str:
    """For Rust `&str` params lowered as `move p: str`, relax to borrowed `p: str` at signature and call sites."""
    move_str_params: dict[str, set[int]] = {}
    new_lines: list[str] = []
    for line in blood_code.splitlines():
        m = re.match(r"^((?:pub\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:<[^>]*>)?\s*\()([^)]*)(\).*)$", line)
        if m:
            prefix, fname, params_str, suffix = m.group(1), m.group(2), m.group(3), m.group(4)
            parts = [p.strip() for p in params_str.split(",")] if params_str.strip() else []
            idxs: set[int] = set()
            for i, p in enumerate(parts):
                if re.match(r"^move\s+[a-zA-Z_][a-zA-Z0-9_]*\s*:\s*str\s*$", p):
                    parts[i] = p[len("move "):]
                    idxs.add(i)
            if idxs:
                move_str_params[fname] = idxs
                line = f"{prefix}{', '.join(parts)}{suffix}"
        new_lines.append(line)

    if not move_str_params:
        return "\n".join(new_lines)

    out_lines: list[str] = []
    for line in new_lines:
        if re.match(r"^(?:pub\s+)?fn\s+", line):
            out_lines.append(line)
            continue
        for fname, idxs in move_str_params.items():
            pos = 0
            while True:
                m = re.search(rf"\b{re.escape(fname)}\(", line[pos:])
                if not m:
                    break
                start = pos + m.end()
                depth = 1
                i = start
                while i < len(line) and depth > 0:
                    if line[i] == "(":
                        depth += 1
                    elif line[i] == ")":
                        depth -= 1
                    i += 1
                if depth != 0:
                    break
                args = _split_top_level_args(line[start:i - 1])
                changed = False
                for idx in idxs:
                    if idx < len(args):
                        stripped = args[idx].lstrip()
                        if stripped.startswith("move "):
                            lead = args[idx][:len(args[idx]) - len(stripped)]
                            args[idx] = f"{lead}{stripped[len('move '):]}"
                            changed = True
                if changed:
                    new_args = ",".join(args)
                    line = line[:start] + new_args + line[i - 1:]
                    pos = start + len(new_args) + 1
                else:
                    pos = i
        out_lines.append(line)
    return "\n".join(out_lines)


def fix_ownership_patterns(blood_code: str) -> str:
    """Fix generic Blood ownership patterns when lowering Rust &str / Vec indexing."""
    lines = blood_code.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*let\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*_col\[_idx\])\s*$", ln)
        if m:
            vname = m.group(2)
            window = "\n".join(lines[i + 1:i + 8])
            if re.search(rf"(?:\bmove\s+{re.escape(vname)}\b|\.push\([^)]*\b{re.escape(vname)}\b)", window):
                lines[i] = f"{m.group(1)}.clone()"
    blood_code = "\n".join(lines)
    blood_code = re.sub(
        r"(\.push\(\s*)move\s+([a-zA-Z_][a-zA-Z0-9_]*)(\s*\))",
        r"\1\2.clone()\3",
        blood_code,
    )
    blood_code = re.sub(
        r"^(\s*[a-zA-Z_][a-zA-Z0-9_]*\[[^\]]+\]\s*=\s*)([a-zA-Z_][a-zA-Z0-9_]*)(\s*)$",
        r"\1\2.clone()\3",
        blood_code,
        flags=re.MULTILINE,
    )
    return blood_code


def assemble_blood_program(lowered_code: str, used_helpers: set[str]) -> str:
    """Combine lowered user code, needed generic helpers, and Blood Host effect wiring."""
    body = strip_stub_defs(lowered_code)
    body = body.replace("_tf_env_args()", "std.os.args()")
    body = fix_port_prefixes(body)
    helper_blocks: list[str] = []
    emitted_names: set[str] = set()
    std_blocks = select_used_std_blocks(used_helpers)
    for name, src in std_blocks.items():
        helper_blocks.append(src)
        emitted_names.add(name)
    for name in sorted(used_helpers):
        if name in emitted_names:
            continue
        if name in CLI_IO_HELPERS:
            helper_blocks.append(CLI_IO_HELPERS[name])
            emitted_names.add(name)
        elif name in STD_VALUE_HELPERS:
            helper_blocks.append(STD_VALUE_HELPERS[name])
            emitted_names.add(name)
    combined = "\n\n".join(helper_blocks + [body]).strip() + "\n"
    combined = relax_borrowed_str_moves(combined)
    combined = annotate_mut_call_sites(combined)
    combined = fix_ownership_patterns(combined)
    effects = compute_effects(combined)
    return inject_effects_and_host(combined, effects) + "\n"
