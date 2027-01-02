# Building and Running Transfusion on Windows

All commands below target **Windows PowerShell 5.1+** (use `;` instead of `&&` when chaining commands).

## Prerequisites

- **Python 3.11+** (`python --version`)
- **Docker Desktop** running with Linux containers (`docker info --format '{{.ServerVersion}}'`)
- **Git** (`git --version`)
- *(Optional)* Local `blood.exe` at `..\tools\blood\bin\blood.exe` or on `PATH` (for non-Docker commands; `transfusion migrate` executes untrusted code exclusively inside Docker with `--network=none`).

## 1. Install `transfusion` (Editable)

```powershell
python -m pip install -e .
```

If you prefer not to install into the active environment, set `PYTHONPATH` per session:

```powershell
$env:PYTHONPATH = "src"
```

## 2. Build the Docker Sandbox Image (`tf-sandbox-clean:latest`)

```powershell
docker build -f docker\Dockerfile.sandbox -t tf-sandbox-clean:latest .
docker image inspect tf-sandbox-clean:latest --format '{{.RepoTags}}'
```

## 3. Optional: Configure Local `blood.exe`

```powershell
# If you have a local Windows Blood release extracted next to the repo:
$env:BLOOD = (Resolve-Path "..\tools\blood\bin\blood.exe").Path
& $env:BLOOD --version
```

`scripts/run_local_ci.py` automatically detects `..\tools\blood\bin\blood.exe` when `$env:BLOOD` is unset.

## 4. Run `transfusion migrate`

```powershell
transfusion migrate path\to\rust_crate --out path\to\output_dir
```

Or without an editable install:

```powershell
$env:PYTHONPATH = "src"
python -m transfusion migrate path\to\rust_crate --out path\to\output_dir
```

For machine-readable JSON output, append `--json`. To bypass cached builds/evaluations, append `--no-cache`.

## 5. Run Local CI (Docker Tests Required)

```powershell
python scripts/run_local_ci.py
```

`run_local_ci.py` runs `python -m unittest discover -s tests -v` with `TRANSFUSION_SANDBOX_IMAGE=tf-sandbox-clean:latest` and fails if any Docker test is skipped.

## 6. Run the Migration Evaluation & Differential Fuzz Harness

```powershell
$env:PYTHONPATH = "src"

# 10-project deterministic evaluation (no AI, Docker --network=none)
python scripts/migrate_eval_10.py

# Seeded differential & fuzz harness
python scripts/migrate_fuzz.py --seed 1 --count 20

# Fuzz smoke test
python -m unittest tests.test_migrate_fuzz_smoke -v
```

## Troubleshooting

- **Docker image not found**: Re-run `docker build -f docker\Dockerfile.sandbox -t tf-sandbox-clean:latest .` and verify Docker Desktop is running Linux containers.
- **Docker tests skipped**: Ensure `docker image inspect tf-sandbox-clean:latest` exits `0` and `$env:TRANSFUSION_SANDBOX_IMAGE` (if set) matches the built tag.
- **PowerShell `&&` parser error**: Windows PowerShell 5.1 does not support `&&` or `||`. Use `;` and check `$LASTEXITCODE`.
- **`blood.exe` not found**: Only needed for host-side Blood commands; Docker-based `transfusion migrate` uses `/opt/blood/blood` inside `tf-sandbox-clean:latest`.
- **Slow first run**: The first migration per crate populates build/eval caches; subsequent runs reuse them unless `--no-cache` is passed.
