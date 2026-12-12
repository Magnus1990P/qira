"""Live data over the WebSocket ``/api/v1/ws`` (Task 20).

Every message is an envelope ``{"type": ..., "payload": {...}}``, validated as a pydantic
discriminated union on ``type`` in both directions (:data:`ClientMessage`, :data:`ServerMessage`).

Client → server:

* ``subscribe {forks}`` / ``unsubscribe {forks}``: follow traces (``forks: null`` means every
  trace). A subscription is answered at once with a ``trace.updated`` per trace.
* ``run.stdin {run_id, data, eof}``: type into a run (``eof`` closes its stdin afterwards).

Server → client. These go to every client: ``trace.added``, ``trace.removed``, ``pmaps.updated``,
``run.started``, ``run.stdout``, ``run.exited`` and ``error``. These go to the clients subscribed
to the fork: ``trace.updated``, ``strace.append``, ``timeline.updated``, ``analysis.ready``,
``thread.spawned`` and ``thread.exited``.

The trace events come from the :class:`~qira.server.watcher.TraceWatcher`, the run events from
the :class:`~qira.core.runs.RunManager` through :meth:`Hub.follow_run`. Point lookups
(registers, memory, instructions) stay on REST.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from qira.core.runs import RunError, RunInfo, RunManager
from qira.server import schemas as s

logger = logging.getLogger(__name__)


class _Msg(BaseModel):
  """Base of the envelopes and payloads: unknown fields are an error."""

  model_config = ConfigDict(extra="forbid")


# ---- client -> server --------------------------------------------------------
class ForksPayload(_Msg):
  """Which traces: a list of fork ids, or ``None`` for every trace."""

  forks: list[int] | None = None


class Subscribe(_Msg):
  """Follow traces."""

  type: Literal["subscribe"]
  payload: ForksPayload = ForksPayload()


class Unsubscribe(_Msg):
  """Stop following traces (``forks: null``: all of them)."""

  type: Literal["unsubscribe"]
  payload: ForksPayload = ForksPayload()


class RunStdinPayload(_Msg):
  """Text for a run's stdin (UTF-8); ``eof`` closes the stdin after it."""

  run_id: int
  data: str = ""
  eof: bool = False


class RunStdin(_Msg):
  """Type into a run."""

  type: Literal["run.stdin"]
  payload: RunStdinPayload


ClientMessage = Annotated[Subscribe | Unsubscribe | RunStdin, Field(discriminator="type")]
"""A message a client may send."""

client_message = TypeAdapter(ClientMessage)


# ---- server -> client --------------------------------------------------------
class TraceRange(_Msg):
  """A trace's clnum range."""

  fork: int
  minclnum: int
  maxclnum: int


class TraceAdded(_Msg):
  """A new trace appeared in the trace directory."""

  type: Literal["trace.added"] = "trace.added"
  payload: s.TraceSummary


class ForkPayload(_Msg):
  """Just a fork id."""

  fork: int


class TraceRemoved(_Msg):
  """A trace was deleted."""

  type: Literal["trace.removed"] = "trace.removed"
  payload: ForkPayload


class TraceUpdated(_Msg):
  """A trace grew (or a subscription's snapshot)."""

  type: Literal["trace.updated"] = "trace.updated"
  payload: TraceRange


class TimelineUpdated(_Msg):
  """A trace's call-depth picture changed."""

  type: Literal["timeline.updated"] = "timeline.updated"
  payload: s.TimelineOut


class StracePayload(_Msg):
  """New syscalls of a trace."""

  fork: int
  entries: list[s.SyscallOut]


class StraceAppend(_Msg):
  """Syscalls added to a trace since the last message."""

  type: Literal["strace.append"] = "strace.append"
  payload: StracePayload


class PmapsPayload(_Msg):
  """The pages the traces touched."""

  pages: list[s.PageOut]


class PmapsUpdated(_Msg):
  """The merged page map changed."""

  type: Literal["pmaps.updated"] = "pmaps.updated"
  payload: PmapsPayload


class ThreadPayload(_Msg):
  """A thread of a trace."""

  fork: int
  thread: s.ThreadOut


