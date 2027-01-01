# Held-Out Evaluation & Rename Invariance

## Rename Invariance (3/3 passed)

Renamed all module files, module names, and function names in disposable copies of all 3 fixed CLI apps (`text_grep`, `expr_calc`, `rec_store`) and ran `transfusion convert`:

- `text_grep` (renamed): `status=ok`, `build_ok=True`
- `expr_calc` (renamed): `status=ok`, `build_ok=True`
- `rec_store` (renamed): `status=ok`, `build_ok=True`

## One-Shot Held-Out CLI Apps (1/2 converted, ZERO converter changes)

Written only after all 3 fixed apps passed 43/43 differential parity. Run once with zero converter changes.

| App | Convert Status | Differential Parity | Exact Blocker (if any) |
| --- | --- | --- | --- |
| `csv_summary` | **ok (5/5 fns, all-Blood build ok)** | **9/9 matched** (stdout, stderr, exit codes) | None |
| `text_wc` | **blocked** | 0/0 | `[access] rejected view_escapes`: tuple `(args[0u64], args[1u64])` and `("", args[0u64])` in `port_run` borrow local `args` past its scope (1 definition refused) |
