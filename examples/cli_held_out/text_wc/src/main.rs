mod counter;
mod render;

use std::env;
use std::fs;
use std::io::{self, Read};
use std::process;

fn run() -> i32 {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.is_empty() || args.len() > 2 {
        eprintln!("usage: text_wc [-l|-w|-c] <file|->");
        return 2;
    }
    let (mode, path) = if args.len() == 2 {
        (args[0].as_str(), args[1].as_str())
    } else {
        ("", args[0].as_str())
    };
    if !mode.is_empty() && mode != "-l" && mode != "-w" && mode != "-c" {
        eprintln!("unknown flag: {}", mode);
        return 2;
    }
    let text = if path == "-" {
        let mut buf = String::new();
        if let Err(e) = io::stdin().read_to_string(&mut buf) {
            eprintln!("stdin error: {}", e);
            return 2;
        }
        buf
    } else {
        match fs::read_to_string(path) {
            Ok(t) => t,
            Err(e) => {
                eprintln!("cannot read {}: {}", path, e);
                return 2;
            }
        }
    };
    let c = counter::count_text(&text);
    println!("{}", render::format_counts(&c, mode));
    0
}

fn main() {
    process::exit(run());
}