class ThreadSpawned(_Msg):
  """A thread appeared in a trace."""

  type: Literal["thread.spawned"] = "thread.spawned"
  payload: ThreadPayload


class ThreadExited(_Msg):
  """A thread of a trace exited."""

  type: Literal["thread.exited"] = "thread.exited"
  payload: ThreadPayload


class AnalysisReady(_Msg):
  """A trace's analysis (depth map, timeline) is up to date; instructions carry depths."""

  type: Literal["analysis.ready"] = "analysis.ready"
  payload: ForkPayload


class RunStarted(_Msg):
  """A run started (over REST, the socat port or the fork port)."""

  type: Literal["run.started"] = "run.started"
  payload: s.RunOut


class RunStdoutPayload(_Msg):
  """Output of a run: ``data`` as text (invalid UTF-8 replaced), ``raw`` the exact bytes (base64)."""

  run_id: int
  data: str
  raw: str


class RunStdout(_Msg):
  """A chunk of a run's stdout/stderr."""

  type: Literal["run.stdout"] = "run.stdout"
  payload: RunStdoutPayload


class RunExitedPayload(_Msg):
  """How a run ended."""

  run_id: int
  code: int | None
  state: str


class RunExited(_Msg):
  """A run ended and its trace is finished."""

  type: Literal["run.exited"] = "run.exited"
  payload: RunExitedPayload


class ErrorPayload(_Msg):
  """What went wrong with a client message."""

  message: str


class ErrorMessage(_Msg):
  """A client message was rejected."""

  type: Literal["error"] = "error"
  payload: ErrorPayload


ServerMessage = Annotated[
  TraceAdded
  | TraceRemoved
  | TraceUpdated
  | TimelineUpdated
  | StraceAppend
  | PmapsUpdated
  | ThreadSpawned
  | ThreadExited
  | AnalysisReady
  | RunStarted
  | RunStdout
  | RunExited
  | ErrorMessage,
  Field(discriminator="type"),
]
"""A message the server sends."""

server_message = TypeAdapter(ServerMessage)

#: the trace events only a fork's subscribers receive
FORK_EVENTS = frozenset(
  {
    "trace.updated",
    "strace.append",
    "timeline.updated",
    "analysis.ready",
    "thread.spawned",
    "thread.exited",
  }
)


# ---- the hub -------------------------------------------------------------------
class Client:
  """One WebSocket connection: what it follows and its outgoing queue."""

  def __init__(self) -> None:
    self.queue: asyncio.Queue[str] = asyncio.Queue()
    self.forks: set[int] = set()
    self.all_forks = False

  def follows(self, fork: int) -> bool:
    """Whether this client subscribed to ``fork``."""
    return self.all_forks or fork in self.forks

  def subscribe(self, forks: list[int] | None) -> None:
    """Follow ``forks`` (``None``: every trace)."""
    if forks is None:
      self.all_forks = True
    else:
      self.forks.update(forks)

  def unsubscribe(self, forks: list[int] | None) -> None:
    """Stop following ``forks`` (``None``: all)."""
    if forks is None:
      self.all_forks = False
      self.forks.clear()
    else:
      self.forks.difference_update(forks)

  def send(self, message: BaseModel) -> None:
    """Queue ``message`` for this client."""
    self.queue.put_nowait(message.model_dump_json())


