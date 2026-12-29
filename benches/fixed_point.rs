pub fn fp_mul(a: i64, b: i64) -> i64 {
    (a * b) >> 16
}

pub fn bench_fixed_point(n: i64) -> i64 {
    let mut x: i64 = 65536;
    let mut y: i64 = 32768;
    let mut acc: i64 = 0;
    let mut i: i64 = 0;
    while i < n {
        let nx = fp_mul(x, 65000) - fp_mul(y, 8000);
        let ny = fp_mul(x, 8000) + fp_mul(y, 65000);
        x = if nx > 1048576 { nx - 1048576 } else if nx < -1048576 { nx + 1048576 } else { nx };
        y = if ny > 1048576 { ny - 1048576 } else if ny < -1048576 { ny + 1048576 } else { ny };
        acc = (acc + x + y) & 16777215;
        i += 1;
    }
    acc
}
