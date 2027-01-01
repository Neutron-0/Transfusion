use crate::record::Record;

pub struct Stats {
    pub count: usize,
    pub total: i64,
    pub min: i64,
    pub max: i64,
}

pub fn compute_stats(records: &[Record]) -> Stats {
    if records.is_empty() {
        return Stats {
            count: 0,
            total: 0,
            min: 0,
            max: 0,
        };
    }
    let mut total: i64 = 0;
    let mut min_v = records[0].score;
    let mut max_v = records[0].score;
    for r in records {
        total += r.score;
        if r.score < min_v {
            min_v = r.score;
        }
        if r.score > max_v {
            max_v = r.score;
        }
    }
    Stats {
        count: records.len(),
        total,
        min: min_v,
        max: max_v,
    }
}

pub fn format_stats(s: &Stats) -> String {
    format!("count={} total={} min={} max={}", s.count, s.total, s.min, s.max)
}
