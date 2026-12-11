"""A recorded trace: the change log plus its sidecars, read through :class:`~qira.core.db.TraceDB`.

Ports ``qira_program.Trace``, with the design the plan calls for: an explicit
:class:`TraceStore` that owns a trace directory and resolves the ``<id>`` / ``<id>_base`` /
``<id>_strace`` / ``<id>_syscalls.jsonl`` / ``<id>.meta.json`` / ``<id>_tidmap`` /
``<id>_threads.jsonl`` paths, and a :class:`Trace` that starts **no** background analysis
thread. Analysis is computed on first request and cached (per thread); the caller controls when
that happens.
"""

from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass
from typing import TYPE_CHECKING

from qira.core import analysis as _analysis
from qira.core import db as _db
from qira.core import log as _log
from qira.core import threads as _threads
from qira.core.arch import Arch
from qira.core.models import Syscall, ThreadInfo

if TYPE_CHECKING:
  from qira.core.static.store import Static


class TraceStore:
  """A directory of numbered traces and their sidecars."""

  def __init__(self, trace_dir: str):
    self.trace_dir = trace_dir.rstrip("/") or "/"

  def path(self, run_id: int, suffix: str = "") -> str:
    """The path of trace ``run_id``'s file with ``suffix`` (``<dir>/<id><suffix>``)."""
    return os.path.join(self.trace_dir, "%d%s" % (run_id, suffix))

  def log_path(self, run_id: int) -> str:
    """The change log, ``<id>``."""
    return self.path(run_id)

  def base_path(self, run_id: int) -> str:
    """The module map, ``<id>_base``."""
    return self.path(run_id, "_base")

  def strace_path(self, run_id: int) -> str:
    """The syscall text log, ``<id>_strace``."""
    return self.path(run_id, "_strace")

  def syscalls_path(self, run_id: int) -> str:
    """The structured syscall log, ``<id>_syscalls.jsonl``."""
    return self.path(run_id, "_syscalls.jsonl")

  def meta_path(self, run_id: int) -> str:
    """The metadata sidecar, ``<id>.meta.json``."""
    return self.path(run_id, ".meta.json")

  def tidmap_path(self, run_id: int) -> str:
    """Which thread ran each clnum, ``<id>_tidmap`` (Task 16)."""
    return self.path(run_id, "_tidmap")

  def threads_path(self, run_id: int) -> str:
    """The thread lifecycle events, ``<id>_threads.jsonl`` (Task 16)."""
    return self.path(run_id, "_threads.jsonl")

  def exists(self, run_id: int) -> bool:
    """Whether trace ``run_id``'s change log exists."""
    return os.path.exists(self.log_path(run_id))

  def header(self, run_id: int) -> _log.LogHeader:
    """The log header of trace ``run_id`` (fork lineage: ``parent_id``, ``first_clnum``)."""
    with open(self.log_path(run_id), "rb") as f:
      return _log.read_header(f)

  def forks_of(self, run_id: int) -> list[int]:
    """The traces forked directly from ``run_id`` (guest ``fork()`` or fork-at-clnum)."""
    out: list[int] = []
    for rid in self.runs():
      try:
        if rid != run_id and self.header(rid).parent_id == run_id:
          out.append(rid)
      except (OSError, ValueError):
        continue
    return out

  def runs(self) -> list[int]:
    """The numbered trace ids present, sorted (``0``, ``1``, …; sidecars ignored)."""
    out: list[int] = []
    try:
      for fn in os.listdir(self.trace_dir):
        if "_" not in fn and "." not in fn:
          try:
            out.append(int(fn))
          except ValueError:
            pass
    except OSError:
      pass
    return sorted(out)


@dataclass
class Analysis:
  """The cached result of analysing a trace."""

  flow: list[_analysis.FlowEntry]
  dmap: list[int]
  picture: str | None
  maxd: int


