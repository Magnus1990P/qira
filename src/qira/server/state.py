"""What one server process holds: the settings, the program and its opened traces.

A :class:`ServerState` is created by the app's lifespan (``create_app``) and reached by the
endpoints through ``request.app.state.qira``; there are no module globals. Traces are opened on
first use and kept open, because qiradb indexes a live trace as it grows. Opening is guarded by a
lock: FastAPI runs the synchronous endpoints in a thread pool.
"""

from __future__ import annotations

import logging
import os
import threading

from qira.config import Settings
from qira.core import arch as _arch
from qira.core.models import TraceMeta
from qira.core.program import Program
from qira.core.trace import Analysis, Trace, TraceStore

logger = logging.getLogger(__name__)


class TraceNotFoundError(LookupError):
  """No trace with that id in the trace directory."""


class NoProgramError(LookupError):
  """The server has no program: no binary was given and no trace names one."""


class ServerState:
  """The program, the trace store and the opened traces of one server.

  Args:
    settings: Paths (``trace_dir``, ``cache_dir``) and ``with_static``.
    program: The binary's :class:`~qira.core.program.Program`; ``None`` when there is none yet.
  """

  def __init__(self, settings: Settings, program: Program | None = None):
    self.settings = settings
    self.program = program
    self.store = program.store if program is not None else TraceStore(str(settings.trace_dir))
    self._traces: dict[int, Trace] = {}
    self._analysed: dict[int, int] = {}  # fork -> maxclnum the cached analysis covers
    self._lock = threading.RLock()
    self._trace_locks: dict[int, threading.Lock] = {}
    self._inodes: dict[int, int] = {}  # fork -> inode of the log it was opened from

  @classmethod
  def load(cls, settings: Settings, binary: str | None = None) -> ServerState:
    """Open ``binary`` (or the binary of the lowest trace that names one) and its traces.

    With ``settings.with_static`` the static analysis runs here (it can take a while).
    """
    path = binary or _binary_from_traces(TraceStore(str(settings.trace_dir)))
    program = Program(path, settings) if path else None
    if program is not None and settings.with_static:
      program.analyze()
    return cls(settings, program)

  # ---- program -------------------------------------------------------
  def require_program(self) -> Program:
    """The program (raises :class:`NoProgramError` when there is none)."""
    if self.program is None:
      raise NoProgramError("no program: start the server with a binary or record a trace")
    return self.program

  def arch(self, fork: int | None = None) -> _arch.Arch:
    """The arch of trace ``fork`` (from its meta.json), else of the program."""
    if fork is not None:
      meta = self.meta(fork)
      if meta is not None:
        return _arch.by_name(meta.arch)
    return self.require_program().arch

  # ---- traces --------------------------------------------------------
  def forks(self) -> list[int]:
    """The trace ids in the trace directory, ascending."""
    return self.store.runs()

  def meta(self, fork: int) -> TraceMeta | None:
    """Trace ``fork``'s ``meta.json`` (``None`` while the tracer is still writing it)."""
    path = self.store.meta_path(fork)
    if not os.path.exists(path):
      return None
    try:
      return TraceMeta.load(path)
    except (OSError, ValueError):
      return None

  def trace(self, fork: int) -> Trace:
    """Trace ``fork``, opened on first use (raises :class:`TraceNotFoundError`).

    A trace whose log file was replaced since it was opened (the backend atomically rewrites a
    finished log to add the derived ``R`` records) is opened again.
    """
    with self._lock:
      ino = _inode(self.store.log_path(fork))
      trace = self._traces.get(fork)
      if trace is not None:
        if ino is None:  # deleted behind our back
          self.forget(fork)
          raise TraceNotFoundError("no trace %d" % fork)
        if ino == self._inodes.get(fork):
          return trace
        self.forget(fork)
      if ino is None:
        raise TraceNotFoundError("no trace %d" % fork)
      program = self.program
      fallback = program.arch if program is not None else None
      static = program.static if program is not None else None
      try:
        trace = Trace.open(self.store, fork, static, fallback, wait=True)
      except ValueError as e:  # no meta.json and no program to take the arch from
        raise TraceNotFoundError("trace %d cannot be opened: %s" % (fork, e)) from e
      self._traces[fork] = trace
      self._inodes[fork] = ino
      self._trace_locks[fork] = threading.Lock()
      return trace

  def analysis(self, fork: int, force: bool = False) -> Analysis:
    """Trace ``fork``'s flow/depth analysis, recomputed when the trace has grown (or ``force``)."""
    trace = self.trace(fork)
    with self._trace_locks[fork]:
      maxclnum = trace.maxclnum()
      force = force or self._analysed.get(fork) != maxclnum
      result = trace.analyse(force=force)
      self._analysed[fork] = maxclnum
      return result

  def forget(self, fork: int) -> None:
    """Drop trace ``fork`` from the open traces (after it was deleted)."""
    with self._lock:
      self._traces.pop(fork, None)
      self._analysed.pop(fork, None)
      self._trace_locks.pop(fork, None)
      self._inodes.pop(fork, None)

  def open_traces(self) -> dict[int, Trace]:
    """The traces opened so far (a copy)."""
    with self._lock:
      return dict(self._traces)


def _inode(path: str) -> int | None:
  """The inode of ``path``, or ``None`` if it does not exist."""
  try:
    return os.stat(path).st_ino
  except OSError:
    return None


def _binary_from_traces(store: TraceStore) -> str | None:
  """The binary of the lowest-numbered trace whose ``meta.json`` names an existing file."""
  for fork in store.runs():
    path = store.meta_path(fork)
    if not os.path.exists(path):
      continue
    try:
      binary = TraceMeta.load(path).binary_path
    except (OSError, ValueError):
      continue
    if os.path.exists(binary):
      return binary
  return None
