mod eval;
mod format;
mod token;

use std::env;
use std::io::{self, Read};
use std::process;

fn eval_one(expr: &str) -> Result<i64, String> {
    let tokens = token::tokenize(expr)?;
    eval::eval_tokens(&tokens)
}

fn run() -> i32 {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.is_empty() {
        eprintln!("usage: expr_calc <expr> | --stdin");
        return 2;
    }

    if args[0] == "--stdin" {
        let mut buf = String::new();
        if let Err(e) = io::stdin().read_to_string(&mut buf) {
            eprintln!("error: {}", e);
            return 2;
        }
        let mut exit_code = 0;
        for line in buf.lines() {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            match eval_one(trimmed) {
                Ok(v) => println!("{}", format::format_result(v)),
                Err(msg) => {
                    eprintln!("{}", format::format_error(&msg));
                    exit_code = 1;
                }
            }
        }
        return exit_code;
    }

    let expr = args[0].as_str();
    match eval_one(expr) {
        Ok(v) => {
            println!("{}", format::format_result(v));
            0
        }
        Err(msg) => {
            eprintln!("{}", format::format_error(&msg));
            1
        }
    }
}

fn main() {
    process::exit(run());
}
