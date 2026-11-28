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


@dataclass(frozen=True)
class Arch:
  """An immutable architecture descriptor."""

  name: str
  register_names: tuple[str | None, ...]
  register_size: int
  big_endian: bool
  qemu_target: str
  capstone_arch: int
  capstone_mode: int
  e_machine: int
  call_mnemonics: tuple[str, ...] = ()
  aliases: tuple[str, ...] = ()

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


def _ppc_regs() -> tuple[str | None, ...]:
  regs: list[str | None] = [f"r{i}" for i in range(32)]
  regs += [None] * 32
  regs += ["lr", "ctr"]
  regs += [f"cr{i}" for i in range(8)]
  return tuple(regs)


def _aarch64_regs() -> tuple[str | None, ...]:
  regs: list[str | None] = [None] * 8
  regs += [f"x{i}" for i in range(32)]
  regs[8 + 31] = "sp"
  regs.append("pc")
  return tuple(regs)


def _mips_regs() -> tuple[str | None, ...]:
  regs: list[str | None] = ["$zero", "$at", "$v0", "$v1", "$a0", "$a1", "$a2", "$a3"]
  regs += [f"$t{i}" for i in range(8)]
  regs += [f"$s{i}" for i in range(8)]
  regs += ["$t8", "$t9", "$k0", "$k1", "$gp", "$sp", "$fp", "$ra", "$pc"]
  return tuple(regs)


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
  call_mnemonics=("call",),
  aliases=("x86-64", "amd64"),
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
  call_mnemonics=("call",),
  aliases=("x86",),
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
  ),
  register_size=4,
  big_endian=False,
  qemu_target="arm",
  capstone_arch=capstone.CS_ARCH_ARM,
  capstone_mode=capstone.CS_MODE_ARM,
  e_machine=EM_ARM,
  call_mnemonics=("bl", "blx"),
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
  call_mnemonics=("bl", "blx"),
)

MIPS = Arch(
  name="mips",
  register_names=_mips_regs(),
  register_size=4,
  big_endian=True,
  qemu_target="mips",
  capstone_arch=capstone.CS_ARCH_MIPS,
  capstone_mode=capstone.CS_MODE_32 | capstone.CS_MODE_BIG_ENDIAN,
  e_machine=EM_MIPS,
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
  call_mnemonics=("bl",),
)

ALL_ARCHES: tuple[Arch, ...] = (X86_64, I386, ARM, AARCH64, MIPS, MIPSEL, PPC)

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
  """Look up an arch by canonical name or alias."""
  try:
    return ARCHES[name]
  except KeyError:
    raise KeyError("unknown architecture: %r" % name) from None


def detect_arch(path: str) -> Arch:
  """Detect the architecture of an ELF binary from its header.

  Reads ``EI_DATA`` (endianness) and ``e_machine`` and maps them to an :class:`Arch`. This is
  the minimal arch detection the tracer needs to pick the QEMU target; full binary
  identification (PE/Mach-O via LIEF, in ``core/binary.py``) is Task 14.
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
