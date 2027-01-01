use crate::counter::Counts;

pub fn format_counts(c: &Counts, mode: &str) -> String {
    if mode == "-l" {
        format!("{}", c.lines)
    } else if mode == "-w" {
        format!("{}", c.words)
    } else if mode == "-c" {
        format!("{}", c.bytes)
    } else {
        format!("{} {} {}", c.lines, c.words, c.bytes)
    }
}
