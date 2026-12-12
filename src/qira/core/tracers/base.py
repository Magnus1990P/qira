"""The tracer backend interface."""

from __future__ import annotations

import asyncio
import signal
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field

from qira.core.models import TraceMeta


@dataclass(frozen=True)
class TraceResult:
    """What a completed trace run produced."""

    trace_dir: str
    run_id: int
    meta: TraceMeta
    #: traces of child processes the program forked during the run (guest ``fork()``)
    forks: tuple[int, ...] = ()
    #: the tracer's exit status (the traced program's, or ``-N`` when killed by signal ``N``);
    #: ``None`` when not known
    returncode: int | None = None

    @property
    def log_path(self) -> str:
        """The trace's change log, ``<trace_dir>/<run_id>``."""
        import os

        return os.path.join(self.trace_dir, str(self.run_id))


@dataclass
class RunHandle:
    """A traced run that has started: its trace id, process and pipes (Task 22).

    Returned by :meth:`QemuPluginBackend.start <qira.core.tracers.qemu_plugin.QemuPluginBackend.start>`
    and ``start_fork``. The trace is complete only after :meth:`wait`, which finishes it
    (``meta.json``, derived ``R`` records, guest-fork children) once the process has exited.

    Attributes:
        run_id: The trace id the run writes (reserved before the process started).
        process: The tracer process (``qemu-<arch>`` running the program).
        finish: Called once with the exit status, in a worker thread, to finish the trace.
    """

    run_id: int
    process: asyncio.subprocess.Process
    finish: Callable[[int | None], TraceResult]
    _result: asyncio.Future[TraceResult] | None = field(default=None, init=False, repr=False)

    @property
    def stdin(self) -> asyncio.StreamWriter | None:
        """The program's stdin, when it was started with a pipe."""
        return self.process.stdin

    @property
    def stdout(self) -> asyncio.StreamReader | None:
        """The program's stdout (and stderr, by default), when it was started with a pipe."""
        return self.process.stdout

    @property
    def returncode(self) -> int | None:
        """The exit status once the process has exited, else ``None``."""
        return self.process.returncode

    async def wait(self) -> TraceResult:
        """Wait for the process to exit, then finish the trace; safe to await more than once."""
        if self._result is None:
            self._result = asyncio.ensure_future(self._wait())
        return await asyncio.shield(self._result)

    async def _wait(self) -> TraceResult:
        """Wait for the exit and run :attr:`finish` off the event loop (capstone work, file I/O)."""
        code = await self.process.wait()
        return await asyncio.to_thread(self.finish, code)

    def terminate(self) -> None:
        """Ask the run to stop (SIGTERM, which QEMU delivers to the program).

        The program dies of the signal and the plugin's exit handler still finalises the log,
        so :meth:`wait` returns a complete trace of what ran.
        """
        self._signal(signal.SIGTERM)

    def kill(self) -> None:
        """Kill the tracer process (SIGKILL): the last records may be lost."""
        self._signal(signal.SIGKILL)

    def _signal(self, sig: int) -> None:
        """Send ``sig`` to the tracer unless it has already exited."""
        if self.process.returncode is None:
            try:
                self.process.send_signal(sig)
            except ProcessLookupError:
                pass


class TracerBackend(ABC):
    """Produce a QIRA change log for a binary.

    Backends are driven by the core and the CLI; they must not depend on the web stack or on
    ``os.fork`` (process control uses subprocess/asyncio). ``fork_at`` is optional: the QEMU
    plugin backend implements it (Task 15); others raise :class:`NotImplementedError`.
    """

    #: short identifier recorded in ``meta.json`` (``tracer`` field)
    name: str = "base"

    @abstractmethod
    def build_command(self, binary: str, args: list[str], run_id: int) -> list[str]:
        """The argv that runs the tracer and writes trace ``run_id``."""

    @abstractmethod
    def trace(self, binary: str, args: list[str] | None = None) -> TraceResult:
        """Run the tracer to completion and return the result (including the written meta)."""

    def fork_at(self, *args: object, **kwargs: object) -> TraceResult:
        """Fork an existing trace at a clnum, with register/memory edits (Task 15)."""
        raise NotImplementedError("%s does not support fork/replay yet" % self.name)
