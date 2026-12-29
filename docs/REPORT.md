# Performance Report Draft: Tagged `enum` Passing & Inlining in Blood `0.0.25`

*(Draft only — not posted.)*

## Summary
On a 1.05-billion-iteration state-machine loop (`enum State` with 16-byte payload), Blood `0.0.25` (`--release --opt 3`) takes **1464.65 ms** (median of 40 runs, IQR 7.72 ms) compared to **552.09 ms** (IQR 4.79 ms) for `rustc 1.103.0-nightly` (`-C opt-level=3 -C overflow-checks=yes`) — **0.38×** (`2.65×` slower).

## Minimal Reproduction

### Rust (`repro.rs`)
```rust
#[derive(Copy, Clone)]
pub enum State { Idle, Active(i64), Paused(i64), Done(i64) }

pub fn next_state(s: State, input: i64) -> State {
    match s {
        State::Idle => State::Active(input),
        State::Active(v) => {
            if input % 7 == 0 { State::Paused(v + input) }
            else if input % 11 == 0 { State::Done(v * 2 + input) }
            else { State::Active((v + input) & 65535) }
        }
        State::Paused(v) => State::Active(v + 1),
        State::Done(_) => State::Idle,
    }
}
```

### Blood (`main.blood`)
```blood
@derive(Copy)
pub enum State { Idle, Active(i64), Paused(i64), Done(i64) }

pub fn next_state(s: State, input: i64) -> State {
    match s {
        State.Idle => State.Active(input),
        State.Active(v) => {
            if input % 7i64 == 0i64 { State.Paused(v + input) }
            else if input % 11i64 == 0i64 { State.Done(v * 2i64 + input) }
            else { State.Active((v + input) & 65535i64) }
        }
        State.Paused(v) => State.Active(v + 1i64),
        State.Done(_v) => State.Idle,
    }
}
```

## Root Cause (Observed in `--emit ir`)
In `0022-shard_0.ll` (Blood `0.0.25`), Blood emits:
```llvm
define internal fastcc { i64, i64 } @blood$bench_port_next_state$...(
    ptr noalias nonnull readonly nocapture align 8 dereferenceable(16) %arg_0,
    i64 noundef %arg_1
) align 64 #0
```
Every iteration allocates/copies the 16-byte enum via `llvm.memcpy.p0.p0.i64(..., 16)` and `zeroinitializer` and calls `next_state` without inlining.

## Reproduction Comparison (`N = 1,050,000,000`, `20` runs per variant, `out = 438511`)

| Build | Result | Median | IQR (Q1–Q3) |
| --- | --- | ---: | ---: |
| `rustc 1.103.0-nightly` (default inline) | `438511` | **704.67 ms** | 40.23 ms (691.16–731.38) |
| `rustc 1.103.0-nightly` (`#[inline(never)]`) | `438511` | **1827.13 ms** | 40.04 ms (1812.10–1852.13) |
| `blood 0.0.25` (`--release --opt 3`) | `438511` | **1596.19 ms** | 76.03 ms (1566.78–1642.81) |
| `blood 0.0.26` (`#9278c48e`, `--release --opt 3`) | `438511` | **1515.32 ms** | 61.88 ms (1493.06–1554.93) |

The behavior is unchanged in `v0.0.26`. All main benchmark tables remain pinned on `0.0.25`.

> **Note on `&str` return lowering**: When returning owned `str` clones for plain `&self.field` projections, `.clone()` adds allocations compared to Rust's zero-copy `&str` borrow, so runtime speed may differ.
