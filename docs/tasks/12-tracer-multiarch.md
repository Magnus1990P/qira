# Task 12 — Stage 1A: multi-architecture tracer

**Branch:** `feature/tracer-multiarch` · **§3:** 1A (Architectures / Build)

## Goal

Trace i386, arm, aarch64, mips/mipsel, ppc and riscv64 with the one QEMU-plugin tracer that until
now handled x86_64 only, make the plugin's register layout data-driven, move its build to Meson,
widen Docker's QEMU targets, and add per-arch golden fixtures.

## What changed

**Single source of truth.** `src/qira/core/arch.py` is now the one place the register layouts live.
Each `Arch` gained `plugin_register_names` (the gdb register read into each QIRA slot),
`pc_index`/`sp_index`, `capstone_aliases` and `read_skip`. `RISCV64` is new, and arm/aarch64/ppc
gained their status-register slots (CPSR, MSR/CR/XER). i386 was kept at its 9-slot legacy view so
the committed `hello_trace` golden stays byte-identical.

Two generators render the C the plugin compiles, and unit tests fail if either drifts:

- `tools/gen_plugin_arch.py` → `tracers/qemu-plugin/arch_layout.h` (per-target register map).
- `tools/gen_syscall_tables.py` → `syscalls_<arch>.h` + `syscalls.h`, from musl's own
  `bits/syscall.h` (bundled with the `ziglang` wheel). This is custom code only in the sense of a
  renderer; the numbers are musl's, versioned with the pinned toolchain. No maintained package
  ships these tables as C, and the alternative (a partial Linux clone) is a ~250 MB dependency just
  to regenerate.

**Plugin (`qira.c`).** Picks a `qira_arch_layout` by `info->target_name` (clear error for an unknown
one, instead of rejecting everything but x86_64), reads 4- and 8-byte registers with a big-endian
byte swap, parses `_base` for ELF32/64 in either endianness, and resolves the special syscalls by
name from the active table (`read`/`uname`/`statx` kernel-write recording is arch-independent;
`struct stat` recording stays x86_64-only; `mmap2`'s page-offset is scaled). Built with Meson
(`meson.build` + `meson_options.txt`) in place of the Makefile.

**Core.** The `qemu_plugin` backend traces any arch with a layout. `regaccess` folds capstone
sub-registers via `Arch.capstone_aliases` and skips the pc via `Arch.read_skip` — which fixes the
old x86-centric `_SKIP={"ip"}` that would have dropped arm R12 reads. `compare_traces.py` takes its
arch table from `qira.core.arch`. The middleware launcher (`qira_program.py`, deleted in Task 6)
uses the plugin for every arch it supports, so `./qira <arm-binary>` no longer falls back to the
broken `qira-arm` symlink.

**Docker.** `QEMU_TARGETS` widened to the eight `-linux-user` targets; the plugin is built with
Meson in the `qemu-build` stage.

## Register-API probe (the key risk)

Running `qemu_plugin_get_registers()` under each `qemu-<arch>` (11.1.2):

| arch | core GPRs exposed | R records | notes |
|---|---|---|---|
| x86_64, i386 | yes (rax…, eax…) | yes | capstone `regs_access` |
| arm | r0–r12, sp, lr, pc, cpsr | yes | gdb names the R12 slot `r12` |
| aarch64 | x0–x30, sp, pc, cpsr | yes | w-views folded onto x-regs |
| ppc | r0–r31, pc, msr, cr, lr, ctr, xer | no | big-endian; capstone has no ppc `regs_access` |
| riscv64 | x0–x31 (ABI names), pc | no | rv64gc; capstone needs `CS_MODE_RISCVC` |
| **mips/mipsel** | **none** | no | **the QEMU mips target exposes no registers through the plugin API** |

So **mips records I/L/S and the pc only** (W == I, no register file, no `_env` — the sp is not
readable). This was the planned risk; it still gives the expected instruction sequence. The gap is
a QEMU limitation, documented in `core/arch.py` and the golden README.

## Done-when → test

| Criterion | Test | Result |
|---|---|---|
| Register layout data-driven; header matches arch.py | `unit/test_plugin_arch_layout.py::test_arch_layout_header_matches_arch_py` | pass |
| Per-arch descriptors, pc/sp indices, aliases, riscv64 | `unit/test_core_arch.py` (12 tests) | pass |
| Syscall numbers wired to the right per-arch tables | `unit/test_plugin_arch_layout.py::test_syscall_numbers_match_the_kernel_abi` | pass |
| regaccess arch-driven (arm `ip`/R12 not dropped) | `unit/test_core_regaccess.py::test_alias_map_is_arch_specific` | pass |
| arm/aarch64/mips (+i386/mipsel/ppc/riscv64) give the expected instruction sequence | `functional/test_multiarch_tracer.py::test_instruction_sequence` (8 arches) | pass |
| `write` syscall resolved + the computed byte captured | `functional/test_multiarch_tracer.py::test_write_syscall_recorded` (8 arches) | pass |
| Golden fixtures reproduce from committed bytes | `functional/test_golden.py::test_multiarch_golden_queries_reproduce` (arm, aarch64, mips, ppc, riscv64) | pass |
| x86_64 unchanged | existing `test_golden.py` loop/hello cases | pass |

`uv run pytest -m "unit or functional"` → **168 passed**. Captured record counts (golden fixtures):

| arch | I | W | R | L | S | `_env` |
|---|---|---|---|---|---|---|
| arm | 1743 | 2812 | 1498 | 284 | 282 | yes |
| aarch64 | 1949 | 3238 | 1771 | 253 | 384 | yes |
| mips | 2019 | 2019 | 0 | 262 | 259 | no |
| ppc | 2150 | 3728 | 0 | 265 | 276 | yes |
| riscv64 | 2172 | 3187 | 0 | 259 | 399 | yes |

Big-endian correctness was checked directly: ppc `r1` reads back as descending stack addresses
(0x407ff5c0, 0x407ff5b0, …) and every pc register write equals its `I` record address.

## Test binaries

`tests/fixtures/src/loop.c` (a tiny counted loop + one `write`) is cross-built by
`tests/fixtures/src/build.sh` with `zig cc` (the opt-in `cross` dependency group) into static musl
ELFs under `tests/fixtures/bin/<arch>/loop` — a few KB each. mips needs the soft-float `musleabi`
ABI; arm is forced to `-marm` so it matches capstone's `CS_MODE_ARM`. Golden fixtures are captured
by `tests/fixtures/golden/capture_multiarch.sh`.

## Gaps / out of scope

- **mips registers**: not observable through the QEMU 11.1 plugin API (above). Would need the
  legacy mips tracer or a QEMU change.
- **R records on mips/ppc/riscv64**: capstone implements `regs_access` only for x86/arm/aarch64, so
  these arches get no register-read records. `regaccess` degrades gracefully.
- **i386 flags/segments**: deliberately not added (kept the 9-slot legacy view so the committed
  i386 golden is unchanged); it can grow them later as x86_64 did in Task 11b.
- **arm Thumb**: fixtures are built `-marm`; Thumb-mode disassembly/decoding is not handled.
- **x86_64 lazy EFLAGS**: still a plugin-API limit (Task 11b), unchanged here.
- **Docker build**: the widened `QEMU_TARGETS` + Meson build need a podman/Docker run, which the
  user runs (`docker/test.sh`).
