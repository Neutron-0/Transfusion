use std::env;
use std::process;
use textstat::io_ops;
use textstat::scoring;

const FNV_OFFSET: u64 = 14695981039346656037u64;
const MAX_BUF: usize = 65536;

fn run(args: &[String]) -> i32 {
    if args.is_empty() {
        io_ops::print_err("usage: textstat <score|scan|report> ...");
        return 2;
    }
    match args[0].as_str() {
        "score" => {
            if args.len() != 3 {
                io_ops::print_err("usage: textstat score <n> <limit>");
                return 2;
            }
            let n: i64 = match args[1].parse() {
                Ok(v) => v,
                Err(_) => {
                    io_ops::print_err("error: invalid score");
                    return 2;
                }
            };
            let limit: i64 = match args[2].parse() {
                Ok(v) => v,
                Err(_) => {
                    io_ops::print_err("error: invalid limit");
                    return 2;
                }
            };
            if !scoring::is_valid_limit(limit) {
                io_ops::print_err("error: limit out of range (1..=10000)");
                return 2;
            }
            let clamped = scoring::clamp_score(n, limit);
            let tier = scoring::classify_score(clamped);
            let line = format!("clamped={} tier={}", clamped, tier);
            io_ops::print_line(&line);
            0
        }
        "scan" => {
            if args.len() != 2 {
                io_ops::print_err("usage: textstat scan <file>");
                return 2;
            }
            let mut buf = vec![0u8; MAX_BUF];
            let n = io_ops::read_file_into(&args[1], &mut buf);
            if n < 0 {
                if n == -2 {
                    io_ops::print_err("error: file too large");
                } else {
                    io_ops::print_err("error: failed to read file");
                }
                return 1;
            }
            let data = &buf[..n as usize];
            let mut h = FNV_OFFSET;
            for &b in data {
                h = scoring::checksum_step(h, b);
            }
            let digits = scoring::count_ascii_digits(data);
            let is_bin = scoring::is_binary_header(data);
            let tier = scoring::classify_score(digits as i64);
            let line = format!(
                "tier={} checksum={} digits={} binary={}",
                tier, h, digits, is_bin
            );
            io_ops::print_line(&line);
            0
        }
        "report" => {
            if args.len() != 3 {
                io_ops::print_err("usage: textstat report <in_file> <out_file>");
                return 2;
            }
            let mut buf = vec![0u8; MAX_BUF];
            let n = io_ops::read_file_into(&args[1], &mut buf);
            if n < 0 {
                if n == -2 {
                    io_ops::print_err("error: file too large");
                } else {
                    io_ops::print_err("error: failed to read file");
                }
                return 1;
            }
            let data = &buf[..n as usize];
            let mut h = FNV_OFFSET;
            for &b in data {
                h = scoring::checksum_step(h, b);
            }
            let digits = scoring::count_ascii_digits(data);
            let is_bin = scoring::is_binary_header(data);
            let tier = scoring::classify_score(digits as i64);
            if io_ops::emit_report_file(&args[2], tier, h, digits, is_bin) != 0 {
                io_ops::print_err("error: failed to write report");
                return 1;
            }
            io_ops::print_line("report written");
            0
        }
        _ => {
            io_ops::print_err("error: unknown command");
            2
        }
    }
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    process::exit(run(&args));
}
