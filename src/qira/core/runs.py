r"""Traced runs that execute in the background, with their stdin and stdout reachable (Task 22).

The :class:`RunManager` starts runs through a tracer backend's asyncio interface
(:meth:`QemuPluginBackend.start <qira.core.tracers.qemu_plugin.QemuPluginBackend.start>` and
``start_fork``), keeps at most ``Settings.max_runs`` of them running, and lets any number of
listeners follow a run's output: the TCP server of :mod:`qira.core.tracers.socat`, and from Task 20
the WebSocket. Everything runs on one asyncio event loop; the manager is not thread-safe.

Example:
  >>> async def demo(manager):  # doctest: +SKIP
  ...   run = await manager.start("tests/fixtures/bin/x86_64/interact")
  ...   async with manager.subscribe(run.run_id) as output:
  ...     await manager.write(run.run_id, b"bob\\n7\\nquit\\n")
  ...     async for chunk in output:
  ...       print(chunk)
  ...   return (await manager.wait(run.run_id)).returncode
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from qira.config import Settings
from qira.core.tracers.base import TraceResult

logger = logging.getLogger(__name__)

#: how much of a run's output is kept for listeners that subscribe late
DEFAULT_BACKLOG = 64 * 1024
_CHUNK = 4096


class RunState(StrEnum):
  """Where a run is in its life."""

  RUNNING = "running"
  """The program is running (or its trace is being finished)."""
  EXITED = "exited"
  """The program exited and its trace is complete."""
  KILLED = "killed"
  """The run was killed (:meth:`RunManager.kill` or shutdown); what was traced is kept."""
  FAILED = "failed"
  """Finishing the trace failed; see :attr:`RunInfo.error`."""


class RunInfo(BaseModel):
  """A snapshot of one run, as the manager (and from Task 27 the REST API) reports it.

  Attributes:
    run_id: The trace id the run writes.
    kind: ``"trace"`` for a new trace, ``"fork"`` for a fork-at-clnum of ``parent_id``.
    binary: The traced binary.
    argv: Its arguments.
    parent_id: The forked trace (forks only).
    clnum: The fork point (forks only).
    state: See :class:`RunState`.
    returncode: The exit status once known (``-N``: killed by signal ``N``).
    forks: Traces of child processes the program forked (known after it exited).
    started: When the run started (``time.time()``).
    ended: When the run ended, or ``None``.
    error: Why finishing the trace failed (``state == "failed"``).
  """

  run_id: int
  kind: Literal["trace", "fork"]
  binary: str
  argv: list[str] = []
  parent_id: int | None = None
  clnum: int | None = None
  state: RunState = RunState.RUNNING
  returncode: int | None = None
  forks: list[int] = []
  started: float
  ended: float | None = None
  error: str | None = None


class RunError(RuntimeError):
  """A request the manager cannot carry out (base class)."""


class RunLimitError(RunError):
  """``max_runs`` runs are already running."""


class UnknownRunError(RunError, KeyError):
  """No run with that id was started by this manager."""


class RunNotRunningError(RunError):
  """The run has ended (or its stdin was closed), so it takes no more input."""


class _Handle(Protocol):
  """What the manager needs from a started run (:class:`~qira.core.tracers.base.RunHandle`)."""

  run_id: int

  @property
  def stdin(self) -> asyncio.StreamWriter | None:
    """The program's stdin pipe."""
    ...

  @property
  def stdout(self) -> asyncio.StreamReader | None:
    """The program's stdout (and stderr) pipe."""
    ...

  @property
  def returncode(self) -> int | None:
    """The exit status, once the program has exited."""
    ...

  async def wait(self) -> TraceResult:
    """Wait for the exit and finish the trace."""
    ...

  def terminate(self) -> None:
    """Ask the run to stop (SIGTERM)."""
    ...

  def kill(self) -> None:
    """Kill the run (SIGKILL)."""
    ...


class Backend(Protocol):
  """The asyncio half of a tracer backend (:class:`~qira.core.tracers.qemu_plugin.QemuPluginBackend`)."""

  async def start(
    self,
    binary: str,
    args: list[str] | None = None,
    *,
    env_extra: Mapping[str, str] | None = None,
    **options: Any,
  ) -> _Handle:
    """Start tracing ``binary`` (piped stdin/stdout unless ``options`` say otherwise)."""
    ...

  async def start_fork(
    self,
    parent_id: int,
    clnum: int,
    *,
    registers: Mapping[str, int] | None = None,
    memory: Mapping[int, bytes] | None = None,
  ) -> _Handle:
    """Start a fork of ``parent_id`` at ``clnum`` with piped stdin/stdout."""
    ...


class _Run:
  """The manager's live record of one run: handle, output fan-out, bookkeeping."""

  def __init__(self, handle: _Handle, info: RunInfo, backlog: int):
    self.handle = handle
    self.info = info
    self.backlog = bytearray()
    self.backlog_limit = backlog
    self.listeners: set[asyncio.Queue[bytes | None]] = set()
    self.stdin_open = handle.stdin is not None
    self.killed = False
    self.done = asyncio.Event()
    self.task: asyncio.Task[None] | None = None

  def publish(self, chunk: bytes | None) -> None:
    """Send an output chunk (``None``: the end) to every listener and keep it in the backlog."""
    if chunk:
      self.backlog += chunk
      if len(self.backlog) > self.backlog_limit:
        del self.backlog[: len(self.backlog) - self.backlog_limit]
    for q in self.listeners:
      q.put_nowait(chunk)


