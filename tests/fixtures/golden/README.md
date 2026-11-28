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
| `loop/` | x86-64 | QEMU-plugin capture (Tasks 5/11/11b) of `tests/fixtures/bin/loop` | `0`, `0.meta.json`, `0_base`, `0_strace`, `0_syscalls.jsonl`, `0_env`, `0_asm`, `queries.json` |
| `hello_trace/` | i386 | the already-committed log `tests/fixtures/bin/hello_trace` (not duplicated) | `queries.json`, `README.md` |

**Refreshed for Stage 1A (Task 11b).** `loop/` was recaptured with the full x86_64 pipeline, so it
now carries `R` records (capstone-derived), full `W` (rip every instruction, eflags/segment slots),
resolved syscall names + `0_syscalls.jsonl`, library and `_env` modules in `0_base`, and a
capstone-filled `0_asm`. `queries.json` is unchanged in shape (the legacy 17-register x86-64 view;
register **values** vary per capture by ASLR). Arithmetic condition codes are still not in `EFLAGS`
(a QEMU plugin-API limit — see `docs/tasks/11b-tracer-registers.md`).

**Blocked fixtures:** the autogen binaries `forktest`, `heaptest`, `test64`, `echo` are not
captured yet — they exist only as `.c` sources (`tests_auto/source-autogen/`); `autogen.py` is
ported in Task 7, and a libc-matched legacy reference needs the user's podman capture. See the
report for the exact steps.
