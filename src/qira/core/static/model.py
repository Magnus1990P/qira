"""Disassembly model for the core static analyser: tags, instructions, functions, blocks.

A Python 3 / capstone 5 port of ``static2/model.py``. Two deliberate changes from the legacy:

* The dead ``BapInsn`` path (BAP/BIL, long unused) is gone; :class:`Instruction` is always the
  capstone-backed :class:`CsInsn`.
* An instruction is disassembled against a :class:`~qira.core.arch.Arch` descriptor, not a loose
  arch string, so the capstone arch/mode come straight from the one source of arch truth. Thumb,
  which the legacy code modelled as a separate "arch", is an explicit ``thumb`` flag.

Trace-aware operand rendering (resolving ``[rax + 4]`` to a concrete address) is kept, but driven
by an injected ``name -> value`` register mapping instead of a live trace object, so this module
has no dependency on the trace/db layer.
"""

from __future__ import annotations

import capstone
from capstone import x86

from qira.core.arch import Arch

__all__ = ["ABITYPE", "DESTTYPE", "Block", "Function", "Instruction", "Tags"]


class DESTTYPE:
  """How control reaches a destination address from an instruction."""

  none = 0
  cjump = 1
  jump = 2
  call = 3
  implicit = 4


def _family(arch: Arch, thumb: bool) -> str:
  """Collapse an :class:`Arch` to the instruction-semantics family the logic below switches on."""
  if thumb:
    return "thumb"
  ca = arch.capstone_arch
  if ca == capstone.CS_ARCH_X86:
    return "x86"
  if ca == capstone.CS_ARCH_ARM:
    return "arm"
  if ca == capstone.CS_ARCH_ARM64:
    return "aarch64"
  if ca == capstone.CS_ARCH_PPC:
    return "ppc"
  if ca == capstone.CS_ARCH_MIPS:
    return "mips"
  return "unknown"


class UnknownRegister(Exception):
  """An operand names a register the register mapping has no value for."""

  def __init__(self, reg: str):
    self.reg = reg


class IgnoredRegister(Exception):
  """An operand uses a stack/frame register, which operand rendering does not resolve."""

  def __init__(self, reg: str):
    self.reg = reg


