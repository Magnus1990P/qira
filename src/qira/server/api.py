"""The ``/api/v1`` read endpoints (Task 19): program, traces and the per-trace queries.

Each endpoint is a thin call into :mod:`qira.server.services`. They are synchronous functions, so
FastAPI runs them in its thread pool and a slow qiradb query does not block the event loop. An
unknown trace is a 404, a bad parameter a 422 (FastAPI's validation or a ``ValueError`` from a
service).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from qira.server import schemas as s
from qira.server import services
from qira.server.state import ServerState

router = APIRouter()

Fork = Annotated[int, "the trace id"]
Clnum = Annotated[int, Query(ge=0, description="the change number")]
Tid = Annotated[int | None, Query(description="only this thread (multithreaded traces)")]
Address = Annotated[s.HexParam, Query(description="an address, 0x hex or decimal")]


def get_state(request: Request) -> ServerState:
  """The server's state (set by the app's lifespan)."""
  return request.app.state.qira


State = Annotated[ServerState, Depends(get_state)]

_404: dict[int | str, dict[str, Any]] = {
  404: {"model": s.ErrorOut, "description": "no such trace (or no program)"}
}


@router.get("/health", response_model=s.Health, tags=["server"])
def health() -> s.Health:
  """The server is up (the Docker healthcheck)."""
  return services.health()


@router.get("/program", response_model=s.ProgramOut, responses=_404, tags=["program"])
def program(state: State) -> s.ProgramOut:
  """The binary the traces were recorded from."""
  return services.program(state)


@router.get("/arch", response_model=s.ArchOut, responses=_404, tags=["program"])
def arch(state: State) -> s.ArchOut:
  """The program's register layout."""
  return services.arch(state)


@router.get("/pmaps", response_model=list[s.PageOut], tags=["program"])
def pmaps(state: State) -> list[s.PageOut]:
  """The pages the traces touched and their kind."""
  return services.pmaps(state)


@router.get("/traces", response_model=list[s.TraceSummary], tags=["traces"])
def traces(state: State) -> list[s.TraceSummary]:
  """Every trace with its fork parent, clnum range and thread count."""
  return services.traces(state)


@router.get("/traces/{fork}", response_model=s.TraceDetail, responses=_404, tags=["traces"])
def trace(state: State, fork: Fork) -> s.TraceDetail:
  """One trace and how it was recorded (never its environment)."""
  return services.trace_detail(state, fork)


@router.get(
  "/traces/{fork}/registers", response_model=list[s.RegisterOut], responses=_404, tags=["trace"]
)
def registers(state: State, fork: Fork, clnum: Clnum, tid: Tid = None) -> list[s.RegisterOut]:
  """The registers at ``clnum``."""
  return services.registers(state, fork, clnum, tid)


@router.get("/traces/{fork}/memory", response_model=s.MemoryOut, responses=_404, tags=["trace"])
def memory(
  state: State,
  fork: Fork,
  clnum: Clnum,
  address: Address,
  length: Annotated[int, Query(ge=1, le=services.MAX_MEMORY)] = 256,
) -> s.MemoryOut:
  """``length`` bytes at ``address`` as of ``clnum``."""
  return services.memory(state, fork, clnum, address, length)


@router.get(
  "/traces/{fork}/instructions",
  response_model=list[s.InstructionOut],
  responses=_404,
  tags=["trace"],
)
def instructions(
  state: State,
  fork: Fork,
  clnum: Clnum,
  before: Annotated[int, Query(ge=0, le=1000)] = 5,
  after: Annotated[int, Query(ge=0, le=1000)] = 20,
  tid: Tid = None,
) -> list[s.InstructionOut]:
  """The instructions around ``clnum``: ``before`` earlier ones and ``after`` from it on."""
  return services.instructions(state, fork, clnum, before, after, tid)


@router.get(
  "/traces/{fork}/clnums", response_model=list[s.ChangeOut], responses=_404, tags=["trace"]
)
def clnums(
  state: State,
  fork: Fork,
  clnum: Clnum,
  types: Annotated[
    str, Query(pattern="^[ILSRWs]+$", description="record types, e.g. LS")
  ] = "ILSRWs",
  limit: Annotated[int, Query(ge=1, le=10000)] = 100,
  tid: Tid = None,
) -> list[s.ChangeOut]:
  """The records of ``clnum`` of the given types (the legacy ``getclnum``)."""
  return services.changes_at(state, fork, clnum, types, limit, tid)


@router.get("/traces/{fork}/changes", response_model=s.ChangesOut, responses=_404, tags=["trace"])
def changes(
  state: State,
  fork: Fork,
  address: Address,
  type: Annotated[s.ChangeType, Query(description="the record type")],
  start: Annotated[int, Query(ge=0)] = 0,
  end: Annotated[int | None, Query(ge=0, description="stop before this clnum")] = None,
  cscale: Annotated[int, Query(ge=0, description="clnums per kept entry when thinning")] = 0,
  clnum: Annotated[
    int | None, Query(ge=0, description="always keep the clnums around this")
  ] = None,
  tid: Tid = None,
) -> s.ChangesOut:
  """When ``address`` had a ``type`` record (the legacy ``getchanges``)."""
  return services.changes(state, fork, address, type, start, end, cscale, clnum, tid)


@router.get(
  "/traces/{fork}/strace", response_model=list[s.SyscallOut], responses=_404, tags=["trace"]
)
def strace(state: State, fork: Fork) -> list[s.SyscallOut]:
  """The trace's syscalls."""
  return services.strace(state, fork)


@router.get("/traces/{fork}/timeline", response_model=s.TimelineOut, responses=_404, tags=["trace"])
def timeline(state: State, fork: Fork) -> s.TimelineOut:
  """The call-depth timeline picture."""
  return services.timeline(state, fork)


@router.get(
  "/traces/{fork}/threads", response_model=list[s.ThreadOut], responses=_404, tags=["trace"]
)
def threads(state: State, fork: Fork) -> list[s.ThreadOut]:
  """The trace's threads (one for a single-threaded program)."""
  return services.threads(state, fork)
