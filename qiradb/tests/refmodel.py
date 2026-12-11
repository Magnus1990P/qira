"""A pure-Python reference model of qiradb's query semantics (the conformance oracle).

It answers every ``PyTrace`` query from the list of change records directly, the slow and
obvious way, following the C++ ``Trace.cpp`` rules that QIRA relies on:

* a ``W`` record to address ``a < register_size * register_count`` sets register
  ``a // register_size`` from that clnum on (several writes in one clnum: the last one wins);
  unwritten registers read as 0;
* ``L`` and ``S`` records both commit ``size // 8`` bytes of ``data`` to memory (little endian:
  byte *i* of the value at ``address + i``; big endian: the reverse); a byte reads as
  ``0x100 | value`` once committed at or before the queried clnum, else 0;
* ``fetch_changes_by_clnum(c)`` returns clnum *c*'s records: first those from its ``I`` record
  up to the next ``I`` record, in log order, then its records anywhere else in the log, in log
  order (a multithreaded trace writes a thread's register writes and memory accesses after
  another thread's instruction); a clnum without an ``I`` record returns nothing;
* ``fetch_clnums_by_address_and_type`` returns the sorted distinct clnums of the records with
  that address and type in ``[start, end)``, the first ``limit`` of them (0: all);
* pages (``address & ~0xFFF`` of the record's address) are "instruction" if an ``I`` record was
  there, else "memory" if an ``S``, else "romemory" if an ``L``.

Threads (Task 16), from the ``<log>_tidmap`` pairs ``(start_clnum, tid)`` (sorted, strictly
increasing starts):

* ``fetch_tid(c)`` is the tid of the last run starting at or before *c* (before the first run:
  the first run's tid); ``None`` without a tidmap;
* a ``W`` record to a register sets it in the history of the thread that ran its clnum too;
  ``fetch_registers(c, tid)`` reads that thread's history (all 0 for a thread with none);
* a ``tid`` filter on ``fetch_changes_by_clnum`` / ``fetch_clnums_by_address_and_type`` keeps
  the clnums thread *tid* ran; without a tidmap it matches nothing;
* ``get_threads()`` lists each tid in first-run order with its first run's start, its last run's
  end (a run ends before the next run's start; the last one at the max clnum), the clnums it ran
  (clnum 0 not counted) and its number of runs; ``[]`` without a tidmap.

Written for the suite rather than taken from a library: it *is* the specification being tested,
so it has to be independent of the implementation (no maintained package models QIRA's format).
It only models well-formed logs: ``I`` records in strictly increasing clnum order, one per clnum,
with each record's clnum at most that of the last ``I`` record before it (or any clnum before the
first one).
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
    self,
    changes: list[Change],
    register_size: int,
    register_count: int,
    big_endian: bool,
    tidmap: list[tuple[int, int]] | None = None,
  ):
    self.changes = changes
    self.register_count = register_count
    self.registers = [_History() for _ in range(register_count)]
    self.tidmap = list(tidmap or [])
    self.thread_registers: dict[int, list[_History]] = {}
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
        tid = self.fetch_tid(clnum)
        if tid is not None:
          regs = self.thread_registers.setdefault(tid, [_History() for _ in range(register_count)])
          regs[address // register_size].set(clnum, data)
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

  def fetch_tid(self, clnum: int) -> int | None:
    if not self.tidmap:
      return None
    i = bisect.bisect_right([start for start, _ in self.tidmap], clnum)
    return self.tidmap[max(i - 1, 0)][1]

  def _ran(self, clnum: int, tid: int | None) -> bool:
    return tid is None or (self.tidmap != [] and self.fetch_tid(clnum) == tid)

  def get_threads(self) -> list[dict]:
    out: dict[int, dict] = {}
    hi = self.get_maxclnum()
    for i, (start, tid) in enumerate(self.tidmap):
      end = self.tidmap[i + 1][0] - 1 if i + 1 < len(self.tidmap) else hi
      end = max(end, start)
      t = out.setdefault(
        tid,
        {"tid": tid, "first_clnum": start, "last_clnum": end, "instructions": 0, "switches": 0},
      )
      t["last_clnum"] = end
      t["instructions"] += end - start + 1 - (1 if start == 0 else 0)
      t["switches"] += 1
    return list(out.values())

  def fetch_registers(self, clnum: int, tid: int | None = None) -> list[int]:
    clnum = LATEST if clnum == -1 else clnum
    if tid is None:
      regs = self.registers
    elif tid in self.thread_registers:
      regs = self.thread_registers[tid]
    else:
      return [0] * self.register_count
    return [v if (v := r.at(clnum)) is not None else 0 for r in regs]

  def fetch_memory(self, clnum: int, address: int, length: int) -> list[int]:
    clnum = LATEST if clnum == -1 else clnum
    out = []
    for a in range(address, address + length):
      v = self.memory[a].at(clnum) if a in self.memory else None
      out.append(0 if v is None else 0x100 | v)
    return out

  def fetch_changes_by_clnum(self, clnum: int, limit: int, tid: int | None = None) -> list[dict]:
    if clnum not in self.first_entry or not self._ran(clnum, tid):
      return []
    first = self.first_entry[clnum]
    end = next(
      (i for i in range(first + 1, len(self.changes)) if flag_to_type(self.changes[i][3]) == "I"),
      len(self.changes),
    )
    window = [i for i in range(first, end) if self.changes[i][2] == clnum]
    elsewhere = [i for i, c in enumerate(self.changes) if c[2] == clnum and not first <= i < end]
    out = []
    for i in window + elsewhere:
      if limit > 0 and len(out) == limit:
        break
      address, data, c, flags = self.changes[i]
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
    self, address: int, ttype: str, start: int, end: int, limit: int, tid: int | None = None
  ) -> list[int]:
    found = sorted(
      c for c in self.by_key.get((address, ttype), ()) if start <= c < end and self._ran(c, tid)
    )
    return found[:limit] if limit > 0 else found
