"""Architecture descriptors for QIRA core.

One frozen :class:`Arch` per supported architecture, unifying what the legacy code spread
across four places: the register lists in ``middleware/arch.py``, the ELF ``e_machine`` map in
``qira_program.identify_program``, ``static2/loader.get_arch`` and the capstone modes in
``static2/model.CsInsn``. Instances are immutable, so the legacy runtime mutations
(``arch.MIPSREGS[2:-1] = …``, ``arch.ARMREGS[2] = True``) are replaced by distinct instances
(``mips`` vs ``mipsel``; little- vs big-endian arm/aarch64).

Register layout matches the trace format: a register change's ``address`` is ``index *
register_size`` where ``index`` is the position in :attr:`Arch.register_names` (``None`` entries
are padding that keeps the index aligned with qiradb). The canonical :attr:`Arch.name` matches the
QEMU user target (``x86_64``), with the legacy hyphenated spelling (``x86-64``) kept as an alias.

The descriptors are data-driven (Task 12): :attr:`Arch.plugin_register_names` is the register
each slot reads through the QEMU plugin API, and ``tools/gen_plugin_arch.py`` generates the
plugin's C layout header (``arch_layout.h``) from :data:`ALL_ARCHES`. Supported: i386, x86_64,
arm, aarch64, mips/mipsel (no plugin-readable registers: only the pc), ppc and riscv64.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import capstone

# ELF e_machine values (read with the ELF's own endianness, unlike identify_program which read
# them little-endian and so saw byte-swapped values for big-endian targets).
EM_386 = 0x03
EM_MIPS = 0x08
EM_PPC = 0x14
EM_ARM = 0x28
EM_X86_64 = 0x3E
EM_AARCH64 = 0xB7
EM_RISCV = 0xF3


@dataclass(frozen=True)
class Arch:
  """An immutable architecture descriptor.

  Attributes:
    name: Canonical name, the QEMU user target's (``x86_64``).
    register_names: The trace's register slots in order; ``None`` is padding.
    register_size: Bytes per register slot.
    big_endian: The guest's byte order.
    qemu_target: The ``qemu-<target>`` to run.
    capstone_arch: capstone ``CS_ARCH_*`` value.
    capstone_mode: capstone ``CS_MODE_*`` flags.
    e_machine: The ELF ``e_machine`` value.
    pc_index: Slot of the program counter, written from the executed instruction's address.
    sp_index: Slot of the stack pointer, or ``None``.
    plugin_register_names: The gdb register name the QEMU plugin reads for each slot, aligned
      with ``register_names``; ``None`` for a slot not read from the API (padding, the pc).
    call_mnemonics: Mnemonics of call instructions.
    aliases: Other names :func:`by_name` accepts.
    capstone_aliases: ``(capstone name, layout register)`` pairs folding sub-registers into
      slots (``eax`` -> ``RAX``), used by [regaccess][qira.core.regaccess].
    read_skip: capstone register names not recorded as reads (the pc).

  Raises:
    ValueError: ``plugin_register_names`` is set but not aligned with ``register_names``.
  """

  name: str
  register_names: tuple[str | None, ...]
  register_size: int
  big_endian: bool
  qemu_target: str
  capstone_arch: int
  capstone_mode: int
  e_machine: int
  # index of the program counter slot. It is written from the executed instruction's address,
  # not read through the plugin register API (so plugin_register_names is None there).
  pc_index: int
  # index of the stack pointer slot. The tracer reads it for the initial-stack (_env) dump when
  # plugin_register_names[sp_index] is set (the mips plugin API exposes no registers, so it is
  # None there and no _env is written); compare_traces samples stack memory at this slot.
  sp_index: int | None = None
  # gdb register name the QEMU plugin reads for each slot, aligned 1:1 with register_names.
  # None means the slot is not read from the API (padding, or the pc, filled from the insn).
  # Replaces the plugin's hardcoded X64_BY_INDEX; tools/gen_plugin_arch.py emits the C header.
  plugin_register_names: tuple[str | None, ...] = ()
  call_mnemonics: tuple[str, ...] = ()
  aliases: tuple[str, ...] = ()
  # capstone sub-/alias-register name (lower-case) -> the layout register it folds into, so a
  # read of eax counts as a read of RAX, w0 as x0, sl as R10, etc. (core/regaccess.py).
  capstone_aliases: tuple[tuple[str, str], ...] = ()
  # capstone register names to ignore as reads: the pc (every instruction "reads" it), which the
  # legacy tracer did not record. Per-arch so arm's "ip" (R12) is not dropped the way x86's was.
  read_skip: tuple[str, ...] = ()

  def __post_init__(self) -> None:
    if self.plugin_register_names and len(self.plugin_register_names) != len(self.register_names):
      raise ValueError(
        "%s: plugin_register_names (%d) must align with register_names (%d)"
        % (self.name, len(self.plugin_register_names), len(self.register_names))
      )

  @property
  def register_count(self) -> int:
    """Number of register slots (padding included), as qiradb expects."""
    return len(self.register_names)

  def register_index(self, name: str) -> int | None:
    """Index of a named register (case-insensitive), or ``None`` if not tracked."""
    upper = name.upper()
    for i, rn in enumerate(self.register_names):
      if rn is not None and rn.upper() == upper:
        return i
    return None

  @property
  def capstone_alias_map(self) -> dict[str, str]:
    """``capstone_aliases`` as a dict (capstone name -> layout register name)."""
    return dict(self.capstone_aliases)


def _plugin_names(
  register_names: tuple[str | None, ...],
  gdb: dict[int, str],
) -> tuple[str | None, ...]:
  """Build a ``plugin_register_names`` tuple: the gdb name read for each slot, else None.

  ``gdb`` maps slot index -> gdb register name as ``qemu_plugin_get_registers()`` reports it.
  Every other slot (padding, and the pc, which comes from the instruction address) is None.
  """
  return tuple(gdb.get(i) for i in range(len(register_names)))


def _x86_family_aliases(families: list[tuple[str, ...]], segs: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
  """capstone sub-register name -> full register, for x86/x86_64 (eax->rax, r8d->r8, ...)."""
  out: list[tuple[str, str]] = []
  for full, *subs in families:
    for s in subs:
      out.append((s, full))
  for s in segs:
    out.append((s, s))
  for fl in ("rflags", "eflags", "flags"):
    out.append((fl, "eflags"))
  return tuple(out)


_X86_64_FAMILIES = [
  ("rax", "eax", "ax", "al", "ah"),
  ("rbx", "ebx", "bx", "bl", "bh"),
  ("rcx", "ecx", "cx", "cl", "ch"),
  ("rdx", "edx", "dx", "dl", "dh"),
  ("rsi", "esi", "si", "sil"),
  ("rdi", "edi", "di", "dil"),
  ("rbp", "ebp", "bp", "bpl"),
  ("rsp", "esp", "sp", "spl"),
] + [("r%d" % n, "r%dd" % n, "r%dw" % n, "r%db" % n) for n in range(8, 16)]

# i386: capstone reports 32-bit names; fold the 16-/8-bit sub-registers onto them.
_I386_FAMILIES = [
  ("eax", "ax", "al", "ah"),
  ("ebx", "bx", "bl", "bh"),
  ("ecx", "cx", "cl", "ch"),
  ("edx", "dx", "dl", "dh"),
  ("esi", "si", "sil"),
  ("edi", "di", "dil"),
  ("ebp", "bp", "bpl"),
  ("esp", "sp", "spl"),
]

_SEGS = ("cs", "ss", "ds", "es", "fs", "gs")


def _ppc_regs() -> tuple[str | None, ...]:
  """ppc slots: r0-r31, 32 FP pads, lr, ctr, cr0-cr7, then pc, msr, cr, xer."""
  regs: list[str | None] = [f"r{i}" for i in range(32)]
  regs += [None] * 32
  regs += ["lr", "ctr"]
  regs += [f"cr{i}" for i in range(8)]
  # new (Task 12): slots the QEMU plugin can actually read beyond lr/ctr. The legacy ppc layout
  # had no pc slot at all; append pc (from the insn) and the status registers.
  regs += ["pc", "msr", "cr", "xer"]
  return tuple(regs)


def _aarch64_regs() -> tuple[str | None, ...]:
  """aarch64 slots: 8 pads, x0-x30, sp, pc, cpsr."""
  regs: list[str | None] = [None] * 8
  regs += [f"x{i}" for i in range(32)]
  regs[8 + 31] = "sp"
  regs.append("pc")
  regs.append("cpsr")  # new (Task 12): the flags register the plugin exposes
  return tuple(regs)


def _mips_regs() -> tuple[str | None, ...]:
  """mips/mipsel slots: the 32 GPRs by ABI name (``$zero`` ... ``$ra``), then ``$pc``."""
  regs: list[str | None] = ["$zero", "$at", "$v0", "$v1", "$a0", "$a1", "$a2", "$a3"]
  regs += [f"$t{i}" for i in range(8)]
  regs += [f"$s{i}" for i in range(8)]
  regs += ["$t8", "$t9", "$k0", "$k1", "$gp", "$sp", "$fp", "$ra", "$pc"]
  return tuple(regs)


# RISC-V x0..x31 in gdb/ABI order (x8 is fp/s0), then the pc.
_RISCV64_REGS: tuple[str | None, ...] = (
  "zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2",
  "fp", "s1", "a0", "a1", "a2", "a3", "a4", "a5",
  "a6", "a7", "s2", "s3", "s4", "s5", "s6", "s7",
  "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6",
  "pc",
)


X86_64 = Arch(
  name="x86_64",
  register_names=(
    "RAX",
    "RCX",
    "RDX",
    "RBX",
    "RSP",
    "RBP",
    "RSI",
    "RDI",
    "R8",
    "R9",
    "R10",
    "R11",
    "R12",
    "R13",
    "R14",
    "R15",
    "RIP",
    # eflags slot (Task 11b). The QEMU plugin register API returns eflags without the
    # lazily-computed arithmetic condition codes, so only the non-lazy bits (IF/DF/…) are
    # observable; see docs/tasks/11b-tracer-registers.md.
    "EFLAGS",
    # indices 18-21: the legacy geohot QEMU fork wrote the lazy-flag internals
    # (cc_dst/cc_src/cc_src2/cc_op) here; the plugin cannot read them, so they stay padding.
    None,
    None,
    None,
    None,
    # segment selectors and the TLS bases (fs_base is where glibc keeps the TCB)
    "CS",
    "SS",
    "DS",
    "ES",
    "FS",
    "GS",
    "FS_BASE",
    "GS_BASE",
  ),
  register_size=8,
  big_endian=False,
  qemu_target="x86_64",
  capstone_arch=capstone.CS_ARCH_X86,
  capstone_mode=capstone.CS_MODE_64,
  e_machine=EM_X86_64,
  pc_index=16,
  sp_index=4,
  plugin_register_names=(
    "rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
    "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15",
    None,  # rip: from the instruction address
    "eflags", None, None, None, None,
    "cs", "ss", "ds", "es", "fs", "gs", "fs_base", "gs_base",
  ),
  call_mnemonics=("call",),
  aliases=("x86-64", "amd64"),
  capstone_aliases=_x86_family_aliases(_X86_64_FAMILIES, _SEGS),
  read_skip=("rip",),
)

I386 = Arch(
  name="i386",
  register_names=("EAX", "ECX", "EDX", "EBX", "ESP", "EBP", "ESI", "EDI", "EIP"),
  register_size=4,
  big_endian=False,
  qemu_target="i386",
  capstone_arch=capstone.CS_ARCH_X86,
  capstone_mode=capstone.CS_MODE_32,
  e_machine=EM_386,
  pc_index=8,
  sp_index=4,
  # legacy 9-slot view (keeps the committed i386 golden byte-identical); the eflags/segment
  # slots x86_64 gained in Task 11b are intentionally not added here.
  plugin_register_names=("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi", None),
  call_mnemonics=("call",),
  aliases=("x86",),
  capstone_aliases=_x86_family_aliases(_I386_FAMILIES, _SEGS),
  read_skip=("eip",),
)

ARM = Arch(
  name="arm",
  register_names=(
    "R0",
    "R1",
    "R2",
    "R3",
    "R4",
    "R5",
    "R6",
    "R7",
    "R8",
    "R9",
    "R10",
    "R11",
    "IP",
    "SP",
    "LR",
    "PC",
    "CPSR",  # new (Task 12): the flags register
  ),
  register_size=4,
  big_endian=False,
  qemu_target="arm",
  capstone_arch=capstone.CS_ARCH_ARM,
  capstone_mode=capstone.CS_MODE_ARM,
  e_machine=EM_ARM,
  pc_index=15,
  sp_index=13,
  # gdb names the R12/SP/LR slots r12/sp/lr; the pc (slot 15) comes from the insn.
  plugin_register_names=(
    "r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10", "r11",
    "r12", "sp", "lr", None, "cpsr",
  ),
  call_mnemonics=("bl", "blx"),
  # capstone names R9/R10/R11 sb/sl/fp; "ip" (R12) must NOT be skipped the way x86's was.
  capstone_aliases=(("sb", "R9"), ("sl", "R10"), ("fp", "R11")),
  read_skip=("pc",),
)

AARCH64 = Arch(
  name="aarch64",
  register_names=_aarch64_regs(),
  register_size=8,
  big_endian=False,
  qemu_target="aarch64",
  capstone_arch=capstone.CS_ARCH_ARM64,
  capstone_mode=capstone.CS_MODE_ARM,
  e_machine=EM_AARCH64,
  pc_index=40,
  sp_index=39,
  # slots 8..38 are x0..x30, 39 is sp, 40 pc (from the insn), 41 cpsr.
  plugin_register_names=_plugin_names(
    _aarch64_regs(),
    {**{8 + i: "x%d" % i for i in range(31)}, 39: "sp", 41: "cpsr"},
  ),
  call_mnemonics=("bl", "blx"),
  # capstone reports 32-bit views w0..w30; fold them onto x0..x30.
  capstone_aliases=tuple(("w%d" % i, "x%d" % i) for i in range(31)),
  read_skip=("pc",),
)

# mips/mipsel: QEMU's mips targets expose no registers through the plugin register API
# (qemu_plugin_get_registers() returns an empty list), so plugin_register_names is all None and
# only I/L/S records and the pc (from the insn) are captured. capstone has no regs_access for
# mips either, so no R records. See docs/tasks/12-tracer-multiarch.md.
MIPS = Arch(
  name="mips",
  register_names=_mips_regs(),
  register_size=4,
  big_endian=True,
  qemu_target="mips",
  capstone_arch=capstone.CS_ARCH_MIPS,
  capstone_mode=capstone.CS_MODE_32 | capstone.CS_MODE_BIG_ENDIAN,
  e_machine=EM_MIPS,
  pc_index=32,
  sp_index=29,
  plugin_register_names=(None,) * len(_mips_regs()),
  call_mnemonics=("jal",),
)

MIPSEL = Arch(
  name="mipsel",
  register_names=_mips_regs(),
  register_size=4,
  big_endian=False,
  qemu_target="mipsel",
  capstone_arch=capstone.CS_ARCH_MIPS,
  capstone_mode=capstone.CS_MODE_32 | capstone.CS_MODE_LITTLE_ENDIAN,
  e_machine=EM_MIPS,
  pc_index=32,
  sp_index=29,
  plugin_register_names=(None,) * len(_mips_regs()),
  call_mnemonics=("jal",),
)

PPC = Arch(
  name="ppc",
  register_names=_ppc_regs(),
  register_size=4,
  big_endian=True,
  qemu_target="ppc",
  capstone_arch=capstone.CS_ARCH_PPC,
  capstone_mode=capstone.CS_MODE_32 | capstone.CS_MODE_BIG_ENDIAN,
  e_machine=EM_PPC,
  pc_index=74,
  sp_index=1,
  # r0..r31 (0-31), FP pads (32-63), lr/ctr (64-65), the cr0..cr7 legacy pads (66-73, the plugin
  # exposes only a single "cr"), then pc (74, from the insn)/msr/cr/xer.
  plugin_register_names=_plugin_names(
    _ppc_regs(),
    {**{i: "r%d" % i for i in range(32)}, 64: "lr", 65: "ctr", 75: "msr", 76: "cr", 77: "xer"},
  ),
  call_mnemonics=("bl",),
)

# riscv64 is a cheap extra (data-driven descriptors). capstone has no regs_access for riscv, so
# no R records; the plugin captures I/L/S, the full W set and the pc.
RISCV64 = Arch(
  name="riscv64",
  register_names=_RISCV64_REGS,
  register_size=8,
  big_endian=False,
  qemu_target="riscv64",
  capstone_arch=capstone.CS_ARCH_RISCV,
  # RISCVC: decode the compressed (2-byte) instructions rv64gc uses, as musl binaries do
  capstone_mode=capstone.CS_MODE_RISCV64 | capstone.CS_MODE_RISCVC,
  e_machine=EM_RISCV,
  pc_index=32,
  sp_index=2,
  plugin_register_names=_plugin_names(
    _RISCV64_REGS, {i: n for i, n in enumerate(_RISCV64_REGS[:32]) if n is not None}
  ),
  call_mnemonics=("jal",),
  aliases=("riscv", "rv64"),
)

ALL_ARCHES: tuple[Arch, ...] = (X86_64, I386, ARM, AARCH64, MIPS, MIPSEL, PPC, RISCV64)

# name (and aliases) -> Arch
ARCHES: dict[str, Arch] = {}
for _a in ALL_ARCHES:
  ARCHES[_a.name] = _a
  for _alias in _a.aliases:
    ARCHES.setdefault(_alias, _a)

# (e_machine, big_endian) -> Arch, so EM_MIPS/EM_PPC resolve to the right endianness
BY_E_MACHINE: dict[tuple[int, bool], Arch] = {
  (_a.e_machine, _a.big_endian): _a for _a in ALL_ARCHES
}


def by_name(name: str) -> Arch:
  """Look up an arch by canonical name or alias.

  Raises:
    KeyError: The name is unknown.
  """
  try:
    return ARCHES[name]
  except KeyError:
    raise KeyError("unknown architecture: %r" % name) from None


def detect_arch(path: str) -> Arch:
  """Detect the architecture of an ELF binary from its header.

  Reads ``EI_DATA`` (endianness) and ``e_machine`` and maps them to an :class:`Arch`. This is
  the minimal arch detection the tracer needs to pick the QEMU target; full binary
  identification (PE/Mach-O via LIEF) is :func:`qira.core.binary.identify`.

  Raises:
    ValueError: ``path`` is not an ELF.
    KeyError: The ELF's machine/endianness has no descriptor.
  """
  with open(path, "rb") as f:
    head = f.read(20)
  if head[:4] != b"\x7fELF":
    raise ValueError("not an ELF binary: %s" % path)
  big_endian = head[5] == 2  # EI_DATA: 1 = little, 2 = big
  byteorder: Literal["big", "little"] = "big" if big_endian else "little"
  e_machine = int.from_bytes(head[18:20], byteorder)
  try:
    return BY_E_MACHINE[(e_machine, big_endian)]
  except KeyError:
    raise KeyError("unsupported ELF e_machine 0x%x (%s-endian)" % (e_machine, byteorder)) from None
