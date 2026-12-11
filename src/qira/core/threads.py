"""Readers and writers for a trace's thread sidecars (Task 16, §3 1E).

The plugin tracer runs every guest thread on its own vCPU and writes two sidecars next to the
change log:

* ``<id>_tidmap``: which thread ran each clnum, as sorted ``(u32 start_clnum, u32 tid)`` pairs,
  one per thread switch. A run lasts until the next pair's start clnum; the first pair starts at
  clnum 0, so it also covers the start-up records.
* ``<id>_threads.jsonl``: the thread lifecycle, one JSON object per event:

  - ``{"event": "spawn", "tid", "clnum", "parent_tid"?, "pc"?, "first_clnum"?}``: a thread
    started. ``clnum`` is the parent's ``clone`` return (0 and no ``parent_tid`` for the main
    thread); ``pc``/``first_clnum`` are the new thread's first traced instruction (absent if it
    never ran one).
  - ``{"event": "fork", "tid", "parent_tid", "clnum"}``: this trace is a guest ``fork()`` child;
    ``tid`` is its only thread, ``parent_tid`` the forking thread in the parent.
  - ``{"event": "exit", "tid", "clnum"}``: the thread ended (``exit``), or was still alive when
    the process ended.

A trace without these files (``meta.json`` ``format_version`` 1, or a legacy capture) is one
thread. qiradb reads ``_tidmap`` itself for its per-thread queries; this module is the Python
side for the core and the tests.
"""

from __future__ import annotations

import bisect
import json
import os
import struct
from collections.abc import Iterable
from dataclasses import dataclass, field

from qira.core.models import ThreadInfo

_PAIR = struct.Struct(
  "<II"
)  # start clnum, tid (the tracer writes host-endian; x86_64/aarch64 hosts)


def read_tidmap(path: str) -> list[tuple[int, int]]:
  """The ``(start_clnum, tid)`` pairs of a ``_tidmap`` file (a trailing partial pair is ignored)."""
  with open(path, "rb") as f:
    data = f.read()
  n = len(data) // _PAIR.size
  return [_PAIR.unpack_from(data, i * _PAIR.size) for i in range(n)]


def write_tidmap(path: str, runs: Iterable[tuple[int, int]]) -> None:
  """Write ``(start_clnum, tid)`` pairs as a ``_tidmap`` file."""
  with open(path, "wb") as f:
    f.write(b"".join(_PAIR.pack(start, tid) for start, tid in runs))


class TidMap:
  """Which thread ran a clnum, from the ``_tidmap`` pairs (sorted by start clnum)."""

  def __init__(self, runs: Iterable[tuple[int, int]]):
    self.runs = sorted(runs)
    self._starts = [start for start, _tid in self.runs]

  def __bool__(self) -> bool:
    """False for an empty map (a trace without a ``_tidmap``)."""
    return bool(self.runs)

  def tid(self, clnum: int) -> int | None:
    """The thread that ran ``clnum`` (before the first run: the first thread), or ``None``."""
    if not self.runs:
      return None
    i = bisect.bisect_right(self._starts, clnum)
    return self.runs[max(i - 1, 0)][1]

  @classmethod
  def load(cls, path: str) -> TidMap:
    """The map in ``path``, empty when the file does not exist (a one-thread trace)."""
    return cls(read_tidmap(path) if os.path.exists(path) else [])


@dataclass
class ThreadEvent:
  """One line of ``_threads.jsonl``."""

  event: str  # spawn, fork, exit
  tid: int
  clnum: int
  parent_tid: int | None = None
  pc: int | None = None
  first_clnum: int | None = None
  extra: dict[str, object] = field(default_factory=dict)  # fields this reader does not know

  def to_json(self) -> str:
    """This event as one compact ``_threads.jsonl`` line (unset optional fields omitted)."""
    row: dict[str, object] = {"event": self.event, "tid": self.tid, "clnum": self.clnum}
    for key in ("parent_tid", "pc", "first_clnum"):
      value = getattr(self, key)
      if value is not None:
        row[key] = value
    row.update(self.extra)
    return json.dumps(row, separators=(",", ":"))


