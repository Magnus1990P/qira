# Task 11b — Stage 1A: x86_64 register fidelity

**Branch:** `feature/tracer-registers` · **§3:** 1A (register part) · **Depends on:** Task 11 (in `develop`)

## Goal

Bring the x86_64 QEMU-plugin trace to register-level parity with the legacy capture: full register
**writes** (`W`) including rip on every instruction and the eflags/segment slots, and register
**reads** (`R`), which the plugin API cannot observe and so are derived in the core from capstone.
Then refresh the `loop` golden fixture and invert the "plugin gap" acceptance assertions.

## What was done

### 1. Widened the x86_64 register layout (`src/qira/core/arch.py`)

`X86_64.register_names` grew from 17 slots to **30** so a change's `address = index * 8` can address
the new registers:

| index | 0–16 | 17 | 18–21 | 22–27 | 28–29 |
|---|---|---|---|---|---|
| reg | RAX…R15, RIP (as before) | EFLAGS | *(padding)* | CS SS DS ES FS GS | FS_BASE GS_BASE |

Indices 18–21 are deliberate unnamed padding: the legacy geohot QEMU **fork** wrote the lazy-flag
internals (`cc_dst`/`cc_src`/`cc_src2`/`cc_op`) there, which the plugin API cannot read, so the slots
are kept (to keep a legacy capture's offsets readable) but carry nothing. `register_count` is taken
from `register_names`, so qiradb (`core/db.py`, sized from `meta.json`) widens automatically — no
constructor-argument change.

### 2. Full `W` records in the plugin (`tracers/qemu-plugin/qira.c`)

* The plugin now reads the full tracked set each instruction boundary (GPRs, eflags, cs/ss/ds/es/fs/gs,
  fs_base/gs_base) and diffs them, instead of just the 17 GPRs+rip.
* **rip is handled specially.** `qemu_plugin_read_register` returns the *translation-block* start for
  the guest pc, not the per-instruction value, so rip is **not** read from the API. Instead it is
  written directly in `insn_exec` as the instruction's own pc, at the instruction's clnum, so
  `fetch_registers(N)[rip] == pc[N]` (what a debugger shows). Verified: rip equals the I-record pc for
  all 149 instructions of `loop` (the old code matched 0/149 because it attributed rip to the previous
  clnum).

### 3. `R` records derived in the core (`src/qira/core/regaccess.py`, **new**)

The plugin API cannot see register reads, so — as §3 1A prescribes — they are derived after the run:

* For each executed pc, read the instruction bytes from the files mapped in `<id>_base` (same source
  `static2` uses; the nixpkgs `qemu-user` has no disassembler, so `<id>_asm` is unreliable as a byte
  source), disassemble one instruction with **capstone** (`detail=True`), and take `regs_access()[0]`.
* Map capstone sub-register names to the arch's register index (eax/ax/al/ah → RAX, r9d → R9,
  rflags/eflags → EFLAGS, cs…gs → their slots). rip reads are dropped (every instruction reads it;
  the legacy tracer did not record them either).
* Emit one `R` record per read register at the instruction's clnum, carrying the register's value at
  the start of the instruction (the running write state), and **fold them back into the change log**
  so qiradb ingests them. `R` records are inserted immediately after that clnum's `I` record, so every
  clnum's records stay physically contiguous (`FetchChangesByClnum` depends on that). The log header's
  entry count is updated.
* The same pass **fills `<id>_asm`** from the capstone text (`"<pc>:  <mnemonic op_str>"`, the form
  `qira_program.read_asm_file` expects for x86) when the plugin left it empty; a populated `_asm` is
  left untouched.

`QemuPluginBackend.trace` runs the pass automatically after the capture (failures are swallowed — a
trace without `R` beats no trace). The legacy capture path's functional test runs it explicitly.

### 4. PIE `_base` fix (found while testing)

