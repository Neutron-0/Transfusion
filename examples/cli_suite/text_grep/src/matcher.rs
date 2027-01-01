use crate::options::Options;

pub struct SearchResult {
    pub count: usize,
    pub output: String,
}

pub fn lower_ascii(s: &str) -> String {
    let mut out = String::new();
    for b in s.as_bytes() {
        if *b >= b'A' && *b <= b'Z' {
            out.push((*b + 32) as char);
        } else {
            out.push(*b as char);
        }
    }
    out
}

pub fn matches_line(line: &str, pattern: &str, ignore_case: bool, invert: bool) -> bool {
    let found = if ignore_case {
        lower_ascii(line).contains(&lower_ascii(pattern))
    } else {
        line.contains(pattern)
    };
    if invert {
        !found
    } else {
        found
    }
}

pub fn search_text(text: &str, opts: &Options) -> SearchResult {
    let mut count: usize = 0;
    let mut out = String::new();
    let mut line_no: usize = 0;

    for line in text.lines() {
        line_no += 1;
        if matches_line(line, &opts.pattern, opts.ignore_case, opts.invert) {
            count += 1;
            if !opts.count_only {
                if opts.line_numbers {
                    out.push_str(&format!("{}:{}\n", line_no, line));
                } else {
                    out.push_str(line);
                    out.push('\n');
                }
            }
        }
    }

    if opts.count_only {
        out.push_str(&format!("{}\n", count));
    }

    SearchResult { count, output: out }
}
