PROJECT
C:\vault\Blood Anything\base, branch rust-converter (2c594e2). A
deterministic Rust-to-Blood converter with no AI inside the tool.
State: 53 verified (rewind 10/274, Spine 43/2301, Rustrict 0, Dex 0).
Second set 0/195: adler2, fnv, strsim, hex, semver.
Reports: docs/reports/round19*.json (query with scripts).
First save this whole prompt as docs/ROADMAP.md and follow it in order.

PERMANENT RULES
- No retyped source, hardcoded answers, project or function special cases,
  weakened tests or changed definitions.
- Verified = automatic Rust vs Blood match, exhaustive for finite domains or
  at least 64 valid cases. Otherwise "tested, limited". Traps and panics
  must match too.
- Probe Blood behavior before lowering. Add positive and negative tests.
  Commit each working feature.
- Untrusted code runs only in Docker without network. Installs only inside
  Docker. Don't merge, post, rewrite history or delete my files. Push only
  rust-converter.
- After each stage: CI, coverage for all sets, lost-function check, update
  PROGRESS.md, push.
- After 2 failed approaches, record the blocker and continue.
- Don't ask between stages unless a rule requires it.

STAGE 1: AUDIT CORRECTNESS
- Recheck every verified function. Deliberately mutate each Blood output
  and confirm the harness rejects it. Fix any that survive.
- Explain why the Dex total changed from 1425 to 1443.
- Check integer edges, overflow, division by zero, signed remainder,
  shifts, float NaN and -0.0, Unicode, evaluation order, moves and mutation.
- Write a generator of small random supported Rust programs, run them
  differentially with saved seeds, and fix every mismatch.

STAGE 2: PRIVATE-FIELD TYPES
- Place the oracle harness inside the disposable crate copy so it can see
  private items. Build values only through constructors and methods that
  keep the type's invariants, never arbitrary field values.
- Compare state after &mut self calls, including call sequences.

STAGE 3: UNLOCK THE SECOND SET
Rank by functions unlocked, using all blockers per function. Expected:
Default, user traits and impls, associated types and consts, static
dispatch for bounded generics, Iterator and FromIterator adapters, AsRef,
Hash, BufRead, chars and Unicode behavior (match Rust's tables exactly),
NonZero, byte conversions. Block raw pointers and unsafe unless equivalence
is demonstrable.

STAGE 4: GENERAL RUST COVERAGE
Modules and visibility, const and static, tuples, arrays, slices and
patterns, match guards, labeled loops, operator overloading, derives,
String building and formatting, VecDeque and ordered maps only if behavior
matches, Box and recursive types, lifetimes where returning a copy cannot
change behavior.

STAGE 5: WHOLE PACKAGE
- `port` output must build as one Blood package, not only per function.
  Test functions together and their public API.
- Deterministic output, resume, clear diagnostics, source untouched.
- Clean-clone install test from the public Dockerfile.

STAGE 6: HELD-OUT TEST
Only now, pick 5 new public pure-logic crates, pin them, and run once
without changing the converter for them. Report as the held-out result.

STAGE 7: EVIDENCE AND RELEASE
Benchmarks on verified code including slower cases; README numbers
generated from reports; limitations; how-it-works; credits to
blood-anything by nazeeh111 and license notices; demo script; draft a pull
request to main, don't merge.

STAGE 8: ASSESS ONLY
Windows-only crates, async, file and network effects, external crates and
FFI bridges: feasibility, design, risks and what isn't realistic.

FINAL REPLY, under 30 lines: stages done; verified/exhaustive/limited for
primary, second and held-out sets; mismatches found; failures; decisions
needed.
