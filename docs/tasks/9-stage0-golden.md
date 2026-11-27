# Task 9 — Stage 0: golden fixtures

**Branch:** `feature/stage0-ci` (Stage 0 landed as one branch — Task 8 + Task 9 + hygiene) ·
**Date:** 2026-11-27

## Goal

Commit golden reference traces and JSON query exports under `tests/fixtures/golden/`, with a
functional test that reloads each fixture and checks the exports — so later stages can prove the
new stack reads a trace the same way **without** the legacy code.

## What was done

* **`tests/compare_traces.py` — added a JSON export mode** (reuses the in-repo
  `qira.legacy.qiradb.PyTrace` reader, no new parsing):
  * `export_queries(logpath, trace_index=0, arch_name="x86-64", clnums=None, mem_bytes=32)` —
    opens the log, waits for qiradb to finish indexing, and dumps register values and the memory
    at the stack pointer at a few evenly-spaced clnums (min, max, and three between). Register and
    memory values are hex strings; an unwritten memory byte is `null` (qiradb's `0x100` valid bit).
  * CLI: `python tests/compare_traces.py export DIR_OR_LOG [--id 0] [--arch …] [--clnums …] [--out FILE]`.
    The existing two-positional **diff** invocation is unchanged (`main()` dispatches on the
    `export` subcommand), so the Task 2 unit tests and docs still hold.
* **`tests/fixtures/golden/loop/`** — captured live with the QEMU plugin tracer (Task 5) and
  committed: `0` (the change log), `0_base`, `0_strace`, `0_asm` (empty — plugin gap), and
  `queries.json`.
* **`tests/fixtures/golden/hello_trace/`** — `queries.json` + `README.md` only; the i386 log is
  the already-committed `tests/fixtures/bin/hello_trace` (not duplicated).
* **`tests/functional/test_golden.py`** — reloads each fixture, regenerates `queries.json` from the
  committed bytes and asserts it matches, and re-checks the loop fixture's Task 2 headline (149
  main-binary instructions). qiradb-only, so it needs no qemu and runs in CI.
* **`tests/fixtures/golden/README.md`** — documents the fixtures, the per-capture caveat, and the
  blocked set.

### Fixtures

| Fixture | Arch | Source | Files committed | queries.json covers |
|---|---|---|---|---|
| `loop/` | x86-64 | QEMU-plugin capture of `tests/fixtures/bin/loop` | `0`, `0_base`, `0_strace`, `0_asm`, `queries.json` | regs + stack memory at clnums 0, 37, 74, 112, 149 |
| `hello_trace/` | i386 | the committed log `tests/fixtures/bin/hello_trace` (referenced, not copied) | `queries.json`, `README.md` | regs + stack memory at clnums 0, 29, 58, 87, 116 |

## How it was verified

Commands run from the devenv shell (prefix per CLAUDE.md rule 4):

* Capture (loop):
  `QIRA_QEMU_PLUGIN=$PWD/tracers/qemu-plugin/libqira.so QIRA_TRACE_DIR=$TMP QIRA_ASM_FILE=$TMP/0_asm uv run --env-file .env ./qira --web-port 3012 --socat-port 4010 tests/fixtures/bin/loop`
  → `0` (1,049,496 B), `0_base` (134 B, 2 maps / 1 name), `0_strace` (2507 B), `0_asm` (0 B).
  `load_trace` reports **149 `I` records** (matches Task 2 and `test_plugin_tracer.py`).
* Export:
  `python tests/compare_traces.py export tests/fixtures/golden/loop --arch x86-64 --out …/queries.json`
  and `… export tests/fixtures/bin/hello_trace --arch i386 --out …/queries.json`.
* `uv run pytest tests/functional/test_golden.py -q` → **3 passed**.
* `uv run pytest -m unit -q` → **36 passed** (Task 2's `test_compare_traces.py` unaffected by the
  CLI change).
* `ruff check` + `ruff format --check` on `tests/compare_traces.py` and `tests/functional/test_golden.py`
  → clean.

## Caveat (fixtures reflect Stage 1A gaps)

The loop capture predates Stage 1A, so (per `docs/tasks/2-trace-compare-loop.md`) it has **no `R`
records, partial `W` records, only the main binary in `_base`, unresolved `syscall_<n>` names, no
`_env`, and an empty `0_asm`.` Each fixture freezes **one capture's exact bytes**; its JSON is
derived from those bytes, so the tests guard the **reader and log format against regressions**, not
tracer run-to-run reproducibility (absolute stack/ASLR addresses vary per capture). After Stage 1A
lands, re-capture `loop/` to pick up the richer records.

## Blocked fixtures (listed per UPGRADE.md Task 9, step 4)

The autogen binaries `forktest`, `heaptest`, `test64`, `echo` were **not** captured:

* They exist only as `.c` sources in `tests_auto/source-autogen/`; there is no `binary-autogen/`
  and `autogen.py` is not ported yet (Python 2 → **Task 7**). Building them ad-hoc with a different
  gcc would make non-reproducible fixtures and drift into Task 7's scope, so this was deferred.
* A **libc-matched legacy reference** (to compare the new stack against the old one, not just guard
  the reader) needs the user's podman capture, which only the user runs (A5, rule 5). To produce
  it, from `~/src/qira`:
  * `rm -rf samples/legacy/*` (user only), then run the `qira-legacy` image on each binary with
    `--no-delete-runs`, and copy `/tmp/qira_logs/{0,0_base,0_strace,0_env}` and `/tmp/qira_asm`
    into `tests/fixtures/golden/<name>/` (see UPGRADE.md "Legacy reference").

## Open questions for the user

1. Do you want the libc-matched **legacy** golden captures (podman) now, or is the plugin-capture
   baseline enough until Stage 1A? The autogen binaries are blocked on Task 7 regardless.

## What the next task needs to know

* `compare_traces.py export` is the query-export primitive; `export_queries(...)` is importable for
  tests. The golden `queries.json` files are regenerated and compared by `test_golden.py`.
* When Stage 1A changes the trace contents (R records, full W, library `_base`, syscall names,
  `_env`, populated `_asm`), re-capture `loop/` and re-run the export to refresh the fixture; the
  test will flag the change.
