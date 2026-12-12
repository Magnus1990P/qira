"""Open a trace and answer register/memory/instruction queries.

A thin wrapper over the compiled ``qiradb.PyTrace`` (the standalone ``qiradb`` distribution in
``qiradb/``) that takes the register layout from the trace's ``<id>.meta.json`` instead of from
``arch.py`` constructor arguments. When no meta file is present (e.g. a legacy capture) the caller
supplies an :class:`~qira.core.arch.Arch` fallback. Queries take an optional ``tid`` to restrict
them to one thread of a multithreaded (format 2) trace.

The behaviour of ``PyTrace`` itself is specified by the conformance suite in ``qiradb/tests/``.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from qira.core import arch as _arch
from qira.core import log as _log
from qira.core.arch import Arch
from qira.core.models import ArchInfo, TraceMeta
from qiradb import PyTrace

if TYPE_CHECKING:  # a TypedDict that only exists in the extension's type stub
  from qiradb.qiradb import Change, ThreadSummary

_LATEST = -1  # clnum sentinel meaning "the most recent value"

# meta.json format versions this reader understands (2 = threads, Stage 1E / Task 16)
SUPPORTED_FORMAT_VERSIONS = frozenset({1, 2})


def _meta_path(trace_dir: str, run_id: int) -> str:
  """The path of trace ``run_id``'s ``<id>.meta.json``."""
  return os.path.join(trace_dir, "%d.meta.json" % run_id)


def _log_tail(log_path: str) -> tuple[int, int] | None:
  """The last instruction's clnum in the log and how many of its records qiradb must index.

  Returns ``(clnum, count)`` where ``clnum`` is that of the last ``I`` record and ``count`` the
  number of records of that clnum from the ``I`` record to the end of the log (what
  ``fetch_changes_by_clnum(clnum)`` returns once they are indexed). In a multithreaded log
  (format 2) records of earlier clnums can follow it; they are not counted. ``count == 0`` (and
  ``clnum`` the highest one) when records of a later clnum without an ``I`` record follow it or
  the log has no ``I`` record (``(0, 0)`` when it has an invalid or truncated record, so only
  one ingest pass can be waited for), or ``None`` for an empty log.
  Only the records present now are considered; a live trace may grow after this.
  """
  with open(log_path, "rb") as f:
    entries = _log.get_log_length(f)
    if not entries or entries <= 1:
      return None
    # walk back from the end in chunks until the last I record
    end = entries
    tail: list[_log.Change] = []
    while end > 1:
      start = max(1, end - 4096)
      chunk = _log.read_log(f, seek=start, cnt=end - start)
      if len(chunk) != end - start:  # an invalid/short record: no probe, wait for one pass
        return (0, 0)
      tail = chunk + tail
      if any(flags & _log.IS_START for _a, _d, _c, flags in chunk):
        break
      end = start
  for i in range(len(tail) - 1, -1, -1):
    if tail[i][3] & _log.IS_START:
      last = max(rec[2] for rec in tail[i:])
      if last != tail[i][2]:
        return (last, 0)  # records of a later clnum without an I record
      return (last, sum(1 for rec in tail[i:] if rec[2] == last))
  return (max(rec[2] for rec in tail), 0)  # no I record


