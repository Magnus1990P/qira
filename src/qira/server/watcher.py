"""Follow the trace directory and push what changed (Task 20; replaces ``mwpoll``/``mwpoller``).

:class:`TraceWatcher` runs as a lifespan task. Every ``interval`` seconds it looks at the trace
directory and each trace in a worker thread (qiradb queries block) and publishes through the
:class:`~qira.server.ws.Hub`:

* ``trace.added`` / ``trace.removed`` when a trace appears or is deleted;
* ``trace.updated`` when a trace's clnum range grew (qiradb's ``did_update()`` or a new
  ``maxclnum``), with the new ``strace.append`` entries and ``thread.spawned`` /
  ``thread.exited`` events;
* once a trace has stopped growing for a poll, or its tracer finished it, the analysis is
  recomputed: ``timeline.updated`` then ``analysis.ready``;
* ``pmaps.updated`` when the merged page map changed.

The legacy server did this from a gevent loop with module globals (``mwpoll``). Here
:meth:`TraceWatcher.poll` is a plain function of the state that returns the messages, so it is
unit-testable without a loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field

from pydantic import BaseModel

from qira.server import schemas as s
from qira.server import services, ws
from qira.server.state import ServerState

logger = logging.getLogger(__name__)

#: seconds between polls (the legacy mwpoller slept 0.2 s)
DEFAULT_INTERVAL = 0.2


@dataclass
class _Seen:
  """What the clients were last told about one trace."""

  maxclnum: int = -1
  minclnum: int = -1
  syscalls: int = 0
  threads: dict[int, bool] = field(default_factory=dict)  # tid -> exited
  finished: bool = False
  dirty: bool = False  # grew since the last analysis


class TraceWatcher:
  """Poll the traces and publish their changes to the hub.

  Args:
    state: The server's traces.
    hub: Where the messages go.
    interval: Seconds between polls.
  """

  def __init__(self, state: ServerState, hub: ws.Hub, interval: float = DEFAULT_INTERVAL):
    self.state = state
    self.hub = hub
    self.interval = interval
    self._seen: dict[int, _Seen] = {}
    self._pmaps: list[s.PageOut] | None = None
    self._task: asyncio.Task[None] | None = None

  # ---- lifecycle -----------------------------------------------------
  def start(self) -> None:
    """Start polling on the running event loop."""
    self._task = asyncio.create_task(self._loop(), name="qira-trace-watcher")

  async def stop(self) -> None:
    """Stop polling."""
    if self._task is not None:
      self._task.cancel()
      with contextlib.suppress(asyncio.CancelledError):
        await self._task
      self._task = None

  async def _loop(self) -> None:
    """Poll forever; one failing poll is logged and the next one tries again."""
    while True:
      try:
        for message in await asyncio.to_thread(self.poll):
          self.hub.publish(message)
      except Exception:
        logger.exception("trace watcher poll failed")
      await asyncio.sleep(self.interval)

  # ---- one poll ------------------------------------------------------
  def poll(self) -> list[BaseModel]:
    """Look at every trace once and return the messages for what changed (blocking)."""
    out: list[BaseModel] = []
    forks = set(self.state.forks())
    changed = False
    for fork in sorted(set(self._seen) - forks):
      del self._seen[fork]
      self.state.forget(fork)
      out.append(ws.TraceRemoved(payload=ws.ForkPayload(fork=fork)))
      changed = True  # its pages may be gone from the map
    for fork in sorted(forks):
      try:
        changed |= self._poll_trace(fork, out)
      except LookupError:
        continue  # e.g. a reserved, still empty trace the server cannot open yet
    if changed or self._pmaps is None:
      pages = services.pmaps(self.state)
      if pages != self._pmaps:
        if self._pmaps is not None or pages:
          out.append(ws.PmapsUpdated(payload=ws.PmapsPayload(pages=pages)))
        self._pmaps = pages
    return out

  def _poll_trace(self, fork: int, out: list[BaseModel]) -> bool:
    """Add the messages for one trace to ``out``; return whether it grew."""
    trace = self.state.trace(fork)
    seen = self._seen.get(fork)
    if seen is None:
      seen = self._seen[fork] = _Seen()
      out.append(ws.TraceAdded(payload=services.trace_summary(self.state, fork)))
    updated = trace.db.did_update()
    mn, mx = services.clnum_range(trace)
    grew = updated or mx != seen.maxclnum or mn != seen.minclnum
    finished = self.state.meta(fork) is not None
    if grew and (mx, mn) != (seen.maxclnum, seen.minclnum):
      seen.maxclnum, seen.minclnum = mx, mn
      out.append(ws.TraceUpdated(payload=ws.TraceRange(fork=fork, minclnum=mn, maxclnum=mx)))
      seen.dirty = True
    else:
      grew = False
    if grew or finished != seen.finished:
      self._sidecars(fork, trace, seen, out)
    if seen.dirty and (not grew or finished):
      # stopped growing (or done): bring the depth map and the timeline up to date
      timeline = services.timeline(self.state, fork)
      out.append(ws.TimelineUpdated(payload=timeline))
      out.append(ws.AnalysisReady(payload=ws.ForkPayload(fork=fork)))
      seen.dirty = False
    seen.finished = finished
    return grew

  def _sidecars(self, fork: int, trace, seen: _Seen, out: list[BaseModel]) -> None:  # type: ignore[no-untyped-def]
    """New syscalls and thread starts/exits since the last look."""
    calls = services.strace(self.state, fork)
    if len(calls) > seen.syscalls:
      entries = calls[seen.syscalls :]
      out.append(ws.StraceAppend(payload=ws.StracePayload(fork=fork, entries=entries)))
      seen.syscalls = len(calls)
    for t in services.threads(self.state, fork):
      exited = t.exit_clnum is not None
      if t.tid not in seen.threads:
        out.append(ws.ThreadSpawned(payload=ws.ThreadPayload(fork=fork, thread=t)))
        seen.threads[t.tid] = False
      if exited and not seen.threads[t.tid]:
        out.append(ws.ThreadExited(payload=ws.ThreadPayload(fork=fork, thread=t)))
        seen.threads[t.tid] = True


__all__ = ["DEFAULT_INTERVAL", "TraceWatcher"]
