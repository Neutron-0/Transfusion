pub struct Summary {
    pub count: usize,
    pub total: i64,
    pub min: i64,
    pub max: i64,
}

pub fn summarize(values: &[i64]) -> Summary {
    if values.is_empty() {
        return Summary { count: 0, total: 0, min: 0, max: 0 };
    }
    let mut total: i64 = 0;
    let mut min_v = values[0];
    let mut max_v = values[0];
    for v in values {
        total += *v;
        if *v < min_v {
            min_v = *v;
        }
        if *v > max_v {
            max_v = *v;
        }
    }
    Summary { count: values.len(), total, min: min_v, max: max_v }
}

pub fn format_summary(s: &Summary) -> String {
    format!("count={} sum={} min={} max={}", s.count, s.total, s.min, s.max)
}
