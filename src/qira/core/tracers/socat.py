"""Network services for ``--server`` runs: the asyncio successor of the legacy ``qira_socat`` (Task 22).

:class:`SocatServer` listens on two TCP ports:

* the **socat port** (``Settings.socat_port``): every connection starts a new traced run of the
  configured binary, with the program's stdin, stdout and stderr on the socket (the legacy
  ``--server`` loop mode, where a CTF-style service is traced once per client);
* the **fork port** (``Settings.fork_port``, the socat port + 1): every connection takes the
  oldest fork from the :class:`ForkQueue` (``parent, clnum`` and register/memory edits, queued
  with :meth:`SocatServer.queue_fork`) and runs it with its post-fork input and output on the
  socket. A connection with no fork queued is told so and closed.

Runs go through a :class:`~qira.core.runs.RunManager`, so they count against ``max_runs`` and
other listeners (the WebSocket, Task 20) can follow their output too. When the client closes its
side of the connection the program's stdin is closed, so its next read gets EOF; when the
program exits the connection is closed.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from qira.core.runs import RunError, RunInfo, RunManager

logger = logging.getLogger(__name__)

_CHUNK = 4096


@dataclass(frozen=True)
class ForkRequest:
    """A fork waiting for a client on the fork port.

    Attributes:
        parent_id: The trace to fork.
        clnum: Where to fork it.
        registers: Register edits by name (``{"RDI": 42}``).
        memory: Memory edits (``{address: bytes}``).
    """

    parent_id: int
    clnum: int
    registers: Mapping[str, int] = field(default_factory=dict)
    memory: Mapping[int, bytes] = field(default_factory=dict)


class ForkQueue:
    """Forks waiting for a connection on the fork port, oldest first."""

    def __init__(self) -> None:
        self._items: deque[ForkRequest] = deque()

    def put(self, request: ForkRequest) -> int:
        """Queue ``request``; returns how many forks are now waiting."""
        self._items.append(request)
        return len(self._items)

    def pop(self) -> ForkRequest | None:
        """The oldest waiting fork, removed from the queue, or ``None``."""
        return self._items.popleft() if self._items else None

    def pending(self) -> list[ForkRequest]:
        """The waiting forks, oldest first (the queue is unchanged)."""
        return list(self._items)

    def __len__(self) -> int:
        return len(self._items)


#: called with each run a connection started (the CLI prints the run id)
RunCallback = Callable[[RunInfo, str], None]


class SocatServer:
    """The socat and fork TCP ports of a ``--server`` run.

    Args:
        manager: Starts and tracks the runs.
        binary: The program traced for each connection to the socat port.
        args: Its arguments.
        host: The address to listen on (default ``manager.settings.host``).
        port: The socat port (default ``Settings.socat_port``; ``0`` picks a free port).
        fork_port: The fork port (default ``Settings.fork_port``; ``0`` picks a free port,
            ``None`` with ``port=0`` too).
        env_extra: Variables added to each traced program's minimal environment.
        on_run: Called with each run a connection started and the client's address.
        run_options: More options for each traced run (``gate`` for ``--gate-trace``).
    """

    def __init__(
        self,
        manager: RunManager,
        binary: str,
        args: Sequence[str] = (),
        *,
        host: str | None = None,
        port: int | None = None,
        fork_port: int | None = None,
        env_extra: Mapping[str, str] | None = None,
        on_run: RunCallback | None = None,
        run_options: Mapping[str, Any] | None = None,
    ):
        settings = manager.settings
        self.manager = manager
        self.binary = binary
        self.args = list(args)
        self.host = host or settings.bind_host
        self.port = settings.socat_port if port is None else port
        if fork_port is None:
            fork_port = 0 if self.port == 0 else self.port + 1
        self.fork_port = fork_port
        self.env_extra = dict(env_extra or {})
        self.run_options = dict(run_options or {})
        self.on_run = on_run
        self.forks = ForkQueue()
        self._servers: list[asyncio.Server] = []
        self._sessions: set[asyncio.Task[None]] = set()

    # ---- lifecycle -----------------------------------------------------
    async def start(self) -> None:
        """Listen on both ports (:attr:`port` and :attr:`fork_port` then hold the bound ports)."""
        trace_srv = await asyncio.start_server(self._on_trace_client, self.host, self.port)
        fork_srv = await asyncio.start_server(self._on_fork_client, self.host, self.fork_port)
        self._servers = [trace_srv, fork_srv]
        self.port = trace_srv.sockets[0].getsockname()[1]
        self.fork_port = fork_srv.sockets[0].getsockname()[1]
        logger.info("socat server on %s:%d (forks on %d)", self.host, self.port, self.fork_port)

    async def close(self) -> None:
        """Stop listening and end the open sessions (their runs are left to the manager)."""
        for srv in self._servers:
            srv.close()
        for task in list(self._sessions):
            task.cancel()
        await asyncio.gather(*self._sessions, return_exceptions=True)
        for srv in self._servers:
            await srv.wait_closed()
        self._servers = []

    async def __aenter__(self) -> SocatServer:
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def serve_forever(self) -> None:
        """Serve until cancelled (Ctrl-C in the CLI)."""
        if not self._servers:
            await self.start()
        await asyncio.gather(*(srv.serve_forever() for srv in self._servers))

    def queue_fork(
        self,
        parent_id: int,
        clnum: int,
        *,
        registers: Mapping[str, int] | None = None,
        memory: Mapping[int, bytes] | None = None,
    ) -> int:
        """Queue a fork for the next client on the fork port; returns the queue length."""
        return self.forks.put(ForkRequest(parent_id, clnum, dict(registers or {}), dict(memory or {})))

    # ---- connections ---------------------------------------------------
    async def _on_trace_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """A client on the socat port: a new traced run of the binary."""
        await self._session(
            reader,
            writer,
            lambda: self.manager.start(
                self.binary, self.args, env_extra=self.env_extra, **self.run_options
            ),
        )

    async def _on_fork_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """A client on the fork port: the oldest queued fork, or a notice that there is none."""
        req = self.forks.pop()
        if req is None:
            await _refuse(writer, "no fork queued")
            return
        await self._session(
            reader,
            writer,
            lambda: self.manager.start_fork(
                req.parent_id, req.clnum, registers=req.registers, memory=req.memory
            ),
        )

    async def _session(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        start: Callable[[], object],
    ) -> None:
        """Start a run and bridge it to the connection until the program exits."""
        task = asyncio.current_task()
        if task is not None:
            self._sessions.add(task)
        peer = _peer(writer)
        try:
            try:
                run: RunInfo = await start()  # type: ignore[misc]
            except (RunError, ValueError, OSError) as e:  # ForkError is a ValueError
                logger.warning("%s: could not start a run: %s", peer, e)
                await _refuse(writer, str(e))
                return
            if self.on_run is not None:
                self.on_run(run, peer)
            await self._bridge(run.run_id, reader, writer)
        finally:
            if task is not None:
                self._sessions.discard(task)

    async def _bridge(
        self, run_id: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Copy socket → stdin and stdout → socket until the run ends; then close the socket."""
        manager = self.manager

        async def to_program() -> None:
            """Copy the client's bytes to the program's stdin; close it at the client's EOF."""
            try:
                while data := await reader.read(_CHUNK):
                    await manager.write(run_id, data)
            except (RunError, ConnectionError):
                pass
            finally:
                # the client closed its side (or the run ended): the program's next read is EOF
                with contextlib.suppress(RunError):
                    await manager.close_stdin(run_id)

        feeder = asyncio.create_task(to_program())
        try:
            async with manager.subscribe(run_id) as output:
                async for chunk in output:
                    writer.write(chunk)
                    try:
                        await writer.drain()
                    except ConnectionError:
                        break  # the client is gone; the run goes on without a reader
        finally:
            feeder.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await feeder
            await _close(writer)


def _peer(writer: asyncio.StreamWriter) -> str:
    """The client's ``host:port``, for log lines."""
    info = writer.get_extra_info("peername")
    if isinstance(info, tuple) and len(info) >= 2:
        return "%s:%s" % (info[0], info[1])
    return str(info)


async def _refuse(writer: asyncio.StreamWriter, reason: str) -> None:
    """Tell the client why there is no run, and close the connection."""
    with contextlib.suppress(ConnectionError):
        writer.write(("qira: %s\n" % reason).encode())
        await writer.drain()
    await _close(writer)


async def _close(writer: asyncio.StreamWriter) -> None:
    """Close a connection, ignoring a client that is already gone."""
    writer.close()
    with contextlib.suppress(ConnectionError, OSError):
        await writer.wait_closed()


__all__ = ["ForkQueue", "ForkRequest", "SocatServer"]