_KNOWN = {"event", "tid", "clnum", "parent_tid", "pc", "first_clnum"}


def read_thread_events(path: str) -> list[ThreadEvent]:
  """The events of a ``_threads.jsonl`` file, in file order (unparsable lines are skipped)."""
  out: list[ThreadEvent] = []
  with open(path, errors="replace") as f:
    for line in f:
      line = line.strip()
      if not line:
        continue
      try:
        row = json.loads(line)
        out.append(
          ThreadEvent(
            event=str(row["event"]),
            tid=int(row["tid"]),
            clnum=int(row["clnum"]),
            parent_tid=row.get("parent_tid"),
            pc=row.get("pc"),
            first_clnum=row.get("first_clnum"),
            extra={k: v for k, v in row.items() if k not in _KNOWN},
          )
        )
      except (ValueError, KeyError, TypeError):
        continue
  return out


def write_thread_events(path: str, events: Iterable[ThreadEvent]) -> None:
  """Write events as a ``_threads.jsonl`` file."""
  with open(path, "w") as f:
    for ev in events:
      f.write(ev.to_json() + "\n")


@dataclass
class _Run:
  """One thread's span in the tidmap: first/last clnum, instructions and number of runs."""

  first: int
  last: int
  instructions: int = 0
  switches: int = 0


def runs_by_thread(tidmap: TidMap, maxclnum: int) -> dict[int, _Run]:
  """Each thread's first and last clnum, instruction count and number of runs.

  qiradb's ``get_threads`` computes the same from the same file. Clnum 0 (start-up records) is
  not counted as an instruction; the last run ends at ``maxclnum``.
  """
  out: dict[int, _Run] = {}
  runs = tidmap.runs
  for i, (start, tid) in enumerate(runs):
    end = runs[i + 1][0] - 1 if i + 1 < len(runs) else maxclnum
    end = max(end, start)
    r = out.setdefault(tid, _Run(first=start, last=end))
    r.last = end
    r.instructions += end - start + 1 - (1 if start == 0 else 0)
    r.switches += 1
  return out


def thread_list(
  events: list[ThreadEvent], tidmap: TidMap, minclnum: int, maxclnum: int, pid: int | None = None
) -> list[ThreadInfo]:
  """The threads of a trace, in the order they first ran (spawn order for those that never ran).

  Merges the lifecycle events with the runs in the tidmap. A trace with neither (format 1) is one
  thread: ``pid`` (the log header's), running ``[minclnum, maxclnum]``.
  """
  if not events and not tidmap:
    return [
      ThreadInfo(
        tid=pid or 0,
        first_clnum=minclnum,
        last_clnum=maxclnum,
        instructions=max(0, maxclnum - max(minclnum, 1) + 1),
      )
    ]
  runs = runs_by_thread(tidmap, maxclnum)
  info: dict[int, ThreadInfo] = {}

  def get(tid: int) -> ThreadInfo:
    """The entry for ``tid``, created from its tidmap runs on first use."""
    if tid not in info:
      r = runs.get(tid)
      info[tid] = ThreadInfo(
        tid=tid,
        first_clnum=r.first if r else None,
        last_clnum=r.last if r else None,
        instructions=r.instructions if r else 0,
        switches=r.switches if r else 0,
      )
    return info[tid]

  for tid in runs:  # first-run order
    get(tid)
  for ev in events:
    t = get(ev.tid)
    if ev.event in ("spawn", "fork"):
      t.parent_tid = ev.parent_tid
      t.spawn_clnum = ev.clnum
      t.forked = ev.event == "fork"
      if ev.pc is not None:
        t.start_pc = ev.pc
    elif ev.event == "exit":
      t.exit_clnum = ev.clnum
  return list(info.values())