class CsInsn:
  """One disassembled instruction (capstone).

  An instruction capstone cannot decode stays ``decoded = False`` with size 0.

  Args:
    raw: The bytes at ``address`` (at least one instruction's worth).
    address: The instruction's address.
    arch: The architecture to disassemble for.
    thumb: Decode as ARM Thumb.
  """

  def __init__(self, raw: bytes, address: int, arch: Arch, thumb: bool = False):
    self.raw = raw
    self.address = address
    self.arch = arch
    self.family = _family(arch, thumb)
    mode = capstone.CS_MODE_THUMB if thumb else arch.capstone_mode
    self.md = capstone.Cs(arch.capstone_arch, mode)
    self.md.detail = True

    self.decoded = False
    self.dtype = DESTTYPE.none
    try:
      self.i = next(self.md.disasm(self.raw, self.address))
    except StopIteration:
      return  # cannot decode; stays undecoded, size 0

    self.decoded = True
    self.regs_read = self.i.regs_read
    self.regs_write = self.i.regs_write
    self._classify()

  def _classify(self) -> None:
    """Set ``dtype`` (call/jump/conditional jump) from the mnemonic, per arch family."""
    fam, mnem = self.family, self.i.mnemonic
    if fam in ("x86", "thumb"):
      if fam == "x86":
        if mnem == "call":
          self.dtype = DESTTYPE.call
        elif mnem == "jmp":
          self.dtype = DESTTYPE.jump
        elif capstone.CS_GRP_JUMP in self.i.groups:
          self.dtype = DESTTYPE.cjump
      else:  # thumb shares the arm mnemonic shapes
        self._classify_arm(mnem)
    elif fam in ("arm", "aarch64"):
      self._classify_arm(mnem)
    elif fam == "ppc":
      if mnem in ("bctr", "bctrl"):
        self.dtype = DESTTYPE.none
      elif mnem[:2] == "bl":
        if not (len(mnem) > 3 and mnem[3] == "r"):
          self.dtype = DESTTYPE.call
      elif mnem[:2] == "bc":
        self.dtype = DESTTYPE.cjump
      elif mnem[:1] == "b":
        self.dtype = DESTTYPE.jump
    elif fam == "mips":
      if mnem[:3] == "jal":
        self.dtype = DESTTYPE.call
      elif mnem in ("j", "jr", "b"):
        self.dtype = DESTTYPE.jump
      elif mnem[:1] == "b":
        self.dtype = DESTTYPE.cjump

  def _classify_arm(self, mnem: str) -> None:
    """The arm/aarch64/thumb branch rules of :meth:`_classify`."""
    if mnem[:2] == "bl":
      self.dtype = DESTTYPE.call
    elif mnem in ("b", "bx"):
      self.dtype = DESTTYPE.jump
    elif mnem[:1] == "b" or mnem[:2] == "cb":
      self.dtype = DESTTYPE.cjump

  def __repr__(self) -> str:
    return self.__str__()

  def __str__(self) -> str:
    if not self.decoded:
      return ""
    return ("%s\t%s" % (self.i.mnemonic, self.i.op_str)).rstrip("\t")

  def render(self, reginfo: dict[str, int] | None = None) -> str:
    """Disassembly text, with a relative memory reference resolved from ``reginfo`` if given."""
    if not self.decoded:
      return ""
    return "%s\t%s" % (self.i.mnemonic, self._operand_s(reginfo))

  # ---- classification ------------------------------------------------
  def is_jump(self) -> bool:
    """Whether this is an unconditional or conditional jump."""
    return self.decoded and self.dtype in (DESTTYPE.jump, DESTTYPE.cjump)

  def is_call(self) -> bool:
    """Whether this is a call."""
    return self.decoded and self.dtype == DESTTYPE.call

  def is_ret(self) -> bool:
    """Whether this returns (``ret``, a branch to ``lr``, ``pop {..pc}``, ``blr``, ``jr $ra``)."""
    if not self.decoded:
      return False
    fam, i = self.family, self.i
    if fam in ("x86", "thumb") and fam == "x86":
      return i.mnemonic == "ret"
    if fam in ("arm", "aarch64", "thumb"):
      is_branch_lr = i.mnemonic[:1] == "b" and i.op_str == "lr"
      is_pop_pc = i.mnemonic == "pop" and "pc" in i.op_str
      return is_branch_lr or is_pop_pc
    if fam == "ppc":
      return i.mnemonic == "blr"
    if fam == "mips":
      return i.mnemonic == "jr" and i.op_str == "$ra"
    return capstone.CS_GRP_RET in i.groups

  def is_ending(self) -> bool:
    """Should this instruction end a basic block?"""
    if not self.decoded:
      return False
    return self.is_jump() or self.is_ret() or self.i.mnemonic == "hlt"

  def is_conditional(self) -> bool:
    """Whether this depends on a condition (x86: reads EFLAGS; else a conditional jump)."""
    if not self.decoded:
      return False
    if self.family in ("x86", "thumb"):
      return x86.X86_REG_EFLAGS in self.regs_read
    return self.dtype == DESTTYPE.cjump

  def code_follows(self) -> bool:
    """Whether the bytes after this instruction should be treated as code."""
    if not self.decoded:
      return False
    return not (self.is_ret() or self.dtype == DESTTYPE.jump)

  def size(self) -> int:
    """The instruction's length in bytes (0 if undecoded)."""
    return self.i.size if self.decoded else 0

  def dests(self) -> list[tuple[int, int]]:
    """``(address, DESTTYPE)`` pairs this instruction can transfer control to."""
    if not self.decoded or self.is_ret():
      return []
    out: list[tuple[int, int]] = []
    if self.code_follows():
      out.append((self.address + self.size(), DESTTYPE.implicit))
    if (self.is_jump() or self.is_call()) and self.i.operands:
      op = self.i.operands[0]
      if op.type == capstone.CS_OP_IMM:
        out.append((op.value.imm, self.dtype))
    return out

  # ---- operand resolution (optional, trace-aware) --------------------
  def _has_relative_reference(self) -> bool:
    """Whether an x86/arm operand has a ``[...]`` memory reference."""
    if not self.decoded or self.family not in ("x86", "arm", "thumb", "aarch64"):
      return False
    return "[" in self.i.op_str and "]" in self.i.op_str

  def _ref_square_bracket(self) -> tuple[str, str]:
    """Split the operands into a format string with ``[0x{:x}]`` and the bracketed expression."""
    assert self.i.op_str.count("[") == 1
    assert self.i.op_str.count("]") == 1
    pre_ref, temp = self.i.op_str.split("[")
    ref, post_ref = temp.split("]")
    return pre_ref + "[0x{:x}]" + post_ref, ref

  def _operand_s(self, reginfo: dict[str, int] | None) -> str:
    """The operand text, its memory reference resolved from ``reginfo`` when possible."""
    if reginfo is None or not self._has_relative_reference():
      return self.i.op_str
    reginfo = {k.lower(): v for k, v in reginfo.items()}

    ignored: tuple[str, ...]
    if self.family == "x86":
      ignored = ("esp", "rsp", "ebp", "rbp")
      resolver = self._make_x86_resolver(reginfo, ignored)
    elif self.family in ("arm", "aarch64", "thumb"):
      ignored = ("sp", "fp")
      resolver = self._make_arm_resolver(reginfo, ignored)
    else:
      return self.i.op_str

    try:
      fmt, ref = self._ref_square_bracket()
    except AssertionError:
      return self.i.op_str
    try:
      return fmt.format(resolver(ref))
    except (IgnoredRegister, UnknownRegister):
      return self.i.op_str
    except Exception:
      return self.i.op_str

  def _make_x86_resolver(self, reginfo, ignored):  # type: ignore[no-untyped-def]
    """An evaluator for x86 address expressions (``rax + rbx*4 - 0x10``)."""

    def ev(exp: str) -> int:
      """The value of ``exp``; raises Ignored-/UnknownRegister for a register it cannot use."""
      spl = exp.split(" ")
      if len(spl) > 2:
        addr = ev(spl[0])
        for k in range(1, len(spl), 2):
          addr = addr + ev(spl[k + 1]) if spl[k] == "+" else addr - ev(spl[k + 1])
        return addr
      if "*" in exp:
        op1, op2 = exp.split("*")
        return ev(op1) * ev(op2)
      if exp in ignored:
        raise IgnoredRegister(exp)
      if exp in reginfo:
        return reginfo[exp] + self.i.size if exp == "rip" else reginfo[exp]
      try:
        return int(exp, 16)
      except ValueError:
        raise UnknownRegister(exp) from None

    return ev

  def _make_arm_resolver(self, reginfo, ignored):  # type: ignore[no-untyped-def]
    """An evaluator for arm address expressions (``r0, #0x10``; pc reads as pc + 4)."""

    def ev(exp: str) -> int:
      """The value of ``exp``; raises Ignored-/UnknownRegister for a register it cannot use."""
      spl = exp.split(", ")
      if len(spl) == 2:
        return ev(spl[0]) + ev(spl[1])
      if exp in ignored:
        raise IgnoredRegister(exp)
      if exp in reginfo:
        if exp == "pc":
          val = reginfo[exp] + 4
          return val - 2 if val & 2 else val
        return reginfo[exp]
      if exp[:1] == "#":
        return int(exp[1:], 16)
      raise UnknownRegister(exp)

    return ev


