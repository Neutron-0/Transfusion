pub fn gcd_pair(mut a: i64, mut b: i64) -> i64 {
    if a < 0 { a = -a; }
    if b < 0 { b = -b; }
    while b != 0 {
        let t = a % b;
        a = b;
        b = t;
    }
    a
}

pub fn bench_gcd(n: i64) -> i64 {
    let mut acc: i64 = 0;
    let mut i: i64 = 1;
    while i <= n {
        acc += gcd_pair(i * 13 + 7, i * 29 + 11);
        i += 1;
    }
    acc
}
