# Golden fixtures (Stage 0, Task 9)

Committed reference traces and their query exports, so later stages can prove the new stack
still reads a trace the same way **without the legacy code**. See `docs/tasks/9-stage0-golden.md`.

Each fixture freezes **one capture's exact bytes**; its `queries.json` is derived from those
committed bytes with `tests/compare_traces.py export`. `tests/functional/test_golden.py`
regenerates the JSON and compares — so the fixtures guard the **qiradb reader and the log
format** against regressions, not tracer run-to-run reproducibility (absolute stack/ASLR
addresses vary per capture; only the committed capture is checked).

| Fixture | Arch | Source | Files |
|---|---|---|---|
| `loop/` | x86-64 | QEMU-plugin capture (Task 5) of `tests/fixtures/bin/loop` | `0`, `0_base`, `0_strace`, `0_asm`, `queries.json` |
| `hello_trace/` | i386 | the already-committed log `tests/fixtures/bin/hello_trace` (not duplicated) | `queries.json`, `README.md` |

**Stage 1A caveat** (`docs/tasks/2-trace-compare-loop.md`): the plugin capture predates Stage 1A,
so `loop/` has no `R` records, partial `W` records, only the main binary in `_base`, unresolved
`syscall_<n>` names, no `_env`, and an empty `0_asm`. Re-capture after Stage 1A to refresh it.

**Blocked fixtures:** the autogen binaries `forktest`, `heaptest`, `test64`, `echo` are not
captured yet — they exist only as `.c` sources (`tests_auto/source-autogen/`); `autogen.py` is
ported in Task 7, and a libc-matched legacy reference needs the user's podman capture. See the
report for the exact steps.
