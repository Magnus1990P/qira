# Task 16 — Stage 1E: multithreaded programs

**Branch:** `feature/threads` · **§3:** 1E · **Depends on:** Tasks 11, 13, 14 (and 15, in `develop`)

A trace of a multithreaded program now records three things:

* which thread ran each instruction;
* when each thread was created, by which thread, and when it exited;
* each thread's own registers.

qiradb and `qira.core` can follow one thread. The API (Stage 2) and the UI (Stage 3) parts of §3
1E are not part of this task.

## What landed

| Piece | Where | Notes |
|---|---|---|
| Per-thread tracer state | `tracers/qemu-plugin/qira.c` | QEMU linux-user runs every guest thread on its own vCPU, in parallel. The per-thread state moves into a **per-vCPU scoreboard** (`qemu_plugin_scoreboard`): previous register values, the syscall in flight, the clnum of the thread's current instruction, and its tid. **One lock** (`g_lock`) serializes every callback that writes records, and `clnum` is handed out under it, so `I` records are strictly increasing in the log. The lock makes an atomic clnum unnecessary. A vCPU's tid is `gettid()` on its own thread: QEMU linux-user passes host tids through, so this is the value `clone` returned. |
| Records stamped with their own thread's clnum | plugin | Memory accesses, syscalls and kernel writes carry the clnum of their thread's current instruction, not the last clnum handed out. After a thread switch, the register writes of a thread's previous instruction are written with *that* clnum. So a threaded log has records **out of clnum order** ("late" records). A new thread's initial registers are written at its first clnum, just before its `I` record. |
| `<id>_tidmap` | plugin → `core/threads.py`, qiradb | Sorted `(u32 start_clnum, u32 tid)` pairs, one per thread switch (host byte order). The first pair starts at 0, so it also covers the start-up records. |
| `<id>_threads.jsonl` | plugin → `core/threads.py` | `spawn` (tid, parent tid, the parent's `clone` return clnum, the new thread's first pc and first clnum), `fork` (a guest `fork()` child's only thread), `exit` (a thread's `exit`, or still alive when the process ended). A spawn has two halves (the parent's `clone` return and the child's first instruction) that can come in either order; the line is written once both are in. Both sidecars are closed **before** the log header, which readers wait for. `_syscalls.jsonl` gains `tid`. |
| Format | `core/models.py`, backend | `meta.json` `format_version` **2**, `threads: true` for every plugin trace. `core/db.py` accepts 1 and 2. A trace without the sidecars (format 1, legacy) is one thread. |
| qiradb | `qiradb/src/qiradb/Trace/*`, `qiradb.pyx`/`.pyi` | Reads `<log>_tidmap` while it ingests. New: `fetch_tid(clnum)`, `get_threads()` (tid, first/last clnum, instructions, switches), a **register history per thread** (`fetch_registers(clnum, tid)`), and an optional `tid` filter on `fetch_changes_by_clnum` and `fetch_clnums_by_address_and_type`. Late records are indexed by their clnum, so `fetch_changes_by_clnum` returns them after the clnum's own run. For a well-formed one-thread log every answer is unchanged. |
| Core | `core/threads.py` (new), `core/db.py`, `core/trace.py`, `core/analysis.py` | Readers and writers for both sidecars; `TidMap`; `ThreadInfo`; `Trace.threads()`/`tid()`. `TraceDB` passes `tid` through. `Trace.analyse(tid=…)` analyses one thread: `instruction_flow`/`analyse_calls` take a `tid`, and the depth map handles a flow that starts late. `_log_tail` waits for the last `I` record's clnum and skips late records of earlier clnums. |
| `R` records | `core/regaccess.py` | The running register state is kept per thread, so an `R` record reads the registers of the thread running the instruction. |
| Guest `fork()` | plugin | At the fork's entry, the files are flushed and their sizes noted. The child copies **exactly that much**: the parent keeps appending after the fork, and other threads may have buffered records in the meantime. The child also discards the inherited stdio buffers (`__fpurge`) instead of flushing them into the parent's files. This also fixes a race in Task 15, where the child copied whatever the parent had flushed by then. The child gets a `fork` event and a tidmap switch to its new tid. |
| Fixture | `tests/fixtures/src/threads.c` → `bin/{x86_64,aarch64}/threads` | The main thread starts two pthreads, then all three call `work(seed)` (seeds 0x1000/0x2000/0x3000, a bounded loop); the main thread joins both. It prints `work`'s address first, because the zig-built fixtures are stripped and keeping symbols would mean a 1 MB debug build. `tests_manual/thread_test.c` loops forever, so it could not be used. `build.sh` still produces byte-identical `loop`/`forktest` binaries. |

### Design choice: where a thread's register writes go

The plugin learns a thread's register writes only when that thread starts its *next* instruction
(by diffing registers then). By that time, other threads may have run. Three places to put them:

1. **At the thread's next clnum.** Every write would show up one instruction late in the thread's
   view, and with fine interleaving that is most writes.
2. **At the global last clnum.** That clnum belongs to another thread, so the write would be
   attributed to the wrong thread.
3. **At the thread's own previous clnum, out of order in the log (chosen).** Exact attribution.
   The cost is the late-record index in qiradb (one hash map, empty for one-thread logs) and the
   reference-model rule that specifies it.

## Done when → test