class Subscription:
  """A listener's view of a run's output: iterate it for ``bytes`` chunks until the run ends.

  Use it as an async context manager (:meth:`RunManager.subscribe`) so it is removed when done.
  """

  def __init__(self, run: _Run, backlog: bool):
    self._run = run
    self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    if backlog and run.backlog:
      self._queue.put_nowait(bytes(run.backlog))
    if run.done.is_set():
      self._queue.put_nowait(None)
    else:
      run.listeners.add(self._queue)

  async def __aenter__(self) -> Subscription:
    return self

  async def __aexit__(self, *exc: object) -> None:
    self.close()

  def close(self) -> None:
    """Stop listening (the run goes on)."""
    self._run.listeners.discard(self._queue)

  def __aiter__(self) -> AsyncIterator[bytes]:
    return self._chunks()

  async def _chunks(self) -> AsyncIterator[bytes]:
    """Yield the queued chunks until the end marker."""
    while (chunk := await self._queue.get()) is not None:
      yield chunk


class RunManager:
  """Start traced runs, talk to them, and keep track of them.

  Args:
    settings: ``max_runs`` limits the runs running at once.
    backend: The tracer backend (default: the QEMU plugin backend on ``settings``).
    backlog: How many bytes of each run's output a late listener still receives.
  """

  def __init__(
    self, settings: Settings, backend: Backend | None = None, *, backlog: int = DEFAULT_BACKLOG
  ):
    if backend is None:
      from qira.core.tracers.qemu_plugin import QemuPluginBackend

      backend = QemuPluginBackend(settings)  # type: ignore[assignment]
    self.settings = settings
    self.backend: Backend = backend  # type: ignore[assignment]
    self.backlog = backlog
    self._runs: dict[int, _Run] = {}
    self._listeners: list[Callable[[RunInfo], None]] = []

  def add_listener(self, callback: Callable[[RunInfo], None]) -> None:
    """Call ``callback`` with each run as it starts (the WebSocket hub follows every run).

    It is called on the event loop, right after the run is registered, so a
    :meth:`subscribe` made in it misses no output.
    """
    self._listeners.append(callback)

  # ---- starting ------------------------------------------------------
  async def start(
    self,
    binary: str,
    args: Sequence[str] = (),
    *,
    env_extra: Mapping[str, str] | None = None,
    inherit_stdio: bool = False,
    **options: Any,
  ) -> RunInfo:
    """Start tracing ``binary`` with ``args``; its stdin and stdout are piped to this manager.

    With ``inherit_stdio`` the program uses this process's terminal instead (``qira run``
    without ``--server``); then it has no stdin to write to and no output to follow. Other
    ``options`` go to the backend's ``start`` (``gate=`` for ``--gate-trace``).

    Raises:
      RunLimitError: ``max_runs`` runs are running.
    """
    self._check_limit()
    if inherit_stdio:
      options.update(stdin=None, stdout=None, stderr=None)
    handle = await self.backend.start(binary, list(args), env_extra=env_extra, **options)
    info = RunInfo(
      run_id=handle.run_id, kind="trace", binary=binary, argv=list(args), started=time.time()
    )
    return self._track(handle, info)

  async def start_fork(
    self,
    parent_id: int,
    clnum: int,
    *,
    registers: Mapping[str, int] | None = None,
    memory: Mapping[int, bytes] | None = None,
  ) -> RunInfo:
    """Fork trace ``parent_id`` at ``clnum`` with edits; the reads after the fork use the pipe.

    Raises:
      RunLimitError: ``max_runs`` runs are running.
      qira.core.tracers.qemu_plugin.ForkError: The parent cannot be forked there.
    """
    self._check_limit()
    handle = await self.backend.start_fork(
      parent_id, clnum, registers=registers or {}, memory=memory or {}
    )
    info = RunInfo(
      run_id=handle.run_id,
      kind="fork",
      binary="",
      parent_id=parent_id,
      clnum=clnum,
      started=time.time(),
    )
    return self._track(handle, info)

  def _check_limit(self) -> None:
    """Raise :class:`RunLimitError` when ``max_runs`` runs are running."""
    running = sum(1 for r in self._runs.values() if not r.done.is_set())
    if running >= self.settings.max_runs:
      raise RunLimitError(
        "%d runs are running (QIRA_MAX_RUNS=%d)" % (running, self.settings.max_runs)
      )

  def _track(self, handle: _Handle, info: RunInfo) -> RunInfo:
    """Register a started run and start pumping its output."""
    run = _Run(handle, info, self.backlog)
    self._runs[info.run_id] = run
    run.task = asyncio.create_task(self._pump(run), name="qira-run-%d" % info.run_id)
    logger.info("run %d started (%s)", info.run_id, info.kind)
    for callback in self._listeners:
      try:
        callback(info.model_copy())
      except Exception:  # a listener must not stop the run
        logger.exception("run listener failed for run %d", info.run_id)
    return info.model_copy()

  async def _pump(self, run: _Run) -> None:
    """Fan the run's output out until EOF, then finish the trace and mark the run done."""
    try:
      out = run.handle.stdout
      if out is not None:
        while chunk := await out.read(_CHUNK):
          run.publish(chunk)
      result = await run.handle.wait()
      run.info.returncode = result.returncode
      run.info.forks = list(result.forks)
      if not run.info.binary:
        run.info.binary = result.meta.binary_path
      run.info.state = RunState.KILLED if run.killed else RunState.EXITED
    except asyncio.CancelledError:
      run.info.state = RunState.KILLED
      raise
    except Exception as e:  # finishing a trace must not take the manager down
      logger.exception("run %d failed", run.info.run_id)
      run.info.state = RunState.FAILED
      run.info.error = "%s: %s" % (type(e).__name__, e)
      run.info.returncode = run.handle.returncode
    finally:
      run.info.ended = time.time()
      run.stdin_open = False
      run.done.set()
      run.publish(None)
      logger.info("run %d %s (code %s)", run.info.run_id, run.info.state.value, run.info.returncode)

  # ---- queries -------------------------------------------------------
  def _get(self, run_id: int) -> _Run:
    """The live record of ``run_id``.

    Raises:
      UnknownRunError: This manager did not start it.
    """
    try:
      return self._runs[run_id]
    except KeyError:
      raise UnknownRunError("no run %d" % run_id) from None

  def runs(self) -> list[RunInfo]:
    """Every run this manager started, oldest first."""
    return [r.info.model_copy() for r in self._runs.values()]

  def get(self, run_id: int) -> RunInfo:
    """A snapshot of run ``run_id`` (raises :class:`UnknownRunError`)."""
    return self._get(run_id).info.model_copy()

  def running(self) -> list[int]:
    """The ids of the runs that have not ended."""
    return [rid for rid, r in self._runs.items() if not r.done.is_set()]

  # ---- talking to a run ----------------------------------------------
  async def write(self, run_id: int, data: bytes) -> None:
    """Send ``data`` to the program's stdin.

    Raises:
      UnknownRunError: No such run.
      RunNotRunningError: The run ended or its stdin was closed.
    """
    run = self._get(run_id)
    stdin = run.handle.stdin
    if not run.stdin_open or stdin is None:
      raise RunNotRunningError("run %d takes no more input" % run_id)
    try:
      stdin.write(data)
      await stdin.drain()
    except (BrokenPipeError, ConnectionResetError) as e:
      run.stdin_open = False
      raise RunNotRunningError("run %d takes no more input" % run_id) from e

  async def close_stdin(self, run_id: int) -> None:
    """Close the program's stdin: its next read gets EOF. Closing twice is harmless."""
    run = self._get(run_id)
    stdin = run.handle.stdin
    if not run.stdin_open or stdin is None:
      return
    run.stdin_open = False
    stdin.close()
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
      await stdin.wait_closed()

  def subscribe(self, run_id: int, *, backlog: bool = True) -> Subscription:
    """Follow the run's output: the backlog first (unless ``backlog=False``), then live chunks.

    The subscription ends when the run has ended (the program exited and its trace is
    finished), so :meth:`get` then reports the exit status.
    """
    return Subscription(self._get(run_id), backlog)

  async def wait(self, run_id: int) -> RunInfo:
    """Wait until run ``run_id`` has ended and its trace is finished."""
    run = self._get(run_id)
    await run.done.wait()
    return run.info.model_copy()

  async def kill(self, run_id: int, timeout: float = 10.0) -> RunInfo:
    """Stop run ``run_id`` and wait for its trace to be finished (what was traced is kept).

    Sends SIGTERM, so the plugin still finalises the log; SIGKILL after ``timeout`` seconds.
    """
    run = self._get(run_id)
    await self._stop([run], timeout)
    return run.info.model_copy()

  async def shutdown(self, timeout: float = 10.0) -> None:
    """Stop every running run (as :meth:`kill`) and wait for their traces."""
    await self._stop([r for r in self._runs.values() if not r.done.is_set()], timeout)

  async def _stop(self, runs: list[_Run], timeout: float) -> None:
    """SIGTERM ``runs``, SIGKILL the ones still alive after ``timeout``, and wait for them."""
    live = [r for r in runs if not r.done.is_set()]
    for run in live:
      run.killed = True
      run.handle.terminate()
    tasks = [r.task for r in live if r.task is not None]
    if not tasks:
      return
    _, pending = await asyncio.wait(tasks, timeout=timeout)
    for run in live:
      if run.task in pending:
        run.handle.kill()
    if pending:
      await asyncio.wait(pending, timeout=timeout)
    for task in pending:
      if not task.done():
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


__all__ = [
  "Backend",
  "RunError",
  "RunInfo",
  "RunLimitError",
  "RunManager",
  "RunNotRunningError",
  "RunState",
  "Subscription",
  "UnknownRunError",
]
