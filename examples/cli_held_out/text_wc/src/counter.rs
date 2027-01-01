pub struct Counts {
    pub lines: usize,
    pub words: usize,
    pub bytes: usize,
}

pub fn count_text(text: &str) -> Counts {
    let mut lines: usize = 0;
    let mut words: usize = 0;
    let bytes = text.len();
    let mut in_word = false;

    for b in text.as_bytes() {
        if *b == b'\n' {
            lines += 1;
        }
        if *b == b' ' || *b == b'\t' || *b == b'\r' || *b == b'\n' {
            in_word = false;
        } else if !in_word {
            in_word = true;
            words += 1;
        }
    }

    Counts { lines, words, bytes }
}
