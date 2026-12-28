# Design notes

Transfusion translates supported functions into editable [Blood](https://github.com/anomalyco/blood)
and checks the generated ports against the originals on native and WebAssembly targets. This
page records the constraints behind the design and the limits of the translation coverage.
Measured results and reproduction commands live in [evidence](evidence.md).

## How much Python translated?

In a [CPython 3.14.7 scan](../evidence/stdlib.json) on macOS arm64, the CLI read
152 standard-library files containing 1,603 top-level functions. It emitted **54**
bodies, including 32 from `operator.py`, and declined 1,549. Blood 0.0.25 accepted
the generated package. This scan includes private functions, excludes classes
and subpackages, and tests no runtime behavior.

Run `python3 scripts/translation_scale.py --check` to scan your installed Python.
Compare `sources_sha256` before comparing counts. For actual behavior checks,
see the [function replays](evidence.md#automatic-translation-of-upstream-functions).

## Why this architecture fits Blood

The [0.0.25 release](https://github.com/anomalyco/blood/releases/tag/v0.0.25) identifies the
source revision and its pre-alpha constraints. We inspected the [official skill](https://github.com/anomalyco/blood/blob/427981f4d5a53da52eaa1f70b75170bd23c2de46/skills/blood/SKILL.md),
[style and ownership guidance](https://github.com/anomalyco/blood/blob/427981f4d5a53da52eaa1f70b75170bd23c2de46/docs/style.md),
[compiler driver tests](https://github.com/anomalyco/blood/blob/427981f4d5a53da52eaa1f70b75170bd23c2de46/compiler/drive/build_tests.blood),
[FFI reference](https://github.com/anomalyco/blood/blob/427981f4d5a53da52eaa1f70b75170bd23c2de46/docs/guide/ffi.md)
and [Wasm benchmark harness](https://github.com/anomalyco/blood/tree/427981f4d5a53da52eaa1f70b75170bd23c2de46/bench/wasm).
Three details mattered in practice.

1. A native trap can look like a valid zero. The runtime's thread-local error must be read
   before another call clears it. A test exercises the trap and a later valid zero.
2. Exported slices lower to a pointer and a length. Mutable views must not alias live inputs.
   The JS bridge stages writes and reacquires memory views after a growth operation.
3. Version-specific compiler behavior can change before 1.0. We compile and replay with
   isolated stores for a two-version comparison. The tool does not upgrade user stores.

## Design influences and limits

- [CLI-Anything](https://github.com/HKUDS/CLI-Anything) makes the command line the common
  interface for people and agents. We keep one CLI and a portable instruction file.
- [TransCoder](https://arxiv.org/abs/2006.03511) and [automated tests for translation](https://arxiv.org/abs/2110.06773)
  motivate checking execution independently of who generated a candidate. Passing tests
  are evidence about those examples.
- [VERT](https://arxiv.org/abs/2404.18852) and [RustAssure](https://arxiv.org/abs/2510.07604)
  explore stronger forms of translation validation. Our executable checks do not
  perform symbolic execution or a proof over all inputs.
- [Hypothesis shrinking](https://github.com/HypothesisWorks/hypothesis/blob/master/guides/strategies-that-shrink.rst)
  informs the reduction goal. Keep the failing observable and save a replayable example.
- [GitHub Scientist](https://github.com/github/scientist) informs the decision to keep the
  original authoritative during shadow execution. [hyperfine](https://github.com/sharkdp/hyperfine)
  motivates warming both sides, avoiding implicit shell startup and retaining raw runs.

These are design inferences. The [raw evidence](evidence.md) is the basis for product claims.