class Trace:
  """One opened trace: queries over :class:`~qira.core.db.TraceDB`, plus sidecar readers."""

  def __init__(self, handle: _db.TraceDB, run_id: int, store: TraceStore, static, arch: Arch):  # type: ignore[no-untyped-def]
    self.db = handle
    self.run_id = run_id
    self.store = store
    self.static: Static = static
    self.arch = arch
    self._analysis: dict[int | None, Analysis] = {}
    self.load_base_memory()

  @classmethod
  def open(
    cls, store: TraceStore, run_id: int, static, arch: Arch | None = None, wait: bool = True
  ) -> Trace:  # type: ignore[no-untyped-def]
    """Open trace ``run_id`` from ``store``.

    Args:
      store: The trace directory.
      run_id: The trace's number.
      static (Static | None): The binary's static view, for disassembly and base memory.
      arch: The fallback arch for a trace without ``meta.json``.
      wait: Return only once the log present now is indexed.
    """
    handle = _db.open_trace(store.trace_dir, run_id, arch=arch, wait=wait)
    return cls(handle, run_id, store, static, handle_arch(handle, arch))

  # ---- queries -------------------------------------------------------
  def minclnum(self) -> int:
    """The lowest clnum indexed so far."""
    return self.db.minclnum()

  def maxclnum(self) -> int:
    """The highest clnum indexed so far."""
    return self.db.maxclnum()

  def registers(self, clnum: int = -1, tid: int | None = None) -> dict[str, int]:
    """Register values at ``clnum`` by name; see :meth:`qira.core.db.TraceDB.registers`."""
    return self.db.registers(clnum, tid)

  def raw_registers(self, clnum: int = -1, tid: int | None = None) -> list[int]:
    """The register vector at ``clnum`` by slot; see :meth:`qira.core.db.TraceDB.raw_registers`."""
    return self.db.raw_registers(clnum, tid)

  # ---- threads (Task 16) ---------------------------------------------
  def tid(self, clnum: int) -> int | None:
    """The thread that ran ``clnum`` (``None`` for a one-thread, format 1 trace)."""
    return self.db.tid(clnum)

  def threads(self) -> list[ThreadInfo]:
    """The trace's threads, in the order they first ran.

    From ``_threads.jsonl`` (spawn, exit, parent) and the ``_tidmap`` runs. A trace without them
    (format 1, legacy) is one thread: the log header's pid.
    """
    events_path = self.store.threads_path(self.run_id)
    events = _threads.read_thread_events(events_path) if os.path.exists(events_path) else []
    tidmap = _threads.TidMap.load(self.store.tidmap_path(self.run_id))
    pid: int | None = None
    if not events and not tidmap:
      try:
        pid = self.store.header(self.run_id).pid
      except (OSError, ValueError):
        pid = None
    return _threads.thread_list(events, tidmap, self.minclnum(), self.maxclnum(), pid)

  def memory(self, clnum: int, address: int, length: int, fill_static: bool = True):  # type: ignore[no-untyped-def]
    """``length`` bytes at ``address``: trace values, with static base memory filling gaps."""
    out = self.db.memory(clnum, address, length)
    if fill_static and self.static is not None:
      for i, b in enumerate(out):
        if b is None:
          chunk = self.static.memory(address + i, 1)
          if chunk:
            out[i] = chunk[0]
    return out

  # ---- sidecars ------------------------------------------------------
  def syscalls(self) -> list[Syscall]:
    """The trace's syscalls, from the structured ``_syscalls.jsonl`` or the ``_strace`` text."""
    jsonl = self.store.syscalls_path(self.run_id)
    if os.path.exists(jsonl):
      return _read_syscalls_jsonl(jsonl)
    return _read_strace(self.store.strace_path(self.run_id))

  # ---- analysis (lazy, no thread) ------------------------------------
  def analyse(self, force: bool = False, tid: int | None = None) -> Analysis:
    """Compute (and cache) the flow, call-depth map, timeline picture for this trace.

    With ``tid``, for that thread's instructions only (the other clnums are gaps).
    """
    cached = self._analysis.get(tid)
    if cached is not None and not force:
      return cached
    mn, mx = self.minclnum(), self.maxclnum()
    flow = _analysis.instruction_flow(self.db, self.static, mn, mx, tid=tid)
    dmap = _analysis.hacked_depth_map(flow, self.static, self.arch)
    _analysis.analyse_calls(self.db, self.static, self.arch, flow, dmap, tid=tid)
    picture = _analysis.vtimeline_picture(dmap, mn, mx)
    maxd = max((d for d in dmap if d >= 0), default=0)
    self._analysis[tid] = Analysis(flow=flow, dmap=dmap, picture=picture, maxd=maxd)
    return self._analysis[tid]

  # ---- base memory ---------------------------------------------------
  def load_base_memory(self) -> None:
    """Fill the static store's base memory from the trace's ``_base`` module map.

    Lets the static disassembler read instructions that ran in shared libraries (whose bytes are
    not in the main ELF), so the flow and analyses cover library code, not just the main binary.
    """
    if self.static is None:
      return
    # a plugin fork (Task 15) has a complete _base of its own; legacy forks only had the root's
    base_path = self.store.base_path(self.run_id)
    if not os.path.exists(base_path):
      base_path = self.store.base_path(self._forkbase())
    if not os.path.exists(base_path):
      return
    with open(base_path, errors="replace") as f:
      lines = f.read().split("\n")
    for ln in lines:
      parts = ln.split(" ")
      if len(parts) < 3 or "-" not in parts[0]:
        continue
      lo_s, hi_s = parts[0].split("-")
      try:
        lo, hi, offset = int(lo_s, 16), int(hi_s, 16), int(parts[1], 16)
      except ValueError:
        continue
      fn = " ".join(parts[2:])
      try:
        with open(fn, "rb") as src:
          src.seek(offset)
          dat = src.read(hi - lo)
      except OSError:
        continue
      self.static.add_memory_chunk(lo, dat)

  def _forkbase(self) -> int:
    """Follow the fork lineage to the base trace that owns the ``_base`` file."""
    seen: set[int] = set()
    rid = self.run_id
    while rid not in seen:
      seen.add(rid)
      try:
        with open(self.store.log_path(rid), "rb") as f:
          header = f.read(0x18)
        parent = struct.unpack("i", header[0x10:0x14])[0]
      except (OSError, struct.error):
        return rid
      if parent == -1 or parent == rid:
        return rid
      rid = parent
    return rid


