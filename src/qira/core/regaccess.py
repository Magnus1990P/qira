"""Derive register-read (``R``) change records for an existing trace.

The QEMU plugin tracer records register **writes** (``W``) by diffing the register file at
instruction boundaries, but the plugin API cannot observe register **reads**. QIRA's UI and
data-flow analysis want them, so -- as the upgrade plan's §3 1A table prescribes -- they are
derived here, in the core, from capstone's ``regs_access``: for each executed instruction we
disassemble its bytes, ask capstone which registers it reads, and emit one ``R`` record per
tracked read register.

The records are written back into the change log so that qiradb ingests them (the log is the
only thing qiradb reads). ``R`` records for clnum *N* are inserted immediately after that
clnum's ``I`` record, keeping every clnum's records physically contiguous, which
``FetchChangesByClnum`` relies on. Each ``R`` carries the register's value as of the start of
the instruction (the running write state before the instruction's own ``W`` records), matching
the legacy tracer. In a multithreaded trace (Task 16) the running state is kept per thread
(``<id>_tidmap``): a ``W`` updates the state of the thread that ran its clnum, and an ``R``
reads the state of the thread running the instruction.

Instruction bytes come from the files mapped in ``<id>_base`` (the plugin's module map), the
same source the static analyser reads library code from
(:meth:`~qira.core.trace.Trace.load_base_memory`), so no separate disassembly file is needed (the
nixpkgs ``qemu-user`` is built without a disassembler, so ``<id>_asm`` is often empty).

The sub-register folding and the pc skip are arch-driven (:attr:`Arch.capstone_aliases`,
:attr:`Arch.read_skip`); see ``core/arch.py``. capstone only implements ``regs_access`` for
x86/arm/aarch64, so mips/ppc/riscv traces get no ``R`` records (``_disasm_pc`` catches the
``CsError`` and returns none), which is the documented Task 12 limit.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass

import capstone

from qira.core import log
from qira.core.arch import Arch
from qira.core.threads import TidMap


@dataclass(frozen=True)
class _Module:
  """One ``<id>_base`` line: the guest range ``[start, end)`` mapped from ``path`` at ``offset``."""

  start: int
  end: int
  offset: int
  path: str


def _parse_base(path: str) -> list[_Module]:
  """The modules in a ``<id>_base`` file (``lo-hi offset path`` lines); empty if it is absent."""
  mods: list[_Module] = []
  if not os.path.exists(path):
    return mods
  with open(path) as f:
    for ln in f:
      parts = ln.split()
      if len(parts) < 3 or "-" not in parts[0]:
        continue
      lo, hi = parts[0].split("-")
      try:
        mods.append(_Module(int(lo, 16), int(hi, 16), int(parts[1], 16), " ".join(parts[2:])))
      except ValueError:
        continue
  return mods


class _ByteReader:
  """Read guest bytes at a virtual address from the ``_base`` module map (cached fds)."""

  def __init__(self, mods: list[_Module]):
    self._mods = mods
    self._cache: dict[str, bytes] = {}

  def read(self, vaddr: int, length: int) -> bytes | None:
    """Up to ``length`` bytes at ``vaddr`` from the module mapping it, or ``None`` if unmapped."""
    for m in self._mods:
      if m.start <= vaddr < m.end:
        data = self._cache.get(m.path)
        if data is None:
          try:
            with open(m.path, "rb") as f:
              data = f.read()
          except OSError:
            data = b""
          self._cache[m.path] = data
        file_off = m.offset + (vaddr - m.start)
        chunk = data[file_off : file_off + length]
        return chunk or None
    return None


def _disasm_pc(md: capstone.Cs, arch: Arch, code: bytes, pc: int) -> tuple[tuple[int, ...], str]:
  """Disassemble one instruction at ``pc``; return its read register indices and its text.

  ``pc`` is the instruction's real address so rip-relative operands render correctly in the
  ``_asm`` text; it does not affect ``regs_access``.
  """
  try:
    insn = next(md.disasm(code, pc, count=1))
  except StopIteration:
    return (), ""
  text = ("%s %s" % (insn.mnemonic, insn.op_str)).strip()
  try:
    read_regs, _written = insn.regs_access()
  except capstone.CsError:
    # capstone implements regs_access only for x86/arm/aarch64; other arches get no R records.
    return (), text
  aliases = arch.capstone_alias_map
  skip = arch.read_skip
  out: list[int] = []
  seen: set[int] = set()
  for r in read_regs:
    name = insn.reg_name(r)
    if name is None or name in skip:
      continue
    # fold sub-/alias-registers (eax->rax, w0->x0, sl->R10); names that already match a slot
    # map to themselves. A read of an untracked register (xmm0, a flag on i386) is dropped.
    folded = aliases.get(name, name)
    idx = arch.register_index(folded)
    if idx is not None and idx not in seen:
      seen.add(idx)
      out.append(idx)
  return tuple(out), text


def _maybe_write_asm(
  trace_dir: str, run_id: int, disasm: dict[int, tuple[tuple[int, ...], str]]
) -> None:
  """Fill ``<id>_asm`` from the capstone disassembly when the plugin left it empty.

  The plugin writes ``<id>_asm`` via ``qemu_plugin_insn_disas``, but a ``qemu-user`` built
  without a disassembler (nixpkgs) produces nothing, so the file is empty. We already have the
  capstone text for every executed pc, so we write it in the ``"<pc>:  <text>"`` form of the
  legacy ``<id>_asm`` format (read by ``qira.legacy``'s ``read_asm_file`` until Task 6). An asm file the plugin already populated is
  left untouched.
  """
  asm_path = os.path.join(trace_dir, "%d_asm" % run_id)
  try:
    if os.path.exists(asm_path) and os.path.getsize(asm_path) > 0:
      return
  except OSError:
    return
  lines = ["%x:  %s" % (pc, text) for pc, (_idx, text) in sorted(disasm.items()) if text]
  if not lines:
    return
  try:
    with open(asm_path, "w") as f:
      f.write("\n".join(lines) + "\n")
  except OSError:
    pass


def annotate_reads(trace_dir: str, run_id: int, arch: Arch) -> int:
  """Insert ``R`` records into trace ``run_id`` in place; return how many were added.

  Idempotent-ish: re-running appends no duplicates because existing ``R`` records are dropped
  and recomputed. Register reads come from capstone's ``regs_access``, folded to QIRA slots via
  the arch's alias map; capstone supports that only for x86/arm/aarch64, so mips/ppc/riscv traces
  get no ``R`` records. Also fills an empty ``<id>_asm`` from the capstone disassembly.

  Args:
    trace_dir: The trace directory.
    run_id: The trace to rewrite.
    arch: The trace's architecture.

  Returns:
    The number of ``R`` records inserted.
  """
  log_path = os.path.join(trace_dir, str(run_id))
  base_path = os.path.join(trace_dir, "%d_base" % run_id)
  tidmap = TidMap.load(os.path.join(trace_dir, "%d_tidmap" % run_id))

  with open(log_path, "rb") as f:
    header = f.read(log.RECORD_SIZE)
    changes = log.read_log(f)

  reader = _ByteReader(_parse_base(base_path))
  md = capstone.Cs(arch.capstone_arch, arch.capstone_mode)
  md.detail = True

  regsize = arch.register_size
  reg_bytes = arch.register_count * regsize
  disasm_cache: dict[int, tuple[tuple[int, ...], str]] = {}

  out: list[log.Change] = []
  thread_regs: dict[int | None, dict[int, int]] = {}  # tid -> register state (None: no tidmap)
  added = 0
  for address, data, clnum, flags in changes:
    ctype = log.flag_to_type(flags)
    if ctype == "R":
      continue  # drop prior R records; we recompute them
    if ctype == "W" and address < reg_bytes and address % regsize == 0:
      thread_regs.setdefault(tidmap.tid(clnum), {})[address] = data
    out.append((address, data, clnum, flags))
    if ctype != "I":
      continue
    regvals = thread_regs.setdefault(tidmap.tid(clnum), {})
    pc = address
    cached = disasm_cache.get(pc)
    if cached is None:
      code = reader.read(pc, 16)
      cached = _disasm_pc(md, arch, code, pc) if code else ((), "")
      disasm_cache[pc] = cached
    indices, _text = cached
    rflags = log.IS_VALID | (regsize * 8)
    for idx in indices:
      addr = idx * regsize
      out.append((addr, regvals.get(addr, 0), clnum, rflags))
      added += 1

  _maybe_write_asm(trace_dir, run_id, disasm_cache)

  # rewrite: original header with an updated entry count (header + all records)
  # (atomically: a reader such as the server may have the log memory-mapped; see replace_file)
  new_header = struct.pack("I", len(out) + 1) + header[4:]
  body = b"".join(
    log._RECORD.pack(address, data, clnum, flags) for address, data, clnum, flags in out
  )
  log.replace_file(log_path, new_header + body)
  return added
