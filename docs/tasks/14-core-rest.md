# Task 14 — Stage 1D: core package (rest)

**Branch:** `feature/core-rest` · **§3:** 1D · **Depends on:** Tasks 10, 11

Finishes the `src/qira/core` port begun in Task 10, so the core can identify a binary, read its
static view, open a recorded trace, and run the trace analyses — all without the legacy web stack,
the `qiradb`-only path and the QEMU plugin aside.

## What landed

| Legacy | New | Notes |
|---|---|---|
| `qira_program.identify_program` + `static2/loader.get_arch` | `core/binary.py` | `identify(path) -> BinaryInfo`. ELF arch from the header (`core.arch`); PE/Mach-O via **LIEF**. The two scattered sniffers are now one. |
| `static2/` | `core/static/` (`model`, `loader`, `analyzer`, `store`) | Python 3 / capstone 5. Disassembly is driven by an `Arch` descriptor, not a loose arch string; the dead BAP path is gone; the disabled pickle cache is replaced by an opt-in **JSON name cache** keyed by SHA-1. |
| `qira_program.Program` / `Trace` | `core/program.py`, `core/trace.py` | **No threads in the constructors**, no global `/tmp/qira_binary` symlink, no `tregs` tuple. Explicit `TraceStore(path)`; static analysis via `Program.analyze()`; trace analysis computed lazily and cached. |
| `qira_analysis.py` | `core/analysis.py` | The five kept analyses as pure functions over `(db, static, arch)`: `instruction_flow`, `hacked_depth_map`, `analyse_calls`, `vtimeline_picture`, `slice`. |
| — | `core/db.TraceDB.raw_registers` | The index-aligned register vector the call-ABI analysis needs. |
| — | `qira info` / `qira show` | CLI: identify + static summary; open a trace and print registers/pc/syscall counts. |

The `qira_asm_file` ordering bug is designed out: there is no shared mutable asm-file handle and no
constructor thread racing it — `Trace.load_base_memory()` reads the per-run `_base` map directly so
the static disassembler can see library code, and analysis is pulled on demand.

LIEF (`lief>=1.0.0`, Quarkslab) was added as a dependency for PE/Mach-O identification.

## Done when → test

| Criterion | Test |
|---|---|
| `qira.core` identifies ELF/PE and their arch | `tests/unit/test_core_binary.py` (loop→elf/x86_64; fibonacci32/64.exe→pe/i386,x86_64; rejects non-binary) |
| static analysis matches the legacy oracle on `loop` | `tests/unit/test_core_static.py` (arch, entry 0x400440, main 0x400536, `push rbp`, jump dests, segment memory, functions; JSON cache round-trip) |
| the analyses work | `tests/unit/test_core_analysis.py` (ABI guess, depth-map helpers, timeline PNG) + `tests/functional/test_core_program.py::test_analysis_runs` |
| open a trace via `qira.core` → registers/memory/instructions/syscalls | `tests/functional/test_core_program.py` (checked against `golden/loop/queries.json`: 149 clnums, all sampled registers and memory bytes match; `brk` syscall with ret; base-fill covers libraries) |
| CLI surface | `tests/unit/test_cli_core.py` (`info` on the ELF) |

`uv run pytest` → **175 passed**. ruff and mypy clean.

## Not in scope / deferred

- Multi-arch disassembly is wired (the `Arch` descriptors cover arm/aarch64/mips/ppc and thumb),
  but only x86_64 is exercised here; per-arch fixtures come with Task 12.
- `analyse_calls` leaves tiny prologue-only callees as `UNKNOWN` ABI — the same heuristic outcome
  as the legacy code on a 149-instruction trace; not a regression.
- Fork/replay (`Trace._forkbase` reads the lineage but the plugin can't yet fork) is Task 15.
