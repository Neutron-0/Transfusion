# Blood 0.0.25 CLI I/O Probes

All probes executed inside `--network=none` Docker (`tf-sandbox-clean:latest`, `blood 0.0.25`) using `provide { std.sys.Host } { ... }` and `pub fn main() -> u8`.

| Capability | Blood API | Verified Behavior | Crucial Parity Note vs Rust |
| --- | --- | --- | --- |
| **Args** | `std.os.args() -> Vec<str>` | Returns `["alpha", "beta"]` for `bin alpha beta` | **Omits `argv[0]`** (unlike `std::env::args()` which includes program name). Lowering `env::args().skip(1).collect()` maps directly to `std.os.args()`. |
| **Stdout (exact)** | `std.sys.Stdio.write_out(std.bytes.of_str(s))?` | `OUT1OUT2\n` verbatim, no extra newline | Must be wrapped in `try { ... } catch { _ => {} }` if ignoring write error. |
| **Stderr (line)** | `std.sys.Stdio.eprintln(s)` | `ERR1\nERR2\n` to stderr | Does not require `std.os.Libc` or `.Ffi` capability. |
| **Stdin (read all)** | `std.sys.Stdio.read_all_bytes(1048576u64)?.to_str()?` | Reads `"line1\nline2"` verbatim (no trailing newline added) | Raises `std.sys.IoError` on I/O failure or `std.Malformed` on invalid UTF-8. |
| **File read (ok)** | `std.sys.Fs.read_text(path)?` | Returns file contents verbatim | Raises `std.sys.IoError` (missing/unreadable) or `std.Malformed` (invalid UTF-8). |
| **File read (missing)** | `try { std.sys.Fs.read_text(p)? } catch { e => ... }` | Caught cleanly, exited `2` with stderr message | Note: OS error message text may differ slightly from Rust `std::io::Error` Display; recorded explicitly. |
| **File write** | `std.sys.write_text(path, content)?` | Writes exact UTF-8 bytes | Raises `std.sys.IoError` on failure. |
| **Exit code** | `pub fn main() -> u8` | Returning `7u8` exits with process code `7` | No `std.os.Libc` needed. Negative `i32` exit codes wrap mod 256 (`(code & 255).to_u8()`). |

**Syntax notes for Blood 0.0.25:**
- Locals use `let` (not `let mut`).
- `try { ... }` only catches failures raised with `?` or `fail` inside the block.
- `std.os.print` / `std.os.eprint` require `.Ffi` capability (`std.os.Libc`), whereas `std.sys.Stdio` / `std.sys.Fs` / `std.os.args` work inside `provide { std.sys.Host }` with no extra capabilities.
