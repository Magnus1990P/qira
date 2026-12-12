"""Trace analyses: instruction flow, call-depth map, call-argument inference, timeline, slice.

A Python 3 port of ``middleware/qira_analysis.py``, reduced to the pure analyses the plan keeps
(``get_instruction_flow``, ``get_hacked_depth_map``, ``analyse_calls``, ``get_vtimeline_picture``,
``slice``). Each takes the trace's :class:`~qira.core.db.TraceDB`, the binary's
:class:`~qira.core.static.store.Static` and its :class:`~qira.core.arch.Arch` explicitly, instead
of reaching into a ``Program``/``Trace`` object's mutable attributes and the global ``tregs``
tuple. They do not start threads; the caller decides when to run them. The flow and call
analyses take an optional ``tid`` to analyse one thread of a multithreaded trace (Task 16).
"""

from __future__ import annotations

import base64
import math
import struct
import time
from io import BytesIO
from typing import TYPE_CHECKING

from qira.core.arch import Arch
from qira.core.static import ABITYPE

if TYPE_CHECKING:
  from qira.core.db import TraceDB
  from qira.core.static.store import Static

# a flow entry: (address, data, clnum, disassembly text)
FlowEntry = tuple[int, int, int, str]

_STACK_REGS = ("RSP", "ESP", "SP")  # first one the arch has is its stack pointer


def _stack_register(arch: Arch) -> str | None:
  """The arch's stack pointer name (``RSP``/``ESP``/``SP``), or ``None`` if it has none of them."""
  for name in _STACK_REGS:
    if arch.register_index(name) is not None:
      return name
  return None


def instruction_flow(
  db: TraceDB, static: Static, minclnum: int, maxclnum: int, tid: int | None = None
) -> list[FlowEntry]:
  """The executed instruction at each clnum in ``[minclnum, maxclnum)`` as a flow list.

  With ``tid``, only the instructions thread ``tid`` ran.
  """
  start = time.time()
  out: list[FlowEntry] = []
  for i in range(minclnum, maxclnum):
    r = db.changes(i, 1, tid)
    if len(r) != 1:
      continue
    instr = static[r[0]["address"]]["instruction"]  # triggers disassembly
    out.append((r[0]["address"], r[0]["data"], r[0]["clnum"], str(instr)))
    if (time.time() - start) > 0.01:
      time.sleep(0.01)
      start = time.time()
  return out


def _rindex(seq: list[int], a: int) -> int:
  """Index of the last occurrence of ``a`` in ``seq`` (assumes ``a`` is present)."""
  return len(seq) - seq[::-1].index(a) - 1


def hacked_depth_map(flow: list[FlowEntry], static: Static, arch: Arch) -> list[int]:
  """Per-clnum call-stack depth, tracking calls as pushes and returns as stack unwinds.

  A ``-1`` marks a clnum with no recorded instruction (a gap). MIPS's branch-delay slot shifts
  the return address by one extra instruction, as in the legacy heuristic.
  """
  start = time.time()
  return_stack: list[int] = []
  ret: list[int] = [0]
  last_clnum: int | None = None
  is_mips = arch.name.startswith("mips")
  branch_delay = False

  for address, _data, clnum, _ins in flow:
    if last_clnum is None and clnum > 1:  # a flow of one thread can start late (Task 16)
      ret.extend([-1] * (clnum - 1))
    if last_clnum is not None and clnum != last_clnum + 1:
      ret.extend([-1] * (clnum - last_clnum - 1))
    last_clnum = clnum

    if address in return_stack:
      return_stack = return_stack[: _rindex(return_stack, address)]
    if branch_delay:
      ret.append(len(return_stack) - 1)
      branch_delay = False
    else:
      ret.append(len(return_stack))

    instr = static[address]["instruction"]
    if instr.is_call():
      if is_mips:  # branch delay slot: return lands one instruction further on
        branch_delay = True
        ret_offset = instr.size() * 2
      else:
        ret_offset = instr.size()
      return_stack.append(address + ret_offset)

    if (time.time() - start) > 0.01:
      time.sleep(0.01)
      start = time.time()

  ret.append(len(return_stack))  # the missing last instruction
  return ret


def _get_last_instr(dmap: list[int], clnum: int) -> int | None:
  """The clnum at which the function entered at ``clnum`` returns (end of its body)."""
  myd = dmap[clnum] + 1
  clnum += 1
  ret = clnum
  while 0 <= clnum < len(dmap):
    if dmap[clnum] == myd - 1:
      break
    ret = clnum
    clnum += 1
  if not (0 <= clnum < len(dmap)):
    return None
  return ret


def guess_calling_conv(arch: Arch, read_reg_indices: set[int], read_stack: int) -> tuple[str, int]:
  """Guess the ABI from which argument registers a callee read before writing, and stack use."""
  if not (read_reg_indices or read_stack):
    return ("UNKNOWN", 0)

  names = arch.register_names
  read_regs = [names[i] for i in read_reg_indices if i < len(names) and names[i] is not None]

  for abi in (a for a in ABITYPE.__dict__ if not a.startswith("_")):
    if abi == "UNKNOWN":
      continue
    abi_regs = ABITYPE.__dict__[abi][0]
    regs_cpy = list(read_regs)
    consistent = len(regs_cpy) <= len(abi_regs)
    for reg in abi_regs:
      if regs_cpy and reg in regs_cpy:
        regs_cpy.remove(reg)
      else:
        if read_stack or regs_cpy:
          consistent = False
        break
    if consistent:
      return (abi, read_stack + len(read_regs))

  return ("UNKNOWN", 0)


