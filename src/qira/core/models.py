"""Shared pydantic models for QIRA core (and, from Stage 2, the API).

These are the typed shapes that cross the core/API boundary. The central one is
:class:`TraceMeta`, the ``<id>.meta.json`` sidecar that frees the db wrapper from depending on
``arch.py`` and records how to re-run a trace for a fork; :class:`ThreadInfo` describes one
thread of a trace. The query models (:class:`Change`, :class:`Syscall`, ...) are used as the
API grows.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field


class ArchInfo(BaseModel):
  """The register layout a reader needs, independent of the arch descriptor tables."""

  name: str
  register_names: list[str | None]
  register_size: int
  big_endian: bool

  @property
  def register_count(self) -> int:
    """Number of register slots (padding included)."""
    return len(self.register_names)


class BinaryInfo(BaseModel):
  """What was identified about the traced binary."""

  path: str
  sha1: str
  arch: str
  os: str = "linux"
  format: str = "elf"


class TraceMeta(BaseModel):
  """The ``<id>.meta.json`` sidecar written next to a trace.

  Carries everything a reader needs to open the change log without guessing from the binary:
  the arch/register layout, the binary identity, the fork/replay lineage and how the program
  was run (so a fork can re-run it identically).

  Attributes:
    format_version: 1 for a one-thread trace; 2 (Task 16) when the trace has ``<id>_tidmap``
      and ``<id>_threads.jsonl`` and its log may hold records out of clnum order.
    threads: Whether the tracer wrote the thread sidecars.
    tracer: The backend that wrote the trace (``TracerBackend.name``).
    parent_id: The trace this one was forked from, or ``-1``.
    start_clnum: The clnum a fork started at (0 for a trace that is not a fork).
    argv: The arguments after the binary.
    env: The program's environment (``None`` in a trace recorded without one, which cannot be
      forked).
    cwd: The program's working directory.
    seed: The QEMU ``-seed`` (``AT_RANDOM`` and the guest's PRNG).
    gate: The pc tracing started at (``--gate-trace``), or ``None``.
  """

  # 1: one thread. 2 (Task 16): the trace has ``<id>_tidmap`` / ``<id>_threads.jsonl`` and its
  # log can hold records out of clnum order (a thread's writes after another thread's
  # instruction); readers of version 1 treat the whole trace as one thread.
  format_version: int = 1
  threads: bool = False
  tracer: str
  arch: str
  register_names: list[str | None]
  register_size: int
  big_endian: bool
  binary_path: str
  binary_sha1: str
  parent_id: int = -1
  start_clnum: int = 0
  qemu_version: str | None = None
  os: str = "linux"
  # How the program was run, so a fork-at-clnum child can re-run it identically (Task 15): the
  # arguments after the binary, the guest environment and working directory (they decide the
  # initial stack layout), and the QEMU -seed (AT_RANDOM and the guest's PRNG).
  argv: list[str] = []
  env: dict[str, str] | None = None
  cwd: str | None = None
  seed: int | None = None
  # ``qira run --gate-trace``: the plugin traces nothing until this pc runs (Task 28); a fork
  # must re-run with the same gate so its clnums line up with the parent's
  gate: int | None = None

  @property
  def register_count(self) -> int:
    """Number of register slots (padding included)."""
    return len(self.register_names)

  def save(self, path: str | Path) -> None:
    """Write this metadata to ``path`` as pretty JSON."""
    Path(path).write_text(self.model_dump_json(indent=2) + "\n")

  @classmethod
  def load(cls, path: str | Path) -> TraceMeta:
    """Read metadata from a ``.meta.json`` file."""
    return cls.model_validate_json(Path(path).read_text())


class Change(BaseModel):
  """One change-log record."""

  address: int
  data: int
  clnum: int
  flags: int
  type: str
  size: int


class RegisterSnapshot(BaseModel):
  """Register values at a clnum, keyed by register name."""

  clnum: int
  registers: dict[str, int]


class MemoryBlock(BaseModel):
  """A memory read at a clnum; ``data`` bytes are ``None`` where never written."""

  clnum: int
  address: int
  data: list[int | None]


class Syscall(BaseModel):
  """One syscall from the ``_strace`` / ``_syscalls.jsonl`` sidecar."""

  clnum: int
  pid: int
  name: str
  args: list[int] = Field(default_factory=list)
  ret: int | None = None
  text: str = ""


class PageMap(BaseModel):
  """A mapped page and its kind (``instruction`` / ``memory`` / ``romemory``)."""

  address: int
  kind: str


class Instruction(BaseModel):
  """A disassembled instruction at a clnum."""

  clnum: int
  address: int
  size: int
  text: str = ""


class ThreadInfo(BaseModel):
  """One thread of a trace (Task 16): its lifecycle and when it ran.

  ``spawn_clnum`` is the parent thread's ``clone`` return (0 for the main thread);
  ``first_clnum``/``last_clnum`` span its runs in the ``_tidmap`` (``None`` if it never ran a
  traced instruction); ``exit_clnum`` is when it exited, or when the process ended with it alive.
  ``forked`` marks the single thread of a guest ``fork()`` child trace, whose ``parent_tid`` is
  the forking thread in the parent process.
  """

  tid: int
  parent_tid: int | None = None
  spawn_clnum: int | None = None
  start_pc: int | None = None
  first_clnum: int | None = None
  last_clnum: int | None = None
  exit_clnum: int | None = None
  instructions: int = 0
  switches: int = 0
  forked: bool = False


class TraceInfo(BaseModel):
  """Summary of an opened trace."""

  trace_id: int
  minclnum: int
  maxclnum: int
  arch: ArchInfo


def dumps(model: BaseModel) -> str:
  """Stable JSON for a model (sorted keys), for fixtures and golden comparisons."""
  return json.dumps(model.model_dump(), indent=2, sort_keys=True)