class TraceDB:
  """A query handle over one numbered trace.

  Wraps ``PyTrace`` and maps register indices to names via the trace's :class:`ArchInfo`.

  Args:
    log_path: The change log (``<trace_dir>/<run_id>``).
    run_id: The trace's number.
    archinfo: The register layout to read the log with.
    meta: The trace's ``meta.json``, if it has one.

  Raises:
    ValueError: ``archinfo`` has no registers or a non-positive register size.
  """

  def __init__(self, log_path: str, run_id: int, archinfo: ArchInfo, meta: TraceMeta | None = None):
    if archinfo.register_size <= 0 or archinfo.register_count <= 0:
      raise ValueError(
        "invalid register layout for %s: size %d, count %d"
        % (log_path, archinfo.register_size, archinfo.register_count)
      )
    self.log_path = log_path
    self.run_id = run_id
    self.arch = archinfo
    self.meta = meta
    self._db = PyTrace(
      log_path, run_id, archinfo.register_size, archinfo.register_count, archinfo.big_endian
    )

  def wait_for_update(self, timeout: float = 30.0) -> None:
    """Block until qiradb has indexed every record that is in the log now.

    qiradb indexes on a background thread, at most 1M records per pass, and ``did_update()``
    turns true after **each** pass, so it alone does not mean the log is fully indexed. This
    waits until the last clnum present at the call is indexed completely (checked with
    ``fetch_changes_by_clnum``, which only returns indexed records). An empty log returns at
    once. Records appended later (a live trace) are indexed as they arrive.
    """
    tail = _log_tail(self.log_path)
    if tail is None:
      return
    last, count = tail
    end = time.time() + timeout
    seen_update = False
    while True:
      seen_update = self._db.did_update() or seen_update
      if seen_update and self._db.get_maxclnum() >= last:
        if count == 0 or len(self._db.fetch_changes_by_clnum(last, 0)) >= count:
          return
      if time.time() > end:
        raise TimeoutError("qiradb did not finish indexing %s" % self.log_path)
      time.sleep(0.02)

  def did_update(self) -> bool:
    """Whether qiradb finished an indexing pass since the last call (a live trace grew).

    Each call resets it. :meth:`wait_for_update` also consumes it, so a watcher that polls this
    should also compare :meth:`maxclnum`.
    """
    return bool(self._db.did_update())

  # ---- queries -------------------------------------------------------
  def minclnum(self) -> int:
    """The lowest clnum indexed so far."""
    return self._db.get_minclnum()

  def maxclnum(self) -> int:
    """The highest clnum indexed so far."""
    return self._db.get_maxclnum()

  def registers(self, clnum: int = _LATEST, tid: int | None = None) -> dict[str, int]:
    """Register values at ``clnum`` keyed by name (padding slots dropped).

    With ``tid``, thread ``tid``'s own registers (its last writes at or before ``clnum``);
    without, the last writes by any thread.
    """
    values = self._db.fetch_registers(clnum, tid)
    names = self.arch.register_names
    return {name: values[i] for i, name in enumerate(names) if name is not None}

  def raw_registers(self, clnum: int = _LATEST, tid: int | None = None) -> list[int]:
    """The full register vector at ``clnum`` by slot index (padding slots included).

    Analyses that map a register *change* back to its slot (``address // register_size``)
    need the index-aligned list, not the name-keyed dict :meth:`registers` returns.
    """
    return list(self._db.fetch_registers(clnum, tid))

  def memory(self, clnum: int, address: int, length: int) -> list[int | None]:
    """``length`` bytes at ``address`` (``None`` where never written in the trace)."""
    raw = self._db.fetch_memory(clnum, address, length)
    return [(b & 0xFF) if (b & 0x100) else None for b in raw]

  def changes(self, clnum: int, limit: int = 0, tid: int | None = None) -> list[Change]:
    """The records of ``clnum`` (none if ``tid`` is given and another thread ran it)."""
    return self._db.fetch_changes_by_clnum(clnum, limit, tid)

  def tid(self, clnum: int) -> int | None:
    """The thread that ran ``clnum``, or ``None`` for a trace without a ``_tidmap``."""
    return self._db.fetch_tid(clnum)

  def threads(self) -> list[ThreadSummary]:
    """qiradb's per-thread runs (tid, first/last clnum, instructions, switches)."""
    return self._db.get_threads()

  def pmaps(self) -> dict[int, str]:
    """The pages the trace touched: page address -> ``instruction``/``memory``/``romemory``."""
    return self._db.get_pmaps()

  def clnums_by_address(
    self, address: int, ttype: str, start: int, end: int, limit: int, tid: int | None = None
  ) -> list[int]:
    """The clnums in ``[start, end)`` with a ``ttype`` record at ``address``, ascending.

    Args:
      address: The memory address or register offset.
      ttype: The record type (``I``, ``L``, ``S``, ``R``, ``W``, ...).
      start: The first clnum to consider.
      end: The clnum to stop before.
      limit: At most this many clnums (0: no limit).
      tid: Only the clnums thread ``tid`` ran.
    """
    return self._db.fetch_clnums_by_address_and_type(address, ttype, start, end, limit, tid)


def archinfo_from_arch(a: Arch) -> ArchInfo:
  """Build an :class:`ArchInfo` from a static :class:`Arch` descriptor."""
  return ArchInfo(
    name=a.name,
    register_names=list(a.register_names),
    register_size=a.register_size,
    big_endian=a.big_endian,
  )


def archinfo_from_meta(meta: TraceMeta, source: str = "meta.json") -> ArchInfo:
  """Build an :class:`ArchInfo` from a trace's meta.json, rejecting formats this reader lacks."""
  if meta.format_version not in SUPPORTED_FORMAT_VERSIONS:
    raise ValueError(
      "%s: meta.json format_version %d is not supported (this reader knows %s)"
      % (source, meta.format_version, sorted(SUPPORTED_FORMAT_VERSIONS))
    )
  return ArchInfo(
    name=meta.arch,
    register_names=meta.register_names,
    register_size=meta.register_size,
    big_endian=meta.big_endian,
  )


def open_trace(
  trace_dir: str,
  run_id: int = 0,
  *,
  arch: Arch | str | None = None,
  wait: bool = True,
) -> TraceDB:
  """Open numbered trace ``run_id`` in ``trace_dir``.

  Uses ``<run_id>.meta.json`` for the register layout when it exists (``arch`` is then
  ignored); otherwise falls back to ``arch`` (an :class:`Arch` or its name), which is required
  when there is no meta file. With ``wait`` it returns once the log present now is indexed.
  """
  log_path = os.path.join(trace_dir, str(run_id))
  meta_path = _meta_path(trace_dir, run_id)

  meta: TraceMeta | None = None
  if os.path.exists(meta_path):
    meta = TraceMeta.load(meta_path)
    archinfo = archinfo_from_meta(meta, meta_path)
  elif arch is not None:
    a = arch if isinstance(arch, Arch) else _arch.by_name(arch)
    archinfo = archinfo_from_arch(a)
  else:
    raise ValueError(
      "no %s and no arch fallback given; cannot determine the register layout" % meta_path
    )

  db = TraceDB(log_path, run_id, archinfo, meta)
  if wait:
    db.wait_for_update()
  return db
