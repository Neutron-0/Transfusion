pub fn parse_row(line: &str, col: usize) -> Result<i64, String> {
    let mut fields: Vec<&str> = Vec::new();
    for f in line.split(',') {
        fields.push(f);
    }
    if col >= fields.len() {
        return Err(String::from("column out of range"));
    }
    fields[col]
        .trim()
        .parse::<i64>()
        .map_err(|_| String::from("invalid integer"))
}
