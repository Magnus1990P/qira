# Task 10 — Stage 1D: core foundation (`src/qira/core` spine + `qira trace` CLI)

**Branch:** `feature/core-foundation` · **Date:** 2026-11-28 · **§3:** 1D (part)

## Goal

A minimal `src/qira/core` spine that drives the **existing** x86_64 QEMU plugin tracer (Task 5) and
reads its trace back through new code — a testable end-to-end slice — without porting
analysis/static/program (Task 14) or changing the plugin C (Tasks 11/12).

## What was done

New package `src/qira/core/` plus `src/qira/config.py` and `src/qira/cli.py`:

| Module | What it is |
|---|---|
| `core/log.py` | Port of `middleware/qira_log.py`: `read_log`/`write_log`/`get_log_length`/`flag_to_type` over the 24-byte `QQII` record, plus `read_mods`/`write_mods`. `flag_to_type` is reconciled with the C++ `get_type_from_flags` — it adds the `s` (syscall, `IS_SYSCALL 0x08000000`) and `?` (invalid) types the legacy Python version lacked. |
| `core/arch.py` | Frozen `Arch` dataclass unifying the four scattered legacy arch sources (`arch.py` register lists, `identify_program` e_machine map, `static2/loader.get_arch`, `static2/model.CsInsn` capstone modes). Distinct `mips`/`mipsel` and arm/aarch64 instances replace the runtime list mutations. `detect_arch(path)` reads an ELF header (EI_DATA + e_machine). Registries `ARCHES` (name + aliases) and `BY_E_MACHINE` ((e_machine, big_endian)). |
| `core/models.py` | pydantic models: `TraceMeta` (the `<id>.meta.json` sidecar, with `save`/`load`), `ArchInfo`, `BinaryInfo`, `Change`, `RegisterSnapshot`, `MemoryBlock`, `Syscall`, `PageMap`, `Instruction`, `TraceInfo`. |
| `config.py` | Immutable `QiraConfig` built from the `QIRA_*` env mapping (`from_env`), replacing the legacy global-mutable `qira_config`. `with_overrides` for the CLI. |
| `core/db.py` | `open_trace(dir, id)` / `TraceDB` — a wrapper over `qira.legacy.qiradb.PyTrace` that takes the register layout from `meta.json` (arch fallback when absent). Exposes `min/maxclnum`, `registers`, `memory`, `changes`, `pmaps`. |
| `core/tracers/base.py` | `TracerBackend` ABC (`build_command`, `trace`, `fork_at`) + `TraceResult`. |
| `core/tracers/qemu_plugin.py` | `QemuPluginBackend` — reproduces `qira_program.plugin_command`, runs `qemu-x86_64 -plugin libqira.so,dir=,run=,asm=[,tracelibs=on] BIN ARGS` via `subprocess`, and writes `<id>.meta.json` after the run. x86_64 only (others raise, Task 12). |
| `cli.py` | click `qira trace BINARY [ARGS]...` (`--trace-dir`, `--asm`), installed as the `qira-core` console script (kept separate from the legacy `qira` launcher; unified in Stage 2). |

`pyproject.toml`: added `click>=8.1` and `pydantic>=2`, the `qira-core` script, and the
`qira.core`/`qira.core.tracers` packages.

**Scope guard (rule 8, relaxed for the `qira.core`/click work this task introduces):** no
analysis/static/program port (Task 14), no plugin C change (Tasks 11/12), and `fork_at` raises
`NotImplementedError` (Task 15). `asyncio` process control (§3 1D) is deferred to the server
(Stage 2); a synchronous `subprocess` is enough for the CLI here.

## How it was verified

Commands from the devenv shell (prefix per CLAUDE.md rule 4):

* End-to-end: `qira-core trace tests/fixtures/bin/loop --trace-dir $T --asm $T/asm` →
  `0`, `0.meta.json` (`arch=x86_64`, `qemu=11.1.2`, `sha1=531a2752…`), `0_base`, `0_strace`.
  `core.db.open_trace($T, 0)` (no arch arg → uses `meta.json`) → `maxclnum == 149`, `RIP` present,
  17 registers.
* `uv run pytest` → **85 passed** (was 60; +25 new), 1 pre-existing legacy warning
  (`qira_program.read_asm_file` thread, unrelated).
* `ruff check` + `ruff format --check` on `src tests` → clean; `mypy` (`src/qira`) → no issues.
* Coverage (CI gate `--cov-fail-under=35`): **54%** total; new modules `log` 100%, `models` 99%,
  `arch` 96%, `config` 90%, `db` 87%, `tracers/base` 95%, `qemu_plugin` 77%, `cli` 44%.

### Criterion → test

| Done-when criterion | Test(s) |
|---|---|
| `qira trace loop` produces a trace + meta.json | `tests/functional/test_core_trace.py::test_capture_and_read_back_via_meta` (qemu-gated) |
| `qira.core` opens it via meta.json and queries it | same test; `test_open_golden_loop_with_arch_fallback` (no qemu, arch fallback) |
| meta.json is self-describing (no arch.py needed) | `test_core_models.py` (round-trip); `test_open_without_meta_or_arch_raises` |
| arch descriptors unified, no runtime mutation | `test_core_arch.py` (frozen, mips≠mipsel, counts, e_machine/capstone) |
| log reader/writer ported, flags reconciled | `test_core_log.py` |
| config from `QIRA_*`, immutable | `test_core_config.py` |
| CLI wired | `test_cli_core.py` (CliRunner) |

## Not verified / notes

* The qemu-gated functional test (`test_capture_and_read_back_via_meta`) **skips in CI** (no
  plugin-enabled QEMU on the runner); it passes in the devenv shell. Same skip pattern as the Task 5
  tracer tests.
* `core/db.py` bridges to `qira.legacy.qiradb` for now; Task 13 builds qiradb as a standalone wheel
  and `core/db.py` keeps the same `meta.json`-driven interface.

## Open questions for the user

1. The new CLI is installed as **`qira-core`** to avoid clobbering the legacy `qira` web launcher.
   Stage 2 unifies them (and Task 6 removes the legacy one). OK to keep that name until then?

## What the next task needs to know

* **Task 11** (x86_64 fidelity): the plugin can now be driven through `QemuPluginBackend`. Have the
  plugin emit `meta.json` itself (the backend writes it today); `R` records are "derived in core"
  from capstone — `core/arch.py` has `capstone_arch`/`capstone_mode` ready. Refresh
  `tests/fixtures/golden/loop/` and add a `TraceMeta` for it so `core.db` opens it without the arch
  fallback.
* **Task 13** (qiradb): the conformance target is the `PyTrace` surface `core/db.py` uses; keep the
  `meta.json` → register-layout mapping.
* **Task 14** (core rest): build `core/binary.py` (LIEF) on `detect_arch`; `core/program.py`/
  `trace.py` replace the legacy constructor-thread/asm-file bug; reuse `core/models.py`.
