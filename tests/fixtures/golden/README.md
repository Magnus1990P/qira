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
| `arm/`, `aarch64/`, `mips/`, `ppc/`, `riscv64/` | arm, aarch64, mips (BE), ppc (BE), riscv64 | QEMU-plugin captures (Task 12) of `tests/fixtures/bin/<arch>/loop` (cross-built by `tests/fixtures/src/build.sh`) | `0`, `0.meta.json`, `0_base`, `0_strace`, `0_syscalls.jsonl`, `0_asm`, `queries.json` (+ `0_env` where the sp is readable) |

**Multi-arch fixtures (Task 12).** Recapture them with
`uv run --env-file .env tests/fixtures/golden/capture_multiarch.sh` (after building the plugin and
the fixture binaries). `queries.json` uses the arch's `core/arch.py` register view. mips exposes no
registers through the QEMU plugin API, so its capture has only the pc register and no `_env`; mips
and ppc are big-endian (the byte-swap path). `test_golden.py` reproduces each `queries.json` from
the committed bytes. `x86_64`/`i386` live tracing for the same binaries is exercised directly by
`tests/functional/test_multiarch_tracer.py`.

**Refreshed for Stage 1A (Task 11b).** `loop/` was recaptured with the full x86_64 pipeline, so it
now carries `R` records (capstone-derived), full `W` (rip every instruction, eflags/segment slots),
resolved syscall names + `0_syscalls.jsonl`, library and `_env` modules in `0_base`, and a
capstone-filled `0_asm`. Since Task 12, `queries.json` uses the `core/arch.py` x86_64 register view
(26 named registers; it was the legacy 17-register view before); register **values** vary per
capture by ASLR. Arithmetic condition codes are still not in `EFLAGS`
(a QEMU plugin-API limit — see `docs/tasks/11b-tracer-registers.md`).

**Blocked fixtures:** the autogen binaries `forktest`, `heaptest`, `test64`, `echo` are not
captured yet — they exist only as `.c` sources (`tests_auto/source-autogen/`); `autogen.py` is
ported in Task 7, and a libc-matched legacy reference needs the user's podman capture. See the
report for the exact steps.
