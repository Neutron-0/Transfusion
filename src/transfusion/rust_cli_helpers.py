"""Generic Blood stdlib & CLI runtime helpers for whole-program conversion."""
from __future__ import annotations

# Pure, generic Blood helpers emitted only when referenced by converted code.
# Contains zero app-specific or function-specific logic.

CLI_IO_HELPERS: dict[str, str] = {
    "_tf_print": """fn _tf_print(s: str) needs { std.sys.Stdio } {
    let _ = try { std.sys.Stdio.write_out(std.bytes.of_str(s))?; } catch { _ => {} };
}""",
    "_tf_eprint": """fn _tf_eprint(s: str) needs { std.sys.Stdio } {
    let n = s.len();
    if n > 0u64 && s.byte(n - 1u64) == 10u8 {
        std.sys.Stdio.eprintln(s[0u64..(n - 1u64)]);
    } else {
        std.sys.Stdio.eprintln(s);
    }
}""",
    "_tf_stdin_read_to_string": """fn _tf_stdin_read_to_string(mut buf: str) -> Result<u64, str> needs { std.sys.Stdio } {
    let bytes = try { std.sys.Stdio.read_all_bytes(16777216u64)? } catch { e => { return .Err { error: "stdin read error" }; } };
    let text = try { bytes.to_str()? } catch { _ => { return .Err { error: "stream did not contain valid UTF-8" }; } };
    let added = text.len();
    buf.push(text);
    .Ok { value: added }
}""",
    "_tf_fs_read_to_string": """fn _tf_fs_read_to_string(path: str) -> Result<str, str> needs { std.sys.Fs } {
    try {
        let text = std.sys.Fs.read_text(path)?;
        .Ok { value: text }
    } catch {
        std.sys.IoError { .. } => .Err { error: "No such file or directory (os error 2)" }
        std.Malformed { .. } => .Err { error: "stream did not contain valid UTF-8" }
    }
}""",
    "_tf_fs_write": """fn _tf_fs_write(path: str, content: str) -> Result<(), str> needs { std.sys.Fs } {
    try {
        std.sys.write_text(path, content)?;
        .Ok { value: () }
    } catch {
        std.sys.IoError { .. } => .Err { error: "cannot write file" }
    }
}""",
    "_tf_exit_u8": """fn _tf_exit_u8(code: i32) -> u8 {
    let wrapped = code & 255i32;
    wrapped.to_u8()
}""",
}

