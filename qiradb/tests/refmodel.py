"""A pure-Python reference model of qiradb's query semantics (the conformance oracle).

It answers every ``PyTrace`` query from the list of change records directly, the slow and
obvious way, following the C++ ``Trace.cpp`` rules that QIRA relies on:

* a ``W`` record to address ``a < register_size * register_count`` sets register
  ``a // register_size`` from that clnum on (several writes in one clnum: the last one wins);
  unwritten registers read as 0;
* ``L`` and ``S`` records both commit ``size // 8`` bytes of ``data`` to memory (little endian:
  byte *i* of the value at ``address + i``; big endian: the reverse); a byte reads as
  ``0x100 | value`` once committed at or before the queried clnum, else 0;
* ``fetch_changes_by_clnum(c)`` returns the records from clnum *c*'s ``I`` record up to the next
  record of another clnum, in log order; a clnum without an ``I`` record returns nothing;
* ``fetch_clnums_by_address_and_type`` returns the sorted distinct clnums of the records with
  that address and type in ``[start, end)``, the first ``limit`` of them (0: all);
* pages (``address & ~0xFFF`` of the record's address) are "instruction" if an ``I`` record was
  there, else "memory" if an ``S``, else "romemory" if an ``L``.

Written for the suite rather than taken from a library: it *is* the specification being tested,
so it has to be independent of the implementation (no maintained package models QIRA's format).
It only models well-formed logs: strictly increasing clnums with one ``I`` record each.
"""

from __future__ import annotations

import bisect
from collections import defaultdict

from qira.core.log import SIZE_MASK, Change, flag_to_type

PAGE_MASK = ~0xFFF & 0xFFFFFFFFFFFFFFFF
LATEST = 0xFFFFFFFF  # what PyTrace maps clnum -1 to


class _History:
  """Values of one register or memory byte over time: sorted clnums, value per clnum."""

  def __init__(self) -> None:
    self.clnums: list[int] = []
    self.values: dict[int, int] = {}

  def set(self, clnum: int, value: int) -> None:
    if clnum not in self.values:
      bisect.insort(self.clnums, clnum)
    self.values[clnum] = value

  def at(self, clnum: int) -> int | None:
    i = bisect.bisect_right(self.clnums, clnum)
    return self.values[self.clnums[i - 1]] if i else None


class RefTrace:
  """Answers the ``PyTrace`` queries for ``changes`` (in log order)."""

  def __init__(
    self, changes: list[Change], register_size: int, register_count: int, big_endian: bool
  ):
    self.changes = changes
    self.register_count = register_count
    self.registers = [_History() for _ in range(register_count)]
    self.memory: dict[int, _History] = defaultdict(_History)
    self.by_key: dict[tuple[int, str], set[int]] = defaultdict(set)
    self.first_entry: dict[int, int] = {}
    pages: dict[int, int] = defaultdict(int)

    for i, (address, data, clnum, flags) in enumerate(changes):
      t = flag_to_type(flags)
      self.by_key[(address, t)].add(clnum)
      if t == "I":
        self.first_entry.setdefault(clnum, i)
        pages[address & PAGE_MASK] |= 1
      elif t == "W" and address < register_size * register_count:
        self.registers[address // register_size].set(clnum, data)
      elif t in "LS":
        pages[address & PAGE_MASK] |= 2 if t == "L" else 4
        n = (flags & SIZE_MASK) // 8
        for k in range(n):
          offset = n - 1 - k if big_endian else k
          self.memory[address + offset].set(clnum, (data >> (8 * k)) & 0xFF)

    self.pages = {
      page: "instruction" if bits & 1 else "memory" if bits & 4 else "romemory"
      for page, bits in pages.items()
    }

  # ---- the PyTrace API -----------------------------------------------
  def get_minclnum(self) -> int:
    return min(c[2] for c in self.changes)

  def get_maxclnum(self) -> int:
    return max(c[2] for c in self.changes)

  def get_pmaps(self) -> dict[int, str]:
    return dict(self.pages)

  def fetch_registers(self, clnum: int) -> list[int]:
    clnum = LATEST if clnum == -1 else clnum
    return [v if (v := r.at(clnum)) is not None else 0 for r in self.registers]

  def fetch_memory(self, clnum: int, address: int, length: int) -> list[int]:
    clnum = LATEST if clnum == -1 else clnum
    out = []
    for a in range(address, address + length):
      v = self.memory[a].at(clnum) if a in self.memory else None
      out.append(0 if v is None else 0x100 | v)
    return out

  def fetch_changes_by_clnum(self, clnum: int, limit: int) -> list[dict]:
    if clnum not in self.first_entry:
      return []
    out = []
    for address, data, c, flags in self.changes[self.first_entry[clnum] :]:
      if c != clnum or (limit > 0 and len(out) == limit):
        break
      out.append(
        {
          "address": address,
          "data": data,
          "clnum": c,
          "type": flag_to_type(flags),
          "size": flags & SIZE_MASK,
        }
      )
    return out

  def fetch_clnums_by_address_and_type(
    self, address: int, ttype: str, start: int, end: int, limit: int
  ) -> list[int]:
    found = sorted(c for c in self.by_key.get((address, ttype), ()) if start <= c < end)
    return found[:limit] if limit > 0 else found
