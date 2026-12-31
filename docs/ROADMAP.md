PROJECT
C:\vault\Blood Anything\base, a deterministic Rust-to-Blood converter with
no AI inside. Branch rust-converter at 0b5cdca. Last measured: primary
61/5348, second 11/195, dev 1/258, held-out 3/506.
Replace docs/ROADMAP.md with this prompt.

PERMANENT RULES
- No retyped source, hardcoded answers, special cases, weakened tests or
  changed definitions. Verified = automatic Rust vs Blood match, exhaustive
  or at least 64 valid cases. Panics and traps must match.
- Probe Blood before lowering. Add positive and negative tests.
- Untrusted code runs only in Docker with no network.
- Don't delete untracked files, rewrite history, post issues, publish a
  release or install on my host.
- Commit each working feature. After each stage: CI, coverage, lost-function
  check, update PROGRESS.md, push.
- After 2 failed approaches, record the blocker and move on.
- Push feature branches and open draft PRs. Merge nothing except PR #2.

STAGE 0: MERGE GATE
Confirm docker info works. Run run_local_ci.py with no Docker skips and full
coverage. If both pass with nothing lost, mark PR #2 ready and merge it.
Otherwise stop and report. Update the remote URL to Neutron-0/Transfusion.
Then work on a new branch from main.

STAGE 1: CORRECTNESS
Extend the fuzzer to structs, enums, traits, strings, collections and &mut.
Run many seeds, keep failures as tests, and run mutation checks on every
verified function.

STAGE 2: BLOCKERS
The round 27 held-out crates are now development crates. Fix the String
harness literal, then repeatedly: rank ALL blockers per function, pick the
generic fix unlocking the most, implement, measure. Candidates: traits and
impls, associated types, generics with bounds, iterators, const generics,
integer and byte methods, chars, slices and patterns, lifetimes where a copy
can't change behavior. Stop when three fixes in a row unlock nothing.

STAGE 3: SPEED
Profile slow benchmarks and slow coverage. Fix only our lowering and tool.
Never remove overflow checks to look faster.

STAGE 4: USABILITY
analyze and port: clear reasons, progress output, resume, deterministic
single package, helpful errors on Windows, Docker missing or bad projects.
Test as a new user from a clean clone.

STAGE 5: HELD-OUT
Pick 5 new pure-logic crates, pin them, run once with no changes. Report it.

STAGE 6: DOCS AND RELEASE PREP
README numbers generated from reports, limits, how-it-works, credits to
blood-anything by nazeeh111, license notices, 60-second demo script,
changelog. Draft PR, don't merge or release.

STAGE 7: ASSESS ONLY
Windows-only crates, async, files, network, external crates, FFI: what's
feasible, what isn't, and the recommended next step.

FINAL REPLY, under 30 lines: merge result, stages done, scores for every set
before and after, bugs found, failures, decisions for me.