def handle_arch(handle: _db.TraceDB, fallback: Arch | None) -> Arch:
  """The :class:`Arch` a trace was opened with (from its meta, else the fallback)."""
  from qira.core import arch as _arch

  try:
    return _arch.by_name(handle.arch.name)
  except KeyError:
    if fallback is not None:
      return fallback
    raise


def _read_syscalls_jsonl(path: str) -> list[Syscall]:
  """Parse ``<id>_syscalls.jsonl`` (unparsable lines are skipped)."""
  out: list[Syscall] = []
  with open(path, errors="replace") as f:
    for line in f:
      line = line.strip()
      if not line:
        continue
      try:
        row = json.loads(line)
      except ValueError:
        continue
      out.append(
        Syscall(
          clnum=row.get("clnum", 0),
          pid=row.get("pid", 0),
          name=row.get("name", "syscall_%s" % row.get("nr", "?")),
          args=list(row.get("args", [])),
          ret=row.get("ret"),
        )
      )
  return out


def _read_strace(path: str) -> list[Syscall]:
  """Parse the ``<id>_strace`` text (``<clnum> <pid> <call> = <ret>`` lines); empty if absent."""
  if not os.path.exists(path):
    return []
  out: list[Syscall] = []
  with open(path, "rb") as f:
    raw = f.read()
  text = bytes(b for b in raw if b < 0x80).decode("ascii")  # tracer emits raw guest bytes
  for ln in text.split("\n"):
    if not ln:
      continue
    parts = ln.split(" ")
    try:
      clnum, pid = int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
      continue
    sc = " ".join(parts[2:])
    name = sc.split("(", 1)[0]
    ret: int | None = None
    if ") = " in sc:
      try:
        ret = int(sc.split(") = ")[1].split(" ")[0], 0)
      except ValueError:
        ret = None
    out.append(Syscall(clnum=clnum, pid=pid, name=name, ret=ret, text=sc))
  return out
