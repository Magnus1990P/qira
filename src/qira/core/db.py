"""Open a trace and answer register/memory/instruction queries.

A thin wrapper over the compiled ``PyTrace`` (the standalone ``qiradb`` distribution in ``qiradb/``; Task 13 builds it as a
standalone wheel) that takes the register layout from the trace's ``<id>.meta.json`` instead of
from ``arch.py`` constructor arguments. When no meta file is present (e.g. a legacy capture) the
caller supplies an :class:`~qira.core.arch.Arch` fallback.
"""

from __future__ import annotations

import os
import time

from qira.core import arch as _arch
from qira.core.arch import Arch
from qira.core.models import ArchInfo, TraceMeta
from qiradb import PyTrace

_LATEST = -1  # clnum sentinel meaning "the most recent value"


def _meta_path(trace_dir: str, run_id: int) -> str:
  return os.path.join(trace_dir, "%d.meta.json" % run_id)


class TraceDB:
  """A query handle over one numbered trace.

  Wraps ``PyTrace`` and maps register indices to names via the trace's :class:`ArchInfo`.
  """

  def __init__(self, log_path: str, run_id: int, archinfo: ArchInfo, meta: TraceMeta | None = None):
    self.log_path = log_path
    self.run_id = run_id
    self.arch = archinfo
    self.meta = meta
    self._db = PyTrace(
      log_path, run_id, archinfo.register_size, archinfo.register_count, archinfo.big_endian
    )

  def wait_for_update(self, timeout: float = 30.0) -> None:
    """Block until qiradb has finished its first ingest pass."""
    end = time.time() + timeout
    while not self._db.did_update():
      if time.time() > end:
        raise TimeoutError("qiradb did not finish indexing %s" % self.log_path)
      time.sleep(0.02)

  # ---- queries -------------------------------------------------------
  def minclnum(self) -> int:
    return self._db.get_minclnum()

  def maxclnum(self) -> int:
    return self._db.get_maxclnum()

  def registers(self, clnum: int = _LATEST) -> dict[str, int]:
    """Register values at ``clnum`` keyed by name (padding slots dropped)."""
    values = self._db.fetch_registers(clnum)
    names = self.arch.register_names
    return {name: values[i] for i, name in enumerate(names) if name is not None}

  def memory(self, clnum: int, address: int, length: int) -> list[int | None]:
    """``length`` bytes at ``address`` (``None`` where never written in the trace)."""
    raw = self._db.fetch_memory(clnum, address, length)
    return [(b & 0xFF) if (b & 0x100) else None for b in raw]

  def changes(self, clnum: int, limit: int = 0) -> list[dict]:
    return self._db.fetch_changes_by_clnum(clnum, limit)

  def pmaps(self) -> dict[int, str]:
    return self._db.get_pmaps()

  def clnums_by_address(
    self, address: int, ttype: str, start: int, end: int, limit: int
  ) -> list[int]:
    return self._db.fetch_clnums_by_address_and_type(address, ttype, start, end, limit)


def archinfo_from_arch(a: Arch) -> ArchInfo:
  """Build an :class:`ArchInfo` from a static :class:`Arch` descriptor."""
  return ArchInfo(
    name=a.name,
    register_names=list(a.register_names),
    register_size=a.register_size,
    big_endian=a.big_endian,
  )


def open_trace(
  trace_dir: str,
  run_id: int = 0,
  *,
  arch: Arch | str | None = None,
  wait: bool = True,
) -> TraceDB:
  """Open numbered trace ``run_id`` in ``trace_dir``.

  Uses ``<run_id>.meta.json`` for the register layout when it exists; otherwise falls back to
  ``arch`` (an :class:`Arch` or its name), which is required when there is no meta file.
  """
  log_path = os.path.join(trace_dir, str(run_id))
  meta_path = _meta_path(trace_dir, run_id)

  meta: TraceMeta | None = None
  if os.path.exists(meta_path):
    meta = TraceMeta.load(meta_path)
    archinfo = ArchInfo(
      name=meta.arch,
      register_names=meta.register_names,
      register_size=meta.register_size,
      big_endian=meta.big_endian,
    )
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
