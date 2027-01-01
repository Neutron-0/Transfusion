use std::fs;
use crate::record::{self, Record};

pub fn load_records(path: &str) -> Result<Vec<Record>, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("cannot read {}: {}", path, e))?;
    let mut items: Vec<Record> = Vec::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let rec = record::parse_record(trimmed)?;
        items.push(rec);
    }
    Ok(items)
}

pub fn save_records(path: &str, records: &[Record]) -> Result<(), String> {
    let mut out = String::new();
    for rec in records {
        out.push_str(&record::format_record(rec));
        out.push('\n');
    }
    fs::write(path, out).map_err(|e| format!("cannot write {}: {}", path, e))
}

pub fn find_index(records: &[Record], id: &str) -> Option<usize> {
    let mut i: usize = 0;
    while i < records.len() {
        if records[i].id == id {
            return Some(i);
        }
        i += 1;
    }
    None
}

pub fn upsert_record(records: &mut Vec<Record>, rec: Record) -> bool {
    if let Some(idx) = find_index(records, &rec.id) {
        records[idx] = rec;
        false
    } else {
        records.push(rec);
        true
    }
}

pub fn remove_record(records: &mut Vec<Record>, id: &str) -> bool {
    if let Some(idx) = find_index(records, id) {
        records.remove(idx);
        true
    } else {
        false
    }
}
