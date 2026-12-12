# Task 15 — Stage 1A: fork-at-clnum replay

**Branch:** `feature/tracer-fork` · **§3:** 1A (fork) · **Depends on:** Tasks 11, 14 (and 12, in `develop`)

Brings fork/replay back on the QEMU plugin tracer. Both kinds of fork now work. A **guest
`fork()`** gives the child process a trace of its own. **Fork-at-clnum** re-runs a recorded trace
up to a chosen clnum, applies register/memory edits there, and continues live.

## What landed

| Piece | Where | Notes |
|---|---|---|
| Syscall record | plugin → `<id>_replay` | Every syscall's result plus the bytes the kernel wrote, in the existing 24-byte change format: an `IS_SYSCALL` record (`address` = number, `data` = return value), then 8-byte `S` chunks. `core.log.read_replay` reads it. |
| Replay | plugin args `parent=<id>,start_clnum=<N>` (`id=` is an alias of `run=`) | QEMU re-runs the binary from the start. Until clnum `N`, the **syscall filter** (QEMU ≥ 11.0) answers I/O, time, pid and randomness syscalls from the parent's record and writes the parent's buffers back into this run's buffers. Some syscalls run for real: memory, fd, signal, TLS and exit (`REPLAY_EXECUTE`), reads of regular files the program opened itself, and thread clones; their results are compared with the parent's. Syscall numbers are matched one by one. A mismatch stops the replay and prints a `libqira: replay … stopped` warning on stderr. |
| Edits | `<run>_mods` (or `mods=<path>`) | Applied just before instruction `N` runs, with `qemu_plugin_write_register` / `qemu_plugin_write_memory_vaddr` (QEMU ≥ 10.1). They appear in the log at clnum `N-1`, where the legacy tracer put them. A pc edit calls `qemu_plugin_set_pc`. |
| Guest `fork()` | plugin | `fork`, `vfork`, and `clone`/`clone3` without `CLONE_VM` (or with `CLONE_VFORK`) count as a fork. All files are flushed before the fork. In the child, the plugin copies the parent's files into the next free id (claimed with `O_EXCL`) and continues there. The header gets `parent_id` and `first_changelist_number`. |
| Exit records | plugin | `exit`/`exit_group` never return, so they are now written at entry (`"ret": null`, `= ?` in `_strace`). Before this, a trace did not record how the program exited. |
| More kernel writes | plugin | `readv`/`preadv` (one region per iovec), `readlink(at)`, `getcwd`, `clock_gettime(64)`, `gettimeofday`, `time`, `wait4`. Recording and replay share one function (`kernel_write_regions`). |
| Reproducible runs | `core/tracers/qemu_plugin.py` | QEMU runs under **`setarch -R`** (util-linux; host ASLR off, so the guest's mmap and stack layout repeat) with **`-seed`**. `meta.json` now records `argv`, `env`, `cwd` and `seed`, so a fork uses exactly the same inputs. |
| `fork_at` | `QemuPluginBackend.fork_at(parent, clnum, registers=, memory=, stdin=)` | Writes `<child>_mods` (`mods_for`: register names come from the arch descriptor) and re-runs the program. It refuses, with `ForkError`, traces that have no `meta.json`, `_replay` or seed, clnums outside the trace, and binaries whose SHA-1 has changed. Traces from a guest `fork()` are found after every run and get their own `meta.json` (`TraceResult.forks`). |
| Core | `core/log.py`, `core/trace.py` | `read_header` (`LogHeader`: lineage) and `read_replay`. `TraceStore.header()` and `forks_of()`. A plugin fork reads its own `_base`; legacy forks still fall back to the root's. |
| CLI | `qira-core fork RUN CLNUM [--reg NAME=VALUE] [--mem ADDR=HEX]` | Reads before the fork point come from the trace; reads after it come from stdin. |
| Fixture | `tests/fixtures/src/forktest.c` → `bin/{x86_64,aarch64}/forktest` | Reads 1 byte with `read`, then 2 with `fread` (one `readv` of two iovecs in musl), and forks. Each process writes what it read plus `P`/`C`; the child exits 3. aarch64 forks through `clone(SIGCHLD)`. Built by `build.sh`, which still produces byte-identical `loop` binaries. |

### Why replay instead of restoring state

The legacy tracer wrote the parent's register and memory values into the new process without
re-running it. That fails for memory the child has not mapped yet, and the plugin API has no way
to create guest mappings. A deterministic re-run rebuilds the address space as the program does
it, and the syscall filter keeps it in step with the parent. This is the design §3 1A chose; no
new library was needed.

## Done when → test

| Criterion | Test | Result |
|---|---|---|
| `forktest` forks at a chosen clnum, replays the parent up to it, and the child then diverges correctly | `tests/functional/test_fork_replay.py::TestForkAtClnum::test_replays_the_parent_up_to_the_fork_point` (child stdin is `/dev/null` but prints the parent's `ABC`; records before the fork point identical; same pc sequence; its own fork runs live and makes a grandchild trace) | pass |
| Reads after the fork point are live | `…::test_reads_after_the_fork_point_use_the_new_stdin` (the parent's stdin was a regular file; the child's is too, but only reads after the fork point see it) | pass |
| A guest fork before the fork point is replayed, not repeated | `…::test_fork_after_the_guest_fork_replays_it_without_forking` | pass |
| A changed-register replay is reflected | `…::test_register_edit_is_applied_at_the_fork_point` (`RDI=42` at the `exit_group` instruction → exit code 42, `W` record at `clnum-1`); `…::test_cli_fork_with_a_register_edit`; aarch64 `X0=0` after the replayed `clone` takes the child's branch (`test_aarch64_clone_fork_and_replay`) | pass |
| A changed-memory replay is reflected | `…::test_memory_edit_is_applied_at_the_fork_point` (`ZBC` instead of `ABC`) | pass |
| Guest `fork()`/`clone` gives the child a new log with `parent_id` set | `TestGuestFork` (3 tests: lineage in the header and `meta.json`, shared history copied, each process records its own syscalls/exit code); `test_aarch64_clone_fork_and_replay` | pass |
| Plugin args, `_mods`, write APIs plumbed into the backend/core | `tests/unit/test_core_tracer_fork.py` (16: `mods_for`, `build_command` with `setarch`/`-seed`/fork args, every `ForkError`, the CLI) | pass |
| `_replay` / header readers | `tests/unit/test_core_log.py` (7 new, including a Hypothesis round-trip) | pass |
| No throughput regression | Measured (below) | same |

`uv run pytest` → **243 passed** (with `--benchmark-disable`; 1 `ui`). ruff and mypy are clean.
`ruff format` still flags `src/qira/core/arch.py`, which this task did not touch.

## Verification

* **Determinism.** Two runs of `tests/fixtures/bin/loop` (dynamic glibc) without `setarch -R`
  differ in every library address. With `setarch -R` and `-seed`, the layout is the same; only
  pid/tid values differ, and replay serves those from the parent's record. A fork of that `loop`
  trace at clnum 50 matches the parent in 44,537 of 44,614 records. Of the 77 that differ, 59 are
  at clnum 0: ld.so's start-up timing comes from `rdtsc`, an instruction rather than a syscall
  (see limitations). The other 18 are after the fork point (live `getrandom`). For the static musl
  `forktest`, all records before the fork point are identical (asserted by the test).
* **Throughput.** A 3M-iteration busy loop (27.2M clnums), three runs each: `develop`'s plugin
  62.4–64.2 s, this branch 62.8–63.4 s (~430k insn/s). The syscall filter and the `_replay` writes
  cost nothing measurable.
* **Full suite.** Four full runs. The first, slower run (with benchmarks) reported 1 error that
  did not come back in the three later runs, and I did not capture which test it was. Every run also
  logs the existing `PytestUnhandledThreadExceptionWarning` from the legacy middleware's
  `qira_asm_file` ordering bug (Task 14 designs it out of the core; Task 6 removes the legacy
  code).

## Not verified

* **pc edits** (`qemu_plugin_set_pc` at the fork point). They are implemented, but no test edits
  the pc.
* **ppc, riscv64, arm, i386 and mips forks.** The fork/clone detection is arch-independent and
  x86_64 and aarch64 are tested. On mips the plugin cannot read or write registers, so only
  memory edits are possible there.
* **The legacy UI.** `qira_program.execqira` still raises `NotImplementedError` for `-qirachild`.
  Following CLAUDE.md (no new features on `qira.legacy`), the UI's `forkat` gets the core's
  `fork_at` in Task 21 (Socket.IO adapter). Traces started from the legacy UI have no
  `meta.json`, `env` or seed, so they cannot be forked.

## Limitations (documented, out of scope)

* **Instruction-level nondeterminism is not replayed:** `rdtsc`, `rdrand`, `cpuid`. Values derived
  from them can differ before the fork point; control flow only changes if the program branches
  on them.
* **For syscalls whose kernel-written buffer is unknown, only the return value is replayed.**
  Examples: `ioctl` (`TCGETS`), `recvmsg`, `sysinfo`, `poll`/`select` result sets, the non-x86_64
  `stat` family.
* **Signals** (timers, `SIGCHLD` delivery timing) are not replayed deterministically.
* **Threads** run for real during a replay. Per-thread replay is Task 16 (multithreaded programs).
* `set_tid_address` is replayed, not run, so `clear_child_tid` is not registered in the fork
  child. This only matters for threads.

## Open questions for the user

1. *Decided (user, 2026-12-11): option B, a minimal environment.* A traced program now gets only
   the system's variables (`core/tracers/guest_env.py`), plus `QIRA_TRACE_ENV` names and
   `qira-core trace --env NAME=VALUE`, so shell tokens never reach `meta.json` or `_env`
   (branch `feature/trace-env`). The original question:
   **`meta.json` now holds the guest's full environment** (`env`). A fork needs it to rebuild the
   identical initial stack. The `_env` dump already captured the first stack page, including
   envp, but now every variable is stored, which can include tokens from your shell. Is that OK
   for local traces? Alternatives: keep `env` in a separate `<id>_environ` with mode 0600, or
   trace with an explicit, minimal environment by default. Either way the Stage 2 API (Task 19)
   must not serve `env`.
2. **`setarch` becomes a runtime requirement** for forkable traces. It ships in util-linux, which
   is essential on Debian/Ubuntu (and in the Docker base images), so Task 4 needs nothing extra.
   Without it the backend logs a warning and traces still work, but forks may diverge.

## For the next tasks

* **Task 16 (threads):** the plugin's single `sc_*`/`sc_filtered` state is per-process. Per-vCPU
  scoreboards must cover the replay state too (`prec_pos` stays global, since syscall order is
  total under the write lock). `is_fork_like` already treats a `CLONE_VM` clone as a thread.
* **Task 21 (Socket.IO adapter):** implement `forkat(forknum, clnum, pending)` as
  `QemuPluginBackend.fork_at(forknum, clnum, registers=…, memory=…)`. The UI's pending edits map to
  `mods_for`: an address below `0x1000` is a register.
* **Task 22 (socat):** a fork child takes `stdin=`; the bind-server mode passes the accepted socket.
