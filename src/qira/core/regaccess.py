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
the legacy tracer.

Instruction bytes come from the files mapped in ``<id>_base`` (the plugin's module map), the
same source ``static2`` disassembles from, so no separate disassembly file is needed (the
nixpkgs ``qemu-user`` is built without a disassembler, so ``<id>_asm`` is often empty).
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass

import capstone

from qira.core import log
from qira.core.arch import Arch

# capstone sub-register name (lower-case) -> the 64-bit register it belongs to. Built so a read
# of eax/ax/al/ah all count as a read of RAX, etc. rflags/eflags map to the EFLAGS slot.
_SUBREG_TO_FULL: dict[str, str] = {}


def _add_family(full: str, *subs: str) -> None:
  _SUBREG_TO_FULL[full] = full
  for s in subs:
    _SUBREG_TO_FULL[s] = full


_add_family("rax", "eax", "ax", "al", "ah")
_add_family("rbx", "ebx", "bx", "bl", "bh")
_add_family("rcx", "ecx", "cx", "cl", "ch")
_add_family("rdx", "edx", "dx", "dl", "dh")
_add_family("rsi", "esi", "si", "sil")
_add_family("rdi", "edi", "di", "dil")
_add_family("rbp", "ebp", "bp", "bpl")
_add_family("rsp", "esp", "sp", "spl")
for _n in range(8, 16):
  _add_family("r%d" % _n, "r%dd" % _n, "r%dw" % _n, "r%db" % _n)
for _seg in ("cs", "ss", "ds", "es", "fs", "gs"):
  _SUBREG_TO_FULL[_seg] = _seg
# capstone names the flags register differently across its disassemblers / versions
for _fl in ("rflags", "eflags", "flags"):
  _SUBREG_TO_FULL[_fl] = "eflags"

# every instruction reads rip (next-pc / rip-relative addressing); the legacy tracer did not
# record that as an R, so neither do we -- it would be noise on every clnum.
_SKIP = {"rip", "eip", "ip"}


@dataclass(frozen=True)
class _Module:
  start: int
  end: int
  offset: int
  path: str


def _parse_base(path: str) -> list[_Module]:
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
    return (), text
  out: list[int] = []
  seen: set[int] = set()
  for r in read_regs:
    name = insn.reg_name(r)
    if name is None or name in _SKIP:
      continue
    full = _SUBREG_TO_FULL.get(name)
    if full is None:
      continue
    idx = arch.register_index(full)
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
  capstone text for every executed pc, so we write it in the ``"<pc>:  <text>"`` form the
  reader (``qira_program.read_asm_file``) expects. An asm file the plugin already populated is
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
  and recomputed. Only x86-style register reads from capstone are supported; other arches get
  their reads once their descriptors are data-driven (Task 12).
  """
  log_path = os.path.join(trace_dir, str(run_id))
  base_path = os.path.join(trace_dir, "%d_base" % run_id)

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
  regvals: dict[int, int] = {}
  added = 0
  for address, data, clnum, flags in changes:
    ctype = log.flag_to_type(flags)
    if ctype == "R":
      continue  # drop prior R records; we recompute them
    if ctype == "W" and address < reg_bytes and address % regsize == 0:
      regvals[address] = data
    out.append((address, data, clnum, flags))
    if ctype != "I":
      continue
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
  new_header = struct.pack("I", len(out) + 1) + header[4:]
  with open(log_path, "wb") as f:
    f.write(new_header)
    for address, data, clnum, flags in out:
      f.write(log._RECORD.pack(address, data, clnum, flags))
  return added
