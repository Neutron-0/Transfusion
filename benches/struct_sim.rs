#[derive(Copy, Clone, PartialEq, Eq)]
pub struct Body {
    pub x: i64,
    pub y: i64,
    pub vx: i64,
    pub vy: i64,
}

pub fn step_body(b: Body) -> Body {
    let mut nx = b.x + b.vx;
    let mut ny = b.y + b.vy;
    let mut nvx = b.vx;
    let mut nvy = b.vy;
    if nx > 1000 || nx < -1000 {
        nvx = -nvx;
        nx = b.x + nvx;
    }
    if ny > 1000 || ny < -1000 {
        nvy = -nvy;
        ny = b.y + nvy;
    }
    Body { x: nx, y: ny, vx: nvx, vy: nvy }
}

pub fn bench_struct_sim(steps: i64) -> i64 {
    let mut b = Body { x: 10, y: -20, vx: 13, vy: -7 };
    let mut acc: i64 = 0;
    let mut i: i64 = 0;
    while i < steps {
        b = step_body(b);
        acc = (acc + b.x - b.y) & 1048575;
        i += 1;
    }
    acc
}