STD_VALUE_HELPERS: dict[str, str] = {
    "_tf_push_char": """fn _tf_push_char(mut s: str, ch: u32) {
    let b = std.bytes.Bytes.new();
    if ch <= 127u32 {
        b.push_byte(ch.to_u8());
    } else if ch <= 2047u32 {
        b.push_byte((192u32 | (ch >> 6u32)).to_u8());
        b.push_byte((128u32 | (ch & 63u32)).to_u8());
    } else if ch <= 65535u32 {
        b.push_byte((224u32 | (ch >> 12u32)).to_u8());
        b.push_byte((128u32 | ((ch >> 6u32) & 63u32)).to_u8());
        b.push_byte((128u32 | (ch & 63u32)).to_u8());
    } else {
        b.push_byte((240u32 | (ch >> 18u32)).to_u8());
        b.push_byte((128u32 | ((ch >> 12u32) & 63u32)).to_u8());
        b.push_byte((128u32 | ((ch >> 6u32) & 63u32)).to_u8());
        b.push_byte((128u32 | (ch & 63u32)).to_u8());
    }
    let ch_s = try { b.to_str()? } catch { _ => "" };
    s.push(ch_s);
}""",
    "_tf_split_char": """fn _tf_split_char(s: str, sep: u32) -> Vec<str> {
    let out: Vec<str> = Vec.new();
    let sep_b = std.bytes.Bytes.new();
    if sep <= 127u32 {
        sep_b.push_byte(sep.to_u8());
    } else {
        sep_b.push_byte(0u8);
    }
    let sep_s = try { sep_b.to_str()? } catch { _ => "" };
    let parts = s.split(sep_s);
    let i: u64 = 0u64;
    while i < parts.len() {
        out.push(parts[i].clone());
        i = i + 1u64;
    }
    out
}""",
    "_tf_vec_remove": """fn _tf_vec_remove<T: std.Clone>(mut v: Vec<T>, idx: u64) -> T {
    let n = v.len();
    let tail: Vec<T> = Vec.new();
    let target_pops = n - 1u64 - idx;
    let k: u64 = 0u64;
    while k < target_pops {
        let item = try { v.pop()? } catch { _ => { return v[0u64].clone(); } };
        tail.push(item);
        k = k + 1u64;
    }
    let removed = try { v.pop()? } catch { _ => { return v[0u64].clone(); } };
    while tail.len() > 0u64 {
        let item = try { tail.pop()? } catch { _ => { return removed; } };
        v.push(item);
    }
    removed
}""",
    "_tf_vec_pop_front": """fn _tf_vec_pop_front<T: std.Clone>(mut v: Vec<T>) -> Option<T> {
    if v.len() == 0u64 {
        return .None;
    }
    .Some { value: _tf_vec_remove(mut v, 0u64) }
}""",
    "_tf_checked_add_i64": """fn _tf_checked_add_i64(a: i64, b: i64) -> Option<i64> {
    let max_i: i64 = 9223372036854775807i64;
    let min_i: i64 = -9223372036854775807i64 - 1i64;
    if b > 0i64 && a > max_i - b { return .None; }
    if b < 0i64 && a < min_i - b { return .None; }
    .Some { value: a + b }
}""",
    "_tf_checked_sub_i64": """fn _tf_checked_sub_i64(a: i64, b: i64) -> Option<i64> {
    let max_i: i64 = 9223372036854775807i64;
    let min_i: i64 = -9223372036854775807i64 - 1i64;
    if b < 0i64 && a > max_i + b { return .None; }
    if b > 0i64 && a < min_i + b { return .None; }
    .Some { value: a - b }
}""",
    "_tf_checked_mul_i64": """fn _tf_checked_mul_i64(a: i64, b: i64) -> Option<i64> {
    let max_i: i64 = 9223372036854775807i64;
    let min_i: i64 = -9223372036854775807i64 - 1i64;
    if a == 0i64 || b == 0i64 { return .Some { value: 0i64 }; }
    if a == -1i64 && b == min_i { return .None; }
    if b == -1i64 && a == min_i { return .None; }
    if a > 0i64 && b > 0i64 && a > max_i / b { return .None; }
    if a > 0i64 && b < 0i64 && b < min_i / a { return .None; }
    if a < 0i64 && b > 0i64 && a < min_i / b { return .None; }
    if a < 0i64 && b < 0i64 && a < max_i / b { return .None; }
    .Some { value: a * b }
}""",
    "_tf_checked_div_i64": """fn _tf_checked_div_i64(a: i64, b: i64) -> Option<i64> {
    let min_i: i64 = -9223372036854775807i64 - 1i64;
    if b == 0i64 { return .None; }
    if a == min_i && b == -1i64 { return .None; }
    .Some { value: a / b }
}""",
    "_tf_checked_rem_i64": """fn _tf_checked_rem_i64(a: i64, b: i64) -> Option<i64> {
    let min_i: i64 = -9223372036854775807i64 - 1i64;
    if b == 0i64 { return .None; }
    if a == min_i && b == -1i64 { return .None; }
    .Some { value: a % b }
}""",
    "_tf_checked_neg_i64": """fn _tf_checked_neg_i64(a: i64) -> Option<i64> {
    let min_i: i64 = -9223372036854775807i64 - 1i64;
    if a == min_i { return .None; }
    .Some { value: -a }
}""",
}
