"""The ``/api/v1/static`` endpoints (Task 27): names, tags, views, graphs and edits.

Names and tags need only a program (they come from the binary's symbols, as in the legacy UI); the
views, functions, graphs and edits need static analysis (``QIRA_WITH_STATIC``; 404 otherwise).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Query
from fastapi.responses import PlainTextResponse

from qira.server import schemas as s
from qira.server import static
from qira.server.api import State

router = APIRouter(prefix="/static", tags=["static"])

_ERR: dict[int | str, dict[str, Any]] = {
  404: {"model": s.ErrorOut, "description": "static analysis is off, or nothing there"},
  503: {"model": s.ErrorOut, "description": "Graphviz is not installed"},
}


def _addresses(addrs: str) -> list[int]:
  """``0x400000,0x400010`` (hex or decimal, comma-separated) as integers."""
  try:
    return [int(a, 0) for a in addrs.split(",") if a.strip()]
  except ValueError:
    raise ValueError("addrs must be comma-separated addresses, got %r" % addrs) from None


Addrs = Annotated[str, Query(description="comma-separated addresses (0x hex or decimal)")]


@router.get("/names", response_model=dict[str, str], responses=_ERR)
def names(state: State, addrs: Addrs) -> dict[str, str]:
  """The names of those addresses that have one (legacy ``getnames``)."""
  return static.names(state, _addresses(addrs))


@router.get("/goto", response_model=dict[str, s.Hex], responses=_ERR)
def goto(state: State, name: str) -> dict[str, int]:
  """The address of a name (legacy ``gotoname``)."""
  return {"address": static.goto(state, name)}


@router.get("/tags", response_model=list[s.TagsOut] | list[dict[str, str]], responses=_ERR)
def tags(
  state: State,
  addrs: Addrs,
  all: Annotated[bool, Query(description="every tag as a string (legacy gettagss)")] = False,
) -> list[s.TagsOut] | list[dict[str, str]]:
  """Name, comment and function start per address (legacy ``gettagsa``; ``all`` → ``gettagss``)."""
  if all:
    return static.all_tags(state, _addresses(addrs))
  return static.tags(state, _addresses(addrs))


@router.post("/tags", status_code=204, responses=_ERR)
def set_tags(
  state: State,
  changes: Annotated[dict[str, dict[str, Any]], Body(examples=[{"0x400536": {"name": "main"}}])],
) -> None:
  """Set tags per address: ``{"0x400536": {"name": "main", "comment": "…"}}`` (legacy ``settags``)."""
  static.set_tags(state, {int(a, 0): v for a, v in changes.items()})


@router.get("/view", response_model=s.StaticViewOut, responses=_ERR)
def view(
  state: State,
  address: Annotated[s.HexParam, Query()],
  flat: bool = False,
  before: Annotated[int, Query(ge=0, le=1000)] = 10,
  after: Annotated[int, Query(ge=0, le=1000)] = 40,
) -> s.StaticViewOut:
  """The function at ``address`` as blocks, or a flat listing (legacy ``getstaticview``)."""
  return static.view(state, address, flat, before, after)


@router.get("/function/{addr}", response_model=s.FunctionOut, responses=_ERR)
def function(state: State, addr: str) -> s.FunctionOut:
  """The function containing ``addr``: blocks, ABI, argument count."""
  return static.function(state, _addresses(addr)[0])


@router.get("/graph/{addr}", response_class=PlainTextResponse, responses=_ERR)
def graph(
  state: State,
  addr: str,
  format: Annotated[str, Query(pattern="^(dot|svg|plain|json)$")] = "dot",
) -> PlainTextResponse:
  """The function's control-flow graph laid out by Graphviz (``-T<format>``)."""
  src = static.function_dot(state, _addresses(addr)[0])
  return PlainTextResponse(static.layout(src, format))


@router.post("/dot", response_class=PlainTextResponse, responses=_ERR)
def dot(
  state: State,
  source: Annotated[str, Body(media_type="text/plain")],
  format: Annotated[str, Query(pattern="^(dot|svg|plain|json)$")] = "dot",
) -> PlainTextResponse:
  """Lay out Graphviz source the client built (the legacy ``/dot`` service)."""
  static.require_static(state)
  return PlainTextResponse(static.layout(source, format))


@router.post("/make", status_code=204, responses=_ERR)
def make(state: State, req: s.MakeRequest) -> None:
  """Mark an address as function, code, data, string or undefined (legacy ``make``)."""
  static.make(state, req.type, req.address)


@router.put("/function/{addr}/args", response_model=s.FunctionOut, responses=_ERR)
def function_args(state: State, addr: str, req: s.FunctionArgs) -> s.FunctionOut:
  """Set a function's argument count and ABI (legacy ``setfunctionargswrap``)."""
  return static.set_function_args(state, _addresses(addr)[0], req.args)
