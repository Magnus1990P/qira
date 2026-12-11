"""The tracer backend interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from qira.core.models import TraceMeta


@dataclass(frozen=True)
class TraceResult:
    """What a completed trace run produced."""

    trace_dir: str
    run_id: int
    meta: TraceMeta
    #: traces of child processes the program forked during the run (guest ``fork()``)
    forks: tuple[int, ...] = ()

    @property
    def log_path(self) -> str:
        """The trace's change log, ``<trace_dir>/<run_id>``."""
        import os

        return os.path.join(self.trace_dir, str(self.run_id))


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
