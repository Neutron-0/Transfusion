mod agg;
mod parser;

use std::env;
use std::fs;
use std::io::{self, Read};
use std::process;

fn run() -> i32 {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() != 2 {
        eprintln!("usage: csv_summary <file|-> <col_index>");
        return 2;
    }
    let col: usize = match args[1].parse() {
        Ok(v) => v,
        Err(_) => {
            eprintln!("invalid column index");
            return 2;
        }
    };
    let text = if args[0] == "-" {
        let mut buf = String::new();
        if let Err(e) = io::stdin().read_to_string(&mut buf) {
            eprintln!("stdin error: {}", e);
            return 2;
        }
        buf
    } else {
        match fs::read_to_string(&args[0]) {
            Ok(t) => t,
            Err(e) => {
                eprintln!("cannot read {}: {}", args[0], e);
                return 2;
            }
        }
    };

    let mut values: Vec<i64> = Vec::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        match parser::parse_row(trimmed, col) {
            Ok(v) => values.push(v),
            Err(msg) => {
                eprintln!("error: {}", msg);
                return 1;
            }
        }
    }
    let s = agg::summarize(&values);
    println!("{}", agg::format_summary(&s));
    0
}

fn main() {
    process::exit(run());
}