class Hub:
  """Fans server messages out to the connected clients, and follows every run's output."""

  def __init__(self, manager: RunManager | None = None) -> None:
    self.clients: set[Client] = set()
    self.manager = manager
    self._tasks: set[asyncio.Task[None]] = set()
    self._listeners: list[Callable[[BaseModel], None]] = []
    if manager is not None:
      manager.add_listener(self.follow_run)

  def connect(self) -> Client:
    """Register a new connection."""
    client = Client()
    self.clients.add(client)
    return client

  def disconnect(self, client: Client) -> None:
    """Forget a connection."""
    self.clients.discard(client)

  def add_listener(self, callback: Callable[[BaseModel], None]) -> None:
    """Also call ``callback`` with every published message (the Socket.IO adapter, Task 21)."""
    self._listeners.append(callback)

  def publish(self, message: BaseModel) -> None:
    """Send ``message`` to every client that should get it (see :data:`FORK_EVENTS`)."""
    for callback in self._listeners:
      try:
        callback(message)
      except Exception:  # a listener must not stop the others
        logger.exception("hub listener failed on %s", getattr(message, "type", message))
    kind = getattr(message, "type", "")
    fork = getattr(getattr(message, "payload", None), "fork", None)
    for client in list(self.clients):
      if kind in FORK_EVENTS and fork is not None and not client.follows(fork):
        continue
      client.send(message)

  def follow_run(self, info: RunInfo) -> None:
    """Publish ``run.started``, then the run's output and its end (a RunManager listener)."""
    assert self.manager is not None
    self.publish(RunStarted(payload=s.RunOut(**info.model_dump())))
    output = self.manager.subscribe(info.run_id)  # now, so no output is missed
    task = asyncio.create_task(self._pump(info.run_id, output))
    self._tasks.add(task)
    task.add_done_callback(self._tasks.discard)

  async def _pump(self, run_id: int, output) -> None:  # type: ignore[no-untyped-def]
    """Forward one run's output as ``run.stdout``, then ``run.exited``."""
    assert self.manager is not None
    async with output:
      async for chunk in output:
        self.publish(
          RunStdout(
            payload=RunStdoutPayload(
              run_id=run_id,
              data=chunk.decode("utf-8", errors="replace"),
              raw=base64.b64encode(chunk).decode("ascii"),
            )
          )
        )
    info = self.manager.get(run_id)
    self.publish(
      RunExited(
        payload=RunExitedPayload(run_id=run_id, code=info.returncode, state=info.state.value)
      )
    )

  async def close(self) -> None:
    """Stop following runs."""
    for task in list(self._tasks):
      task.cancel()
    await asyncio.gather(*self._tasks, return_exceptions=True)


# ---- the endpoint ----------------------------------------------------------------
router = APIRouter()


@router.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
  """The live-data WebSocket (see the module docstring for the messages)."""
  from qira.server import services
  from qira.server.state import ServerState

  hub: Hub = ws.app.state.hub
  state: ServerState = ws.app.state.qira
  manager: RunManager = ws.app.state.runs
  await ws.accept()
  client = hub.connect()

  async def sender() -> None:
    """Send the client's queued messages, in order."""
    while True:
      await ws.send_text(await client.queue.get())

  out = asyncio.create_task(sender())
  try:
    while True:
      text = await ws.receive_text()
      try:
        msg = client_message.validate_json(text)
      except ValidationError as e:
        client.send(ErrorMessage(payload=ErrorPayload(message=_first_error(e))))
        continue
      if isinstance(msg, Subscribe):
        client.subscribe(msg.payload.forks)
        forks = msg.payload.forks if msg.payload.forks is not None else state.forks()
        for fork in forks:
          try:
            summary = await asyncio.to_thread(services.trace_summary, state, fork)
          except LookupError:
            continue
          client.send(
            TraceUpdated(
              payload=TraceRange(fork=fork, minclnum=summary.minclnum, maxclnum=summary.maxclnum)
            )
          )
      elif isinstance(msg, Unsubscribe):
        client.unsubscribe(msg.payload.forks)
      elif isinstance(msg, RunStdin):
        try:
          if msg.payload.data:
            await manager.write(msg.payload.run_id, msg.payload.data.encode())
          if msg.payload.eof:
            await manager.close_stdin(msg.payload.run_id)
        except RunError as e:
          client.send(ErrorMessage(payload=ErrorPayload(message=str(e).strip("'\""))))
  except WebSocketDisconnect:
    pass
  finally:
    hub.disconnect(client)
    out.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
      await out


def _first_error(error: ValidationError) -> str:
  """A one-line reason for a rejected client message."""
  err = error.errors(include_url=False)[0]
  where = ".".join(str(p) for p in err["loc"])
  return "bad message: %s%s" % (where + ": " if where else "", err["msg"])
