"""The ``/api/v1`` action endpoints (Task 27): runs, forks, delete, navigate, slice, analysis."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status

from qira.core.runs import RunManager
from qira.core.tracers.socat import SocatServer
from qira.server import actions
from qira.server import schemas as s
from qira.server.api import Clnum, Fork, State

router = APIRouter()


def get_manager(request: Request) -> RunManager:
  """The app's run manager (set by the lifespan)."""
  return request.app.state.runs


def get_socat(request: Request) -> SocatServer | None:
  """The ``--server`` run's socat server, if the app has one."""
  return getattr(request.app.state, "socat", None)


Manager = Annotated[RunManager, Depends(get_manager)]
Socat = Annotated[SocatServer | None, Depends(get_socat)]

_ERR: dict[int | str, dict[str, Any]] = {
  404: {"model": s.ErrorOut, "description": "no such trace or run"},
  409: {"model": s.ErrorOut, "description": "conflicts with a live run"},
  422: {"model": s.ErrorOut, "description": "bad request"},
  429: {"model": s.ErrorOut, "description": "QIRA_MAX_RUNS runs are running"},
}


@router.post(
  "/runs",
  response_model=s.RunOut,
  status_code=status.HTTP_201_CREATED,
  responses=_ERR,
  tags=["runs"],
)
async def start_run(state: State, manager: Manager, req: s.RunRequest) -> s.RunOut:
  """Trace a binary (default: the program); the new trace shows up in ``GET /traces``."""
  return await actions.start_run(state, manager, req)


@router.get("/runs", response_model=list[s.RunOut], tags=["runs"])
def runs(manager: Manager) -> list[s.RunOut]:
  """The runs this server started, oldest first."""
  return [actions.run_out(r) for r in manager.runs()]


@router.get("/runs/{run_id}", response_model=s.RunOut, responses=_ERR, tags=["runs"])
def run(manager: Manager, run_id: int) -> s.RunOut:
  """One run: its state and exit code."""
  return actions.run_out(manager.get(run_id))


@router.post("/runs/{run_id}/kill", response_model=s.RunOut, responses=_ERR, tags=["runs"])
async def kill_run(manager: Manager, run_id: int) -> s.RunOut:
  """Stop a run (SIGTERM, then SIGKILL); what was traced is kept."""
  return actions.run_out(await manager.kill(run_id))


@router.post(
  "/traces/{fork}/fork",
  response_model=s.RunOut | s.ForkQueued,
  status_code=status.HTTP_201_CREATED,
  responses={**_ERR, 202: {"model": s.ForkQueued, "description": "queued for the fork port"}},
  tags=["traces"],
)
async def fork(
  state: State, manager: Manager, socat: Socat, fork: Fork, req: s.ForkRequest, response: Response
) -> s.RunOut | s.ForkQueued:
  """Fork the trace at ``clnum`` with register/memory edits (legacy ``forkat``)."""
  out = await actions.fork(state, manager, socat, fork, req)
  if isinstance(out, s.ForkQueued):
    response.status_code = status.HTTP_202_ACCEPTED
  return out


@router.delete(
  "/traces/{fork}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERR, tags=["traces"]
)
def delete_trace(state: State, manager: Manager, fork: Fork) -> Response:
  """Delete a trace and its sidecars (legacy ``deletefork``)."""
  actions.delete_trace(state, manager, fork)
  return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/traces/{fork}/navigate", response_model=s.ClnumOut, responses=_ERR, tags=["trace"])
def navigate(
  state: State,
  fork: Fork,
  clnum: Clnum,
  direction: Annotated[Literal["back", "forward"], Query()] = "back",
) -> s.ClnumOut:
  """The start (``back``) or end (``forward``) of the call ``clnum`` is in."""
  return actions.navigate(state, fork, clnum, direction)


@router.get("/traces/{fork}/slice", response_model=s.SliceOut, responses=_ERR, tags=["trace"])
def slice_(state: State, fork: Fork, clnum: Clnum) -> s.SliceOut:
  """The backward data slice of ``clnum`` (legacy ``doslice``)."""
  return actions.slice_at(state, fork, clnum)


@router.post(
  "/traces/{fork}/analysis", response_model=s.TimelineOut, responses=_ERR, tags=["trace"]
)
def analysis(state: State, fork: Fork, req: s.AnalysisRequest | None = None) -> s.TimelineOut:
  """Recompute the trace's analysis and return its timeline (legacy ``doanalysis``)."""
  return actions.analyse(state, fork, req.tid if req else None)
