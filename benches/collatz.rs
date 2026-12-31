pub fn collatz_steps(mut x: i64) -> i64 {
    let mut steps: i64 = 0;
    while x > 1 {
        if x % 2 == 0 {
            x = x / 2;
        } else {
            x = 3 * x + 1;
        }
        steps += 1;
    }
    steps
}

pub fn bench_collatz(n: i64) -> i64 {
    let mut total: i64 = 0;
    let mut i: i64 = 1;
    while i <= n {
        total += collatz_steps(i);
        i += 1;
    }
    total
}
