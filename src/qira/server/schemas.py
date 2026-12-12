"""Request and response models of the REST API (``/api/v1``).

Addresses and other 64-bit values travel as hex strings (``"0x400536"``): JSON numbers in a
browser are doubles and lose precision past 2**53. :data:`Hex` reads ``"0x…"``, decimal strings
and integers, and writes ``"0x…"``.

No model has an ``env`` field: a trace's environment stays on disk (assumption A10).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, PlainSerializer, WithJsonSchema


def parse_int(value: object) -> object:
  """Accept ``"0x1f"``, ``"31"`` and ``31``; leave other values for pydantic to reject."""
  if isinstance(value, str):
    try:
      return int(value.strip(), 0)
    except ValueError:
      return value
  return value


def _hex(value: int) -> str:
  """``0x``-prefixed lower-case hex (``-0xc`` for negative values)."""
  return hex(value)


Hex = Annotated[
  int,
  BeforeValidator(parse_int),
  PlainSerializer(_hex, return_type=str, when_used="json"),
  WithJsonSchema({"type": "string", "pattern": "^-?0x[0-9a-f]+$", "examples": ["0x400536"]}),
]
"""An integer written as a hex string in JSON; also read from decimal or ``0x`` strings."""

HexParam = Annotated[
  int,
  BeforeValidator(parse_int),
  WithJsonSchema({"type": "string", "examples": ["0x400536"]}),
]
"""An integer query parameter given as ``0x…`` hex or decimal."""

ChangeType = Literal["I", "L", "S", "R", "W", "s"]
"""A change-log record type: instruction, load, store, register read/write, syscall."""


class _Out(BaseModel):
  """Base of the response models: unknown fields are an error, so nothing leaks by accident."""

  model_config = ConfigDict(extra="forbid")


class Health(_Out):
  """``GET /health``."""

  status: Literal["ok"] = "ok"
  version: str


class ProgramOut(_Out):
  """``GET /program``: the binary the traces were recorded from."""

  path: str
  sha1: str
  arch: str
  os: str
  format: str
  static: bool
  """Whether static analysis (functions, names) has been run (``QIRA_WITH_STATIC``)."""


class ArchOut(_Out):
  """``GET /arch``: the register layout (the legacy ``arch`` push)."""

  name: str
  register_names: list[str | None]
  register_size: int
  big_endian: bool


class TraceSummary(_Out):
  """One entry of ``GET /traces``.

  Attributes:
    fork: The trace id.
    parent: The trace it was forked from (a guest ``fork()`` or a fork-at-clnum), or ``None``.
    start_clnum: Where a fork started (0 otherwise).
    minclnum: The first clnum indexed.
    maxclnum: The last clnum indexed so far (it grows while the trace is live).
    threads: The number of threads.
    finished: Whether the tracer finished the trace (its ``meta.json`` exists).
  """

  fork: int
  parent: int | None
  start_clnum: int
  minclnum: int
  maxclnum: int
  threads: int
  finished: bool


class TraceMetaOut(_Out):
  """How a trace was recorded: ``<id>.meta.json`` **without** the environment."""

  format_version: int
  tracer: str
  arch: str
  binary_path: str
  binary_sha1: str
  parent_id: int
  start_clnum: int
  qemu_version: str | None
  argv: list[str]
  cwd: str | None
  seed: int | None


class TraceDetail(TraceSummary):
  """``GET /traces/{fork}``: the summary plus how it was recorded (``None`` while it is live)."""

  meta: TraceMetaOut | None


class RegisterOut(_Out):
  """One register at a clnum (``GET /traces/{fork}/registers``).

  ``regactions`` says what the *next* instruction (clnum + 1) does with it: ``regread``,
  ``regwrite``, ``regreadwrite`` or ``""``, as the legacy UI colours them.
  """

  name: str
  num: int
  address: int
  value: Hex
  size: int
  regactions: Literal["", "regread", "regwrite", "regreadwrite"]


class MemoryOut(_Out):
  """``GET /traces/{fork}/memory``: bytes as of a clnum, ``None`` where the trace has none."""

  clnum: int
  address: Hex
  length: int
  data: list[int | None]
  big_endian: bool
  ptrsize: int


class InstructionOut(_Out):
  """One executed instruction (``GET /traces/{fork}/instructions``)."""

  clnum: int
  address: Hex
  size: int
  instruction: str
  name: str | None = None
  comment: str | None = None
  depth: int
  slice: bool
  """Whether it is in the backward data slice of the requested clnum."""


class ChangeOut(_Out):
  """One change-log record (``GET /traces/{fork}/clnums``)."""

  clnum: int
  type: str
  address: Hex
  data: Hex
  size: int


class ChangesOut(_Out):
  """``GET /traces/{fork}/changes``: when ``address`` was touched (sampled for long lists)."""

  fork: int
  address: Hex
  type: ChangeType
  clnums: list[int]


class SyscallOut(_Out):
  """One syscall (``GET /traces/{fork}/strace``)."""

  clnum: int
  pid: int
  name: str
  args: list[Hex]
  ret: Hex | None
  text: str


class TimelineOut(_Out):
  """``GET /traces/{fork}/timeline``: the call-depth picture (a PNG data URL, or ``None``)."""

  fork: int
  minclnum: int
  maxclnum: int
  maxdepth: int
  picture: str | None


class ThreadOut(_Out):
  """One thread of a trace (``GET /traces/{fork}/threads``); see ``qira.core.models.ThreadInfo``."""

  tid: int
  parent_tid: int | None
  spawn_clnum: int | None
  start_pc: Hex | None
  first_clnum: int | None
  last_clnum: int | None
  exit_clnum: int | None
  instructions: int
  switches: int
  forked: bool


class PageOut(_Out):
  """One page a trace touched (``GET /pmaps``)."""

  address: Hex
  kind: Literal["instruction", "memory", "romemory"]


class ErrorOut(BaseModel):
  """The body of an error response."""

  detail: str