def analyse_calls(
  db: TraceDB,
  static: Static,
  arch: Arch,
  flow: list[FlowEntry],
  dmap: list[int],
  tid: int | None = None,
) -> None:
  """Infer each called function's ABI and argument count, annotating the static functions.

  x86/arm only (the register/stack ABI tables are defined for those); other arches are left with
  their functions' default ``UNKNOWN`` ABI. With ``tid`` (a flow of one thread), the registers,
  the callee's first instruction and the changes inside the call are that thread's.
  """
  stack_reg = _stack_register(arch)
  if arch.name not in ("i386", "x86_64", "arm") or stack_reg is None:
    return
  stack_idx = arch.register_index(stack_reg)
  assert stack_idx is not None  # _stack_register only returns a name the arch has
  rsize = arch.register_size

  for pos, (addr, _data, clnum, _ins) in enumerate(flow):
    instr = static[addr]["instruction"]
    if not instr.is_call():
      continue
    endclnum = _get_last_instr(dmap, clnum)
    if endclnum is None:
      continue

    regs = db.raw_registers(clnum, tid)
    if tid is None:
      nxt = db.changes(clnum + 1, 1)
    else:  # the thread's next instruction, wherever other threads ran in between
      nxt = db.changes(flow[pos + 1][2], 1, tid) if pos + 1 < len(flow) else []
    if not nxt:
      continue
    iptr = nxt[0]["address"]

    static.analyzer.make_function_at(static, iptr)
    func = static[iptr]["function"]
    if func is None:
      continue

    esp = regs[stack_idx]
    nregs = len(regs)
    argrange = (esp + rsize, esp + rsize * 11)
    seen = 0
    init_regs: set[int] = set()
    uninit_regs: set[int] = set()
    for cl in range(clnum + 1, endclnum):
      changes = db.changes(cl, -1, tid)
      argchanges = [
        c for c in changes if c["type"] in "LS" and argrange[0] <= c["address"] <= argrange[1]
      ]
      if argchanges:
        seen = max(max(c["address"] for c in argchanges), seen)
      for rc in (c for c in changes if c["type"] in "RW"):
        regnum = rc["address"] // rsize
        if rc["type"] == "W" and regnum < nregs:
          init_regs.add(regnum)
          if regnum in uninit_regs and rc["data"] == regs[regnum]:
            uninit_regs.remove(regnum)
        elif rc["type"] == "R" and regnum < nregs and regnum not in init_regs:
          uninit_regs.add(regnum)

    read_stack = (seen - esp) // rsize if seen > 0 else 0
    abi, nargs = guess_calling_conv(arch, uninit_regs, read_stack)
    if func.abi == "UNKNOWN":
      func.abi = abi
    func.nargs = max(nargs, func.nargs)


def vtimeline_picture(dmap: list[int], minclnum: int, maxclnum: int) -> str | None:
  """A 1-pixel-wide PNG data URL colouring each clnum by call depth (gaps in red)."""
  maxd = max((d for d in dmap if d >= 0), default=0)
  if maxd == 0:
    return None

  from PIL import Image

  span = maxclnum - minclnum
  sampling = int(math.ceil(span / 50000.0)) or 1
  im_y = int(maxclnum / sampling)
  im = Image.new("RGB", (1, im_y), "black")
  px = im.load()
  assert px is not None

  for i in range(0, span, sampling):
    y = i // sampling
    if y >= im_y:
      continue
    d = dmap[i] if i < len(dmap) else -1
    if d == -1:
      px[0, y] = (96, 32, 32)  # a gap
    else:
      c = int((d * 128.0) / maxd)
      px[0, y] = (0, c, c)

  buf = BytesIO()
  im.save(buf, format="PNG")
  return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def slice(db: TraceDB, inclnum: int) -> list[int]:
  """Backward data-slice: clnums before ``inclnum`` whose stores feed its loads (bounded)."""

  def is_store(r) -> bool:  # type: ignore[no-untyped-def]
    """A register write or memory store."""
    return r["type"] in ("W", "S")

  def is_load(r) -> bool:  # type: ignore[no-untyped-def]
    """A register read or memory load."""
    return r["type"] in ("R", "L")

  def stores(clnum: int) -> set[int]:
    """The addresses ``clnum`` wrote (first 100 records)."""
    return {r["address"] for r in db.changes(clnum, 100) if is_store(r)}

  def loads(clnum: int) -> set[int]:
    """The addresses ``clnum`` read (first 100 records)."""
    return {r["address"] for r in db.changes(clnum, 100) if is_load(r)}

  clnum = inclnum
  st = loads(clnum)
  cls = [clnum]
  while clnum > max(0, inclnum - 100):
    st.discard(0x10)  # never follow the stack (x86 slot 2 * 8), as the legacy did
    if len(db.changes(clnum, 100)) > 20:
      break
    overwrite = st.intersection(stores(clnum))
    if overwrite:
      st = st.difference(overwrite).union(loads(clnum))
      cls.append(clnum)
    clnum -= 1

  result = set(cls)
  result.discard(inclnum)
  return list(result)


def unpack_pointer(data: bytes, arch: Arch) -> int:
  """Little/big-endian word of ``arch.register_size`` from ``data`` (helper for arg display)."""
  fmt = (">" if arch.big_endian else "<") + ("Q" if arch.register_size == 8 else "I")
  return struct.unpack(fmt, data[: arch.register_size])[0]
