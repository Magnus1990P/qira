"""Recursive-descent function and basic-block finder for the core static analyser.

A near-verbatim Python 3 port of ``static2/analyzer.py``: start at the entry point (and ``main``
when symbols name it), disassemble along every reachable control-flow edge, record call targets
as new function starts and non-fallthrough targets as block starts, then group addresses into
blocks. Time-sliced with short sleeps so a large binary does not monopolise the thread.
"""

from __future__ import annotations

import queue
import time
from typing import TYPE_CHECKING

from qira.core.static.model import DESTTYPE, Block, Function

if TYPE_CHECKING:
  from qira.core.static.store import Static


def analyze_functions(static: Static) -> None:
  """Find the functions reachable from the entry point and from ``main`` (if a symbol names it)."""
  make_function_at(static, static["entry"])
  main = static.get_address_by_name("main")
  if main is not None:
    make_function_at(static, main)


def make_function_at(static: Static, address: int, recurse: bool = True) -> None:
  """Make a function starting at ``address`` and find its blocks, unless one is already there.

  Names call targets ``sub_<addr>`` and jump targets ``loc_<addr>`` (unless already named) and
  records their xrefs/crefs. With ``recurse``, also makes a function at each call target.
  """
  if static[address]["function"] is not None:
    return

  start = time.time()
  block_starts = {address}
  function_starts: set[int] = set()
  this_function = Function(address)
  static["functions"].add(this_function)

  def disassemble(addr: int) -> list[tuple[int, int]]:
    """Disassemble ``addr`` into this function, note its targets and return its dests."""
    d = static[addr]["instruction"]
    static[addr]["function"] = this_function
    for c, flag in d.dests():
      if flag == DESTTYPE.call:
        static._auto_update_name(c, "sub_%x" % c)
        function_starts.add(c)
        static[c]["xrefs"].add(addr)
        continue
      if c != addr + d.size():
        static[c]["crefs"].add(addr)
        static._auto_update_name(c, "loc_%x" % c)
        block_starts.add(c)
      elif d.is_jump() and not d.is_call():
        static._auto_update_name(c, "loc_%x" % c)
        block_starts.add(c)
    return d.dests()

  # recursive-descent pass
  pending: queue.Queue[int] = queue.Queue()
  done: set[int] = set()
  pending.put(address)
  while not pending.empty():
    dests = disassemble(pending.get())
    for d, flag in dests:
      if flag == DESTTYPE.call:
        continue
      if d not in done:
        pending.put(d)
        done.add(d)
    if (time.time() - start) > 0.01:
      time.sleep(0.01)
      start = time.time()

  # block-finding pass
  for b in block_starts:
    this_block = Block(b)
    this_function.add_block(this_block)
    addr = b
    i = static[addr]["instruction"]
    while not i.is_ending() and i.size() != 0:
      if addr + i.size() in block_starts:
        break
      addr += i.size()
      i = static[addr]["instruction"]
      this_block.add(addr)
      static[addr]["block"] = this_block
      if (time.time() - start) > 0.01:
        time.sleep(0.01)
        start = time.time()
    static["blocks"].add(this_block)

  if recurse:
    for f in function_starts:
      if static[f]["function"] is None:
        make_function_at(static, f)