`write_base` wrote the main binary's `PT_LOAD` segments at their file `p_vaddr`, which is 0-based for
a PIE (`ET_DYN`). It now adds the load bias (`qemu_plugin_start_code()` minus the lowest executable
`PT_LOAD`'s `p_vaddr`), so a PIE's own instructions fall inside its `_base` module. `loop` is
`ET_EXEC` (bias 0, unchanged); checked against a PIE (`/bin/ls`): all 28 286 main-module I-records now
map inside the binary's `_base` range (previously 0).

### 5. Golden fixture + acceptance tests

* `tests/fixtures/golden/loop/` recaptured with the full pipeline: now has `R`, full `W`, resolved
  syscall names, `0_syscalls.jsonl`, `0_env`, library modules in `0_base`, a populated `0_asm`, and a
  `0.meta.json`. `queries.json` regenerated from the committed bytes (shape unchanged; the golden view
  is the legacy 17 x86-64 registers, whose **values** vary per capture by ASLR).
* `tests/functional/test_compare_traces_capture.py`: the `test_remaining_plugin_gaps` assertion
  (`R == 0`) is replaced by `test_register_reads_and_writes_present` (R present, 149 rip writes,
  segment/TLS W present) and `test_asm_file_is_populated`.

## Verification

In the devenv shell, `export …; make -C tracers/qemu-plugin; uv run --env-file .env pytest`:

| Criterion (Task 11b "Done when") | Test / evidence | Result |
|---|---|---|
| golden `loop` carries R records | `test_register_reads_and_writes_present`; golden `0` has 133 R | ✅ |
| full W (rip every insn, segments) | `test_register_reads_and_writes_present` (149 rip W, seg W present); `rip == pc[N]` 149/149 | ✅ |
| resolved syscall names + jsonl | `test_syscall_names_are_resolved` (from Task 11, still green) | ✅ |
| library `_base` + `_env` | `test_base_tracks_libraries_and_env` | ✅ |
| populated `_asm` | `test_asm_file_is_populated`; golden `0_asm` filled from capstone | ✅ |
| inverted acceptance tests pass | `uv run pytest -m "unit or functional"` → **98 passed** | ✅ |
| R derivation unit-tested | `tests/unit/test_core_regaccess.py` → 9 passed (mapping, contiguity, values, idempotency, asm) | ✅ |

`tests/compare_traces.py samples/legacy <capture>`: the main-binary instruction sequence is identical
(149/149); R and W are present on both sides (the "B has no R records" note is gone). Register
**values** and syscall **order/returns** still differ — ASLR and the libc version (Ubuntu 16.04
`ld-2.23` vs nixpkgs glibc), the documented Task 2 environment differences, not port bugs.

**Throughput** (tracing `ls /usr/include`, ~240k instructions, Task 5 method): plugin capture
~0.67–0.78 s (was ~0.57 s; +20–35 % for the full register diff + per-instruction rip), i.e.
~310–360k instructions/s. The core `regaccess` pass adds ~4.2 s for that run (capstone disassembly +
log rewrite, in Python); it is a one-time post-processing step, not part of the live trace.

## Known limitation — EFLAGS arithmetic condition codes

**The QEMU 11.1 plugin register API returns `eflags` without the lazily-computed arithmetic flags.**
`qemu_plugin_read_register("eflags")` returned a constant `0x202` (IF + bit 1) across every
instruction of `loop`, including `cmp`/`sub`/`test` (confirmed with a throwaway probe plugin). QEMU
keeps CF/ZF/SF/OF/AF/PF lazily in `cc_src`/`cc_dst`/`cc_op` and only materialises them on demand; the
plugin read path does not, and those internals are not exposed as plugin registers.

Consequence: the `EFLAGS` slot records only the non-lazy bits (IF/DF/…); the condition codes are not
captured. The legacy tracer avoided this because it was a **patched** QEMU with direct `CPUX86State`
access (it wrote `cc_*` at indices 18–21). Options if the condition codes are ever needed: recompute
them in `regaccess` from the operation and operands of each flag-setting instruction (capstone gives
the mnemonic; the values are in the `W`/`L` records), or build QEMU with a small patch that computes
eflags for the plugin. Neither is in scope for Stage 1A; the `R`/`W` fidelity the UI and data-flow
analysis need (which registers each instruction reads and writes, and their values) is complete.

## For the next task

* Task 12 (multi-arch) must make `regaccess` arch-driven: the sub-register→full-register map and the
  rip-skip are x86-specific. The capstone `regs_access` approach itself is arch-agnostic.
* The `regaccess` pass belongs to the capture pipeline; when Task 14 builds the full core `program`/
  `trace`, keep running it on every new capture (it is already called from `QemuPluginBackend.trace`).
