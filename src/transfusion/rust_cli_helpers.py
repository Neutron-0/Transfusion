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
    "_tf_path_exists": """fn _tf_path_exists(path: str) -> bool needs { std.sys.Fs } {
    try {
        let _ = std.sys.Fs.read_text(path)?;
        true
    } catch {
        std.sys.IoError { .. } => false
        std.Malformed { .. } => true
    }
}""",
}

STD_VALUE_HELPERS: dict[str, str] = {
    "_tf_copy_from_slice_u8": """fn _tf_copy_from_slice_u8(mut dst: [u8], src: [u8]) {
    let dn = dst.len();
    let sn = src.len();
    if dn != sn {
        assert(false);
    }
    let i: u64 = 0u64;
    while i < dn {
        dst[i] = src[i];
        i = i + 1u64;
    }
}""",
    "_tf_copy_from_slice_u64": """fn _tf_copy_from_slice_u64(mut dst: [u64], src: [u64]) {
    let dn = dst.len();
    let sn = src.len();
    if dn != sn {
        assert(false);
    }
    let i: u64 = 0u64;
    while i < dn {
        dst[i] = src[i];
        i = i + 1u64;
    }
}""",
    "_tf_str_split_once": """fn _tf_str_split_once(s: str, pat: str) -> Option<(str, str)> {
    let sn = s.len();
    let pn = pat.len();
    if pn == 0u64 {
        return .Some { value: ("", s.clone()) };
    }
    if pn > sn {
        return .None;
    }
    let limit = sn - pn;
    let i: u64 = 0u64;
    while i <= limit {
        if s[i..(i + pn)] == pat {
            return .Some { value: (s[0u64..i].clone(), s[(i + pn)..sn].clone()) };
        }
        i = i + 1u64;
    }
    .None
}""",
    "_tf_vec_str_join": """fn _tf_vec_str_join(parts: Vec<str>, sep: str) -> str {
    let out = "";
    let n = parts.len();
    let i: u64 = 0u64;
    while i < n {
        if i > 0u64 {
            out.push(sep);
        }
        out.push(parts[i]);
        i = i + 1u64;
    }
    out
}""",
    "_tf_str_to_ascii_lowercase": """fn _tf_str_to_ascii_lowercase(s: str) -> str {
    let b = std.bytes.Bytes.new();
    let n = s.len();
    let i: u64 = 0u64;
    while i < n {
        let c = s.byte(i);
        if c >= 65u8 && c <= 90u8 {
            b.push_byte(c + 32u8);
        } else {
            b.push_byte(c);
        }
        i = i + 1u64;
    }
    try { b.to_str()? } catch { _ => "" }
}""",
    "_tf_is_ascii_hexdigit": """fn _tf_is_ascii_hexdigit(ch: u32) -> bool {
    (ch >= 48u32 && ch <= 57u32)
        || (ch >= 65u32 && ch <= 70u32)
        || (ch >= 97u32 && ch <= 102u32)
}""",
    "_tf_str_chars": """fn _tf_str_chars(s: str) -> Vec<u32> {
    let out: Vec<u32> = Vec.new();
    let n = s.len();
    let i: u64 = 0u64;
    while i < n {
        let b0 = s.byte(i);
        if b0 < 128u8 {
            out.push(b0.to_u32());
            i = i + 1u64;
        } else if (b0 & 224u8) == 192u8 && i + 1u64 < n {
            let b1 = s.byte(i + 1u64);
            let cp = ((b0 & 31u8).to_u32() << 6u32) | (b1 & 63u8).to_u32();
            out.push(cp);
            i = i + 2u64;
        } else if (b0 & 240u8) == 224u8 && i + 2u64 < n {
            let b1 = s.byte(i + 1u64);
            let b2 = s.byte(i + 2u64);
            let cp = ((b0 & 15u8).to_u32() << 12u32)
                | ((b1 & 63u8).to_u32() << 6u32)
                | (b2 & 63u8).to_u32();
            out.push(cp);
            i = i + 3u64;
        } else if (b0 & 248u8) == 240u8 && i + 3u64 < n {
            let b1 = s.byte(i + 1u64);
            let b2 = s.byte(i + 2u64);
            let b3 = s.byte(i + 3u64);
            let cp = ((b0 & 7u8).to_u32() << 18u32)
                | ((b1 & 63u8).to_u32() << 12u32)
                | ((b2 & 63u8).to_u32() << 6u32)
                | (b3 & 63u8).to_u32();
            out.push(cp);
            i = i + 4u64;
        } else {
            out.push(65533u32);
            i = i + 1u64;
        }
    }
    out
}""",
    "_tf_path_extension": """fn _tf_path_extension(p: str) -> Option<str> {
    try {
        let ext = std.path.extension(p)?;
        .Some { value: ext }
    } catch {
        std.NotFound { .. } => .None
    }
}""",
    "_tf_u64_from_le_bytes": """fn _tf_u64_from_le_bytes(b: [u8]) -> u64 {
    b[0u64].to_u64()
        | (b[1u64].to_u64() << 8u64)
        | (b[2u64].to_u64() << 16u64)
        | (b[3u64].to_u64() << 24u64)
        | (b[4u64].to_u64() << 32u64)
        | (b[5u64].to_u64() << 40u64)
        | (b[6u64].to_u64() << 48u64)
        | (b[7u64].to_u64() << 56u64)
}""",
    "_tf_str_bytes": """fn _tf_str_bytes(s: str) -> Vec<u8> {
    let out: Vec<u8> = Vec.new();
    let n = s.len();
    let i: u64 = 0u64;
    while i < n {
        out.push(s.byte(i));
        i = i + 1u64;
    }
    out
}""",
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
    "_tf_checked_add_u64": """fn _tf_checked_add_u64(a: u64, b: u64) -> Option<u64> {
    let max_u: u64 = 18446744073709551615u64;
    if a > max_u - b { return .None; }
    .Some { value: a + b }
}""",
    "_tf_checked_sub_u64": """fn _tf_checked_sub_u64(a: u64, b: u64) -> Option<u64> {
    if a < b { return .None; }
    .Some { value: a - b }
}""",
    "_tf_checked_mul_u64": """fn _tf_checked_mul_u64(a: u64, b: u64) -> Option<u64> {
    let max_u: u64 = 18446744073709551615u64;
    if a == 0u64 || b == 0u64 { return .Some { value: 0u64 }; }
    if a > max_u / b { return .None; }
    .Some { value: a * b }
}""",
    "_tf_checked_div_u64": """fn _tf_checked_div_u64(a: u64, b: u64) -> Option<u64> {
    if b == 0u64 { return .None; }
    .Some { value: a / b }
}""",
    "_tf_checked_rem_u64": """fn _tf_checked_rem_u64(a: u64, b: u64) -> Option<u64> {
    if b == 0u64 { return .None; }
    .Some { value: a % b }
}""",
}
