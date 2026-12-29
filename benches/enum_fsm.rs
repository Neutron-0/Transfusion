#[derive(Copy, Clone, PartialEq, Eq)]
pub enum State {
    Idle,
    Active(i64),
    Paused(i64),
    Done(i64),
}

pub fn next_state(s: State, input: i64) -> State {
    match s {
        State::Idle => State::Active(input),
        State::Active(v) => {
            if input % 7 == 0 {
                State::Paused(v + input)
            } else if input % 11 == 0 {
                State::Done(v * 2 + input)
            } else {
                State::Active((v + input) & 65535)
            }
        }
        State::Paused(v) => State::Active(v + 1),
        State::Done(v) => State::Idle,
    }
}

pub fn state_value(s: State) -> i64 {
    match s {
        State::Idle => 0,
        State::Active(v) => v,
        State::Paused(v) => v,
        State::Done(v) => v,
    }
}

pub fn bench_enum_fsm(steps: i64) -> i64 {
    let mut s = State::Idle;
    let mut acc: i64 = 0;
    let mut i: i64 = 0;
    while i < steps {
        s = next_state(s, i);
        acc = (acc + state_value(s)) & 1048575;
        i += 1;
    }
    acc
}
