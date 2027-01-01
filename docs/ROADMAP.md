# Roadmap: All-Blood CLI Converter (`transfusion convert`)

> Note: Draft PR #5 contains a hand-written `main.blood` inside `build_hybrid_port.py`. Do not merge it as a converter feature.

GOAL: `transfusion convert <crate> --out DIR` turns a supported Rust CLI app
into a runnable, all-Blood project. No Rust, bridge or AI in the output.

SCOPE: std-only apps without async, unsafe, threads or external crates.
Anything else must fail with a list of exact blockers.

RULES: the converter contains no app or function names and no hand-written
Blood for a particular program. No weakened tests. Untrusted code runs only
in Docker without network. Never change behavior silently.

1. Create 3 test apps of different kinds with several modules (file tool,
   calculator, record manager). Keep them fixed once written.
2. Compare HIR lowering with MIR lowering on them. Choose one with evidence.
3. Translate whole programs: modules, types, traits in use, main.
4. Lower args, stdin, stdout, stderr, files and exit codes to Blood, probing
   each behavior, including errors.
5. Get one app fully converted and matching on many inputs, then all three.
   Rename functions and files and confirm conversion still works.
6. Only then, write 2 new apps and run once with no converter changes.
7. Split rust_ir.py and crate_port.py into small modules as you touch them.
8. Keep old coverage from regressing. Run CI, commit per step, push, open a
   draft PR, don't merge.
Continue without asking between steps. After 2 failed approaches, record
the blocker and move on.
Reply in under 25 lines: apps fully converted out of 3, held-out out of 2,
and exact blockers.
