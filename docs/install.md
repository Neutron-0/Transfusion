# Installation and toolchain

## Run from a clean checkout

Transfusion uses the Python standard library on Windows, macOS, and Linux. The CLI requires Python 3.11+.
The browser example includes compiled modules and does not require a Blood installation.
Use this checkout or a locally built release. No registry publication is implied.

### POSIX (macOS / Linux)

```sh
./bin/transfusion --version
./bin/transfusion doctor
./bin/transfusion demo
```

### Windows (PowerShell)

```powershell
.\bin\transfusion.cmd --version
.\bin\transfusion.cmd doctor
.\bin\transfusion.cmd demo
```

Add `bin` to your `PATH` for interactive use (`$env:PATH = "$PWD\bin;$env:PATH"`). Other projects may use the legacy `mnemo` name; `bin\transfusion.cmd` (and compatibility alias `bin\mnemo.cmd`) are provided. Check that `--help` lists `go`, `lift`, `audit`, `migrate`, and `demo`.

## Download tested packages

Open [Migration checks](https://github.com/Neutron-0/transfusion/actions/workflows/ci.yml)
and choose a successful push to `main`. In **Artifacts**, select `transfusion-`
followed by that commit's full revision. GitHub requires sign-in for Actions downloads.
Unpack the artifact into a fresh directory. It contains the wheel, Python source package,
npm tarball, source ZIP, offline demo and `SHA256SUMS`.

```sh
shasum -a 256 -c SHA256SUMS
```

Compare the digests to the end of the **Exercise the actual release packages offline**
step on both hosts. If an artifact expires, check out that revision and follow the
[release verification steps](#release-verification). The packages are built from this
repository. No installation from an unscoped registry name is required.

## Install a local package

Use the provided wheel or build one with uv 0.11.20. No dependency resolution is needed at
runtime. Install into a local environment to keep global commands untouched.

```sh
uv build --offline
uv venv --offline .venv
uv pip install --offline --python .venv/bin/python dist/transfusion-0.1.0-py3-none-any.whl
.venv/bin/transfusion --version
```

With a local npm tarball, run the following from a separate, empty directory and substitute
the path to your tarball.

```sh
npm install --offline --ignore-scripts --no-audit --no-fund /path/to/transfusion-0.1.0.tgz
./node_modules/.bin/transfusion doctor
```

The npm package wraps the same Python command. Both the Python package and the
npm package are named `transfusion`. Both install the `transfusion` command. Use only one in a given PATH. Remove the isolated environment or use
your package manager to uninstall the corresponding package. Preserve any fixtures and
reviewed plans before discarding local state.

## Compile ports

The recorded reference environment is Apple silicon, Python 3.14.7, Node 24.14.0,
Apple Clang 21, Blood 0.0.25 and wasm-ld 23.1.6. A compiler comparison also ran on
Blood 0.0.24. Treat newer compilers as a fresh experiment. The upstream compiler is
pre-alpha and the exported ABI may change.

On **native Windows**, the Transfusion Python CLI, static translator, profiler,
differential command/HTTP comparator, Node/Wasm runner, and offline unit suite
are tested on Windows 11 (PowerShell, Python 3.12+, Node 24/26). `blood.exe 0.0.25`
supports `blood check` on generated Blood packages; native binary compilation on
Windows additionally requires Clang and the Windows SDK/MSVC linker.

- Use the official [compiler release](https://github.com/anomalyco/blood/releases/tag/v0.0.25)
  and keep its sibling std-store. Check the archive's SHA-256. Read the bundled
  share/skill/SKILL.md for guidance tied to that compiler.
- Native builds need Clang and a system linker. On macOS, install the Xcode command-line tools.
  Consult the [matching upstream instructions](https://github.com/anomalyco/blood/tree/v0.0.25)
  for supported host architectures and runtime requirements.
- For Wasm, use a Clang build with a wasm32 backend and set BLOOD_WASM_LD to wasm-ld.
  The [WASI SDK 35 release](https://github.com/WebAssembly/wasi-sdk/releases/tag/wasi-sdk-35)
  supplies the linker used here. Keep its bin directory out of the native PATH to avoid
  selecting a cross-compiler by accident. If Apple Clang lacks the wasm32 backend, set
  TRANSFUSION_WASM_CC to the SDK clang executable. The CLI supplies that path to Blood only for the
  WebAssembly build. Native libraries and Node addons keep using the host compiler.
- Use Node 24 for the JS/TS adapters and WASI runner. The optional native Node connector
  needs the Node headers and a C compiler. Set NODE_INCLUDE to the directory containing
  node_api.h if it is not next to the Node installation.
- The C++, Rust and Go smoke tests additionally need a C++20 compiler, rustc with unsafe
  extern block support, and Go 1.22+ with cgo enabled.

### Optional project-local compiler download

The [installer](../scripts/toolchain.py) contains the pinned archive digests. It downloads
two public release assets with curl, verifies both before extraction and declines to
overwrite a previous installation. Use Python 3.12+ for this script. Review it first.

```sh
python3 scripts/toolchain.py --dir .transfusion/tools
export PATH="$PWD/.transfusion/tools/blood:$PATH"
export BLOOD_WASM_LD="$(find "$PWD/.transfusion/tools/wasi" -name wasm-ld -print -quit)"
export TRANSFUSION_WASM_CC="$(dirname "$BLOOD_WASM_LD")/clang"
transfusion doctor
```

The installer does not edit your shell profile. If a managed runner prevents atomic renames
inside a workspace, use a writable private temporary directory for TMPDIR and XDG_CACHE_HOME.
Reuse the verified installation across projects instead of making another compiler
copy. The installer can reuse archives through `--cache DIRECTORY`. Its default
download cache is `.transfusion/downloads`. The sample sweeps and lift tests
use a private, temporary compiler store per experiment. The application itself lets
Blood manage a compatible per-workspace store. No global update is required.

## Release verification

```sh
python3 scripts/release.py --full --out dist/local
(cd dist/local && shasum -a 256 -c SHA256SUMS)
```

The command stages public paths, builds a source archive, wheel, npm tarball and source ZIP,
inspects their members and installs them in separate temporary directories. Every package
must pass actual profile, comparison, mismatch, skill and offline demo checks. The full mode
adds a real native port and a dual-target app. The release directory also contains the
portable HTML. No deployment or publishing command runs. Checksums detect changed bytes
only when their reference is trusted.
