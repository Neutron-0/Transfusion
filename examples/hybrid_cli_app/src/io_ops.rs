use std::fs;
use std::io::Write;

pub fn read_file_into(path: &str, out: &mut [u8]) -> i64 {
    let bytes = match fs::read(path) {
        Ok(b) => b,
        Err(_) => return -1,
    };
    if bytes.len() > out.len() {
        return -2;
    }
    out[..bytes.len()].copy_from_slice(&bytes);
    bytes.len() as i64
}

pub fn emit_report_file(
    path: &str,
    tier: i64,
    checksum: u64,
    digits: u64,
    is_bin: bool,
) -> i32 {
    let content = format!(
        "tier={}\nchecksum={}\ndigits={}\nbinary={}\n",
        tier, checksum, digits, is_bin
    );
    match fs::write(path, content.as_bytes()) {
        Ok(()) => 0,
        Err(_) => 1,
    }
}

pub fn print_line(msg: &str) -> i32 {
    let mut out = std::io::stdout().lock();
    if writeln!(out, "{}", msg).is_err() {
        return 1;
    }
    0
}

pub fn print_err(msg: &str) -> i32 {
    let mut err = std::io::stderr().lock();
    if writeln!(err, "{}", msg).is_err() {
        return 1;
    }
    0
}

// Intentionally unsafe-to-cross signatures (must be blocked by C-ABI gate):

pub fn read_metadata_result(path: &str) -> Result<String, std::io::Error> {
    fs::read_to_string(path)
}

pub fn format_owned_summary(tier: i64, checksum: u64) -> String {
    format!("tier={} checksum={}", tier, checksum)
}

pub unsafe fn raw_ptr_peek(p: *const u8) -> u8 {
    unsafe { *p }
}

pub fn generic_tag<T: std::fmt::Display>(x: T) -> i64 {
    let _ = format!("{}", x);
    1
}
