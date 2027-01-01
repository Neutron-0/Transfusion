#[derive(Clone, Debug)]
pub struct Record {
    pub id: String,
    pub name: String,
    pub score: i64,
}

pub fn format_record(rec: &Record) -> String {
    format!("{}\t{}\t{}", rec.id, rec.name, rec.score)
}

pub fn parse_record(line: &str) -> Result<Record, String> {
    let mut parts: Vec<&str> = Vec::new();
    for p in line.split('\t') {
        parts.push(p);
    }
    if parts.len() != 3 {
        return Err(String::from("invalid record line"));
    }
    if parts[0].is_empty() {
        return Err(String::from("empty record id"));
    }
    let score: i64 = parts[2]
        .parse()
        .map_err(|_| String::from("invalid score"))?;
    Ok(Record {
        id: parts[0].to_string(),
        name: parts[1].to_string(),
        score,
    })
}