def Instruction(raw: bytes, address: int, arch: Arch, thumb: bool = False) -> CsInsn:
  """Disassemble one instruction (kept as a factory for symmetry with the legacy API)."""
  return CsInsn(raw, address, arch, thumb)


class ABITYPE:
  """Calling conventions: ``(argument registers, return register)``."""

  UNKNOWN: tuple[list[str], str | None] = ([], None)
  X86_CDECL: tuple[list[str], str | None] = ([], "EAX")
  X86_FASTCALL: tuple[list[str], str | None] = (["ECX", "EDX"], "EAX")
  X86_BFASTCALL: tuple[list[str], str | None] = (["EAX", "EDX", "ECX"], "EAX")
  X64_WIN: tuple[list[str], str | None] = (["RCX", "RDX", "R8", "R9"], "RAX")
  X64_SYSV: tuple[list[str], str | None] = (["RDI", "RSI", "RDX", "RCX", "R8", "R9"], "RAX")
  ARM_STD: tuple[list[str], str | None] = (["r0", "r1", "r2", "r3"], "r0")


class Function:
  """A function: its start address, blocks, guessed ABI and argument count."""

  def __init__(self, start: int):
    self.start = start
    self.blocks: set[Block] = set()
    self.abi = "UNKNOWN"
    self.nargs = 0

  def __repr__(self) -> str:
    return hex(self.start) + " " + str(self.blocks)

  def add_block(self, block: Block) -> None:
    """Add a basic block to this function."""
    self.blocks.add(block)

  def update_abi(self, abi: str) -> None:
    """Set the function's ABI (an :class:`ABITYPE` name)."""
    self.abi = abi


class Block:
  """A basic block: the set of instruction addresses from its start."""

  def __init__(self, start: int):
    self.__start__ = start
    self.addresses: set[int] = {start}

  def __repr__(self) -> str:
    return hex(self.start()) + "-" + hex(self.end())

  def start(self) -> int:
    """The block's first address."""
    return self.__start__

  def end(self) -> int:
    """The block's last instruction address."""
    return max(self.addresses)

  def add(self, address: int) -> None:
    """Add an instruction address to the block."""
    self.addresses.add(address)


class Tags:
  """The managed key-value store for one address (or the global tags of a :class:`Static`)."""

  def __init__(self, static, address: int | None = None):  # type: ignore[no-untyped-def]
    self.backing: dict[str, object] = {}
    self.static = static
    self.address = address

  def todict(self) -> dict[str, str]:
    """The tags set on this address, values as strings."""
    return {k: str(v) for k, v in self.backing.items()}

  def __contains__(self, tag: str) -> bool:
    return tag in self.backing

  def __getitem__(self, tag: str):  # type: ignore[no-untyped-def]
    if tag in self.backing:
      return self.backing[tag]
    if tag == "instruction":
      assert self.address is not None, "the global tags have no instruction"
      dat = self.static.memory(self.address, 0x10)
      thumb = bool(self.backing.get("thumb", False))
      insn = Instruction(dat, self.address, self.static.arch, thumb)
      self.backing["instruction"] = insn
      self.backing["len"] = insn.size()
      self.backing["type"] = "instruction"
      return insn
    if tag in ("crefs", "xrefs"):
      self.backing[tag] = set()
      return self.backing[tag]
    if tag in self.static.global_tags:
      return self.static.global_tags[tag]
    return None

  def __delitem__(self, tag: str) -> None:
    self.backing.pop(tag, None)

  def __setitem__(self, tag: str, val) -> None:  # type: ignore[no-untyped-def]
    if tag == "instruction" and isinstance(val, str):
      raise TypeError("instructions shouldn't be strings")
    if tag == "name":
      val = self.static.set_name(self.address, val)
    self.backing[tag] = val