| Criterion | Test | Result |
|---|---|---|
| Functional test traces a threads program on x86_64: thread count | `tests/functional/test_threads.py::test_three_threads` | pass |
| Each spawn clnum matches a `clone` return in `_strace` | `…::test_each_spawn_is_a_clone_return` (and the returned value is the new tid) | pass |
| Per-thread register values | `…::test_per_thread_register_values` (`RDI` at `work`'s entry is each thread's own seed; the other threads' `RDI` at that clnum is not) | pass |
| Thread created/exited, by which thread | `…::test_three_threads`, `…::test_thread_exits` (exit events = `exit` syscalls by tid; the main thread ends with the process), `…::test_each_thread_starts_where_its_first_run_starts` | pass |
| The core can follow one thread | `…::test_core_thread_list` (`Trace.threads()` agrees with qiradb; instructions sum to the max clnum), `…::test_instruction_flow_of_one_thread` | pass |
| Interleaved log fully indexed | `…::test_every_record_is_found_by_its_clnum` (the log has late records; every record is returned by its clnum) | pass |
| One-thread programs unchanged | `…::test_one_thread_program_is_one_thread`; the whole existing suite (golden `loop`, fork/replay, multi-arch) | pass |
| aarch64 | `…::test_aarch64_threads` (`x0` at `work`'s entry per thread) | pass |
| Guest `fork()` child has its own thread | `tests/functional/test_fork_replay.py::TestGuestFork::test_child_trace_has_its_own_thread` | pass |
| Hypothesis round-trips for the `_tidmap`/`_threads.jsonl` reader/writer | `tests/unit/test_core_threads.py` (11: both round-trips, the plugin's byte layout, partial pairs, `TidMap`, the merge, fork child, one-thread fallback) | pass |
| qiradb per-thread queries + conformance with a synthetic two-thread log | `qiradb/tests/test_conformance_threads.py` (8 hand-written cases + a Hypothesis property test of 1–3 interleaved threads against `refmodel.RefTrace`) | pass |
| Core plumbing | `tests/unit/test_core_db.py` (format 2 + `tid` through `TraceDB`, `_log_tail` with late records), `test_core_regaccess.py` (per-thread `R`), `test_core_analysis.py` (one-thread flow, late-start depth map), `test_core_models.py` | pass |

`uv run pytest` → **282 passed** (with `--benchmark-disable`; 1 `ui`). ruff and mypy are clean.
`ruff format` still flags `src/qira/core/arch.py`, as before this task.
`tests/functional/test_threads.py` passed 6 times in a row; thread scheduling differs from run to
run, and the assertions do not depend on it.

## Verification

* **The fixture.** One x86_64 trace: 3 threads, 8,760 clnums, 823 thread switches. The threads
  really do interleave at instruction level under QEMU's parallel vCPUs.
* **Dynamic glibc.** A host `gcc -pthread` build of `threads.c` (PIE, dynamic, libraries not
  traced) gives 3 threads, and their instruction counts sum to the max clnum. Not a committed
  test: the build depends on the host's compiler.
* **Throughput** (one thread, the 3M-iteration busy loop, 27.2M clnums, three runs each in one
  session): `develop`'s plugin took 69.1–71.0 s; this branch took 64.7–65.1 s. The uncontended
  lock and the scoreboard lookups cost nothing measurable.
* **qiradb.** Same ingest time as before (160k-record benchmark: mean 216 ms against 222 ms on
  `develop`'s qiradb). All 43 existing conformance tests pass unchanged.

## Not verified

* **arm, i386, ppc, riscv64, mips threads.** The plugin code does not depend on the arch, but
  only x86_64 and aarch64 are tested.
* **Fork-at-clnum replay of a multithreaded trace.** Threads still run for real during a replay
  (Task 15), and their scheduling is not reproducible. When the syscall order differs from the
  parent's, the replay stops with its existing `libqira: replay … stopped` warning, and the run
  continues live. Deterministic thread replay would need recorded scheduling; that is out of
  scope.
* **A guest `fork()` from a process with several threads.** This is handled: the child copies the
  files up to the fork's flush point. But it is not tested. Records that other threads buffered
  between that flush and the fork stay in the parent's trace only.
* **Live (still-running) traces.** The plugin writes the log header at exit, so qiradb sees a
  trace only after it ends. The tidmap is complete by then. If a later stage updates the header
  while the program runs, the tidmap must be flushed before the log records it covers.

## Limitations

* **Before a thread's first traced instruction**, its memory accesses and syscalls are stamped
  with clnum 0. This only happens when libraries are not traced, for example a dynamic binary
  whose new thread starts in libc. The static fixtures trace from the first instruction.
* **Signals** are not attributed specially. A handler runs as the interrupted thread's next
  instructions.
* **The tidmap is in host byte order** (little-endian on x86_64/aarch64 hosts, the only ones
  QIRA targets). The Python reader assumes little-endian.
* **The legacy `web/` UI is not extended** (§3 1E). It reads the process-wide registers, which
  keep the old meaning: the last write by any thread.

## Open questions for the user

1. **Format 2 for every plugin trace.** A one-thread program also gets `format_version` 2, one
   tidmap pair and two lifecycle events. The alternative is to write format 2 only when a second
   thread appears, but readers would then need both paths for the same tracer. I kept it uniform.
2. **Thread-aware legacy UI?** Not planned (Stage 3 builds the lanes and thread selector). Until
   then, multithreaded traces in the legacy UI show the process view.

## For the next tasks

* **Task 17 (Wine spike):** Wine starts several threads (wineserver connection, etc.), so a
  Wine trace will exercise this. Expect many thread switches.
* **Task 19 (REST API):** `GET /api/v1/traces/{id}/threads` maps to `Trace.threads()`
  (`ThreadInfo`). The history endpoints take `tid` and pass it to `TraceDB.registers` /
  `changes` / `clnums_by_address`.
* **Task 20 (WebSocket):** thread spawn/exit events for live traces can tail `_threads.jsonl`.
* **Stage 4 (Rust qiradb):** the new conformance rules are in `qiradb/tests/refmodel.py`: late
  records, per-thread registers, `tid` filters, `get_threads`.
