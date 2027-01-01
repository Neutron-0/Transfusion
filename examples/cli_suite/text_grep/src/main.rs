mod io_util;
mod matcher;
mod options;

use std::env;
use std::process;

fn run() -> i32 {
    let args: Vec<String> = env::args().skip(1).collect();
    let opts = match options::parse_args(&args) {
        Ok(o) => o,
        Err(msg) => {
            eprintln!("{}", msg);
            return 2;
        }
    };

    let content = match io_util::read_input(&opts.path) {
        Ok(text) => text,
        Err(msg) => {
            eprintln!("{}", msg);
            return 2;
        }
    };

    let res = matcher::search_text(&content, &opts);
    print!("{}", res.output);
    if res.count > 0 {
        0
    } else {
        1
    }
}

fn main() {
    process::exit(run());
}
