pub fn is_valid_limit(limit: i64) -> bool {
    limit > 0 && limit <= 10000
}

pub fn clamp_score(score: i64, max_score: i64) -> i64 {
    if score < 0 {
        0
    } else if score > max_score {
        max_score
    } else {
        score
    }
}

pub fn classify_score(score: i64) -> i64 {
    if score >= 90 {
        3
    } else if score >= 70 {
        2
    } else if score >= 40 {
        1
    } else {
        0
    }
}

pub fn checksum_step(acc: u64, b: u8) -> u64 {
    let h = acc ^ (b as u64);
    h.wrapping_mul(1099511628211u64)
}

pub fn is_binary_header(data: &[u8]) -> bool {
    for &b in data {
        if b == 0 {
            return true;
        }
    }
    false
}

pub fn count_ascii_digits(data: &[u8]) -> u64 {
    let mut n: u64 = 0;
    for &b in data {
        if b >= b'0' && b <= b'9' {
            n += 1;
        }
    }
    n
}
