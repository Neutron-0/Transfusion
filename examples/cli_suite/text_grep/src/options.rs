#[derive(Clone, Debug)]
pub struct Options {
    pub ignore_case: bool,
    pub count_only: bool,
    pub line_numbers: bool,
    pub invert: bool,
    pub pattern: String,
    pub path: String,
}

pub fn parse_args(args: &[String]) -> Result<Options, String> {
    let mut ignore_case = false;
    let mut count_only = false;
    let mut line_numbers = false;
    let mut invert = false;
    let mut positional: Vec<String> = Vec::new();

    for arg in args {
        if arg == "-i" || arg == "--ignore-case" {
            ignore_case = true;
        } else if arg == "-c" || arg == "--count" {
            count_only = true;
        } else if arg == "-n" || arg == "--line-number" {
            line_numbers = true;
        } else if arg == "-v" || arg == "--invert" {
            invert = true;
        } else if arg == "-h" || arg == "--help" {
            return Err(String::from("usage: text_grep [-i] [-c] [-n] [-v] <pattern> <file|->"));
        } else if arg.starts_with('-') && arg != "-" {
            return Err(format!("unknown flag: {}", arg));
        } else {
            positional.push(arg.clone());
        }
    }

    if positional.len() != 2 {
        return Err(String::from("usage: text_grep [-i] [-c] [-n] [-v] <pattern> <file|->"));
    }

    Ok(Options {
        ignore_case,
        count_only,
        line_numbers,
        invert,
        pattern: positional[0].clone(),
        path: positional[1].clone(),
    })
}
