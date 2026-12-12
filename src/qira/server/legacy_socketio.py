"""The Socket.IO adapter that keeps the legacy ``web/`` UI working on the new server (Task 21).

Temporary: it goes with ``web/`` in Stage 3. It has no logic of its own. Each handler of the
``/qira`` namespace calls the same service functions as the REST API
(:mod:`~qira.server.services`, :mod:`~qira.server.actions`, :mod:`~qira.server.static`) and
reshapes the answer into what ``web/client`` expects. The legacy pushes come from the WebSocket
:class:`~qira.server.ws.Hub`: ``trace.*`` → ``maxclnum``, ``timeline.updated`` → ``setpicture``,
``strace.append`` → ``strace``, ``pmaps.updated`` → ``pmaps``. It also serves the legacy HTTP
routes (``/hasstatic``, ``/gettagsa``, ``/gettagss``, ``/dot``) and ``web/`` itself with
``StaticFiles``.

Events ``web/`` emits: ``getchanges``, ``getclnum``, ``getinstructions``, ``getmemory``,
``getregisters``, ``navigatefunction``, ``navigateiaddr``, ``setfunctionargswrap``,
``deletefork``, ``getnames``, ``gotoname``, ``settags``, ``getstaticview``, ``make``. Also handled,
though ``web/`` never emits them: ``forkat``, ``doslice``, ``doanalysis``. ``navigateiaddr`` only
tells the server which address the UI shows; the legacy server ignored it, and so does this one
(it is logged at debug level).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import socketio
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from qira.server import actions, services, static, ws
from qira.server import schemas as s
from qira.server.state import ServerState

logger = logging.getLogger(__name__)

NAMESPACE = "/qira"


def web_dir() -> Path:
  """Where the ``web/`` UI is: inside the installed ``qira.legacy`` package, else the checkout.

  Mirrors the legacy ``qira_config.WEB_DIR`` (Task 6 remaps it when ``qira.legacy`` goes).
  """
  # find_spec locates the package without running it: nothing here imports qira.legacy
  spec = importlib.util.find_spec("qira.legacy")
  for location in (spec.submodule_search_locations or []) if spec else []:
    installed = Path(location).resolve() / "web"
    if installed.is_dir():
      return installed
  return Path(__file__).resolve().parents[3] / "web"


class LegacyWebFiles(StaticFiles):
  """``StaticFiles`` for ``web/``, wrapping QIRA's own client modules as the legacy server did.

  ``client/*.js`` outside ``client/compatibility/`` is served inside ``(function(){ … })();`` so
  each module's top-level ``var``s stay local; ``stream`` and the other shared globals come from
  ``compatibility/``.
  """

  async def get_response(self, path: str, scope: Any) -> Response:
    """Serve ``path``, wrapped if it is one of the UI's own modules."""
    if (
      path.startswith("client/")
      and path.endswith(".js")
      and not path.startswith("client/compatibility/")
    ):
      full, _ = self.lookup_path(path)
      if full:
        body = Path(full).read_bytes()
        return Response(b"(function(){" + body + b"})();", media_type="application/javascript")
    return await super().get_response(path, scope)


def _int(value: Any) -> int:
  """A legacy argument as an integer: numbers as they are, strings as ``0x`` hex or decimal."""
  if isinstance(value, str):
    return int(value, 0)
  return int(value)


def _strace_dat(entries: list[s.SyscallOut]) -> list[dict]:
  """Syscalls in the legacy ``strace`` shape: ``{clnum, pid, sc}``, ``sc`` the call as text."""
  out = []
  for e in entries:
    text = e.text
    if not text:
      args = ",".join(hex(a) for a in e.args)
      text = "%s(%s)" % (e.name, args) + ("" if e.ret is None else " = %s" % hex(e.ret))
    out.append({"clnum": e.clnum, "pid": e.pid, "sc": text})
  return out


def _json(model: BaseModel, *, exclude_none: bool = False) -> Any:
  """A model as the JSON-compatible value it is on the wire (hex strings for addresses)."""
  return model.model_dump(mode="json", exclude_none=exclude_none)


class LegacyNamespace(socketio.AsyncNamespace):
  """The ``/qira`` namespace: one handler per legacy event."""

  def __init__(self, app: FastAPI):
    super().__init__(NAMESPACE)
    self.app = app

  # ---- helpers -------------------------------------------------------
  @property
  def state(self) -> ServerState:
    """The server's traces and program."""
    return self.app.state.qira

  async def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
    """Run a blocking service in a worker thread."""
    return await asyncio.to_thread(fn, *args)

  async def _reply(self, sid: str, event: str, fn: Callable[..., Any], *args: Any) -> None:
    """Call ``fn`` and emit its answer as ``event`` to ``sid``; log (not raise) on failure.

    Like the legacy ``socket_method``: a ``None`` argument means the UI is not ready yet.
    """
    if any(a is None for a in args):
      return
    try:
      data = await self._call(fn, *args)
    except (LookupError, ValueError, RuntimeError) as e:
      logger.info("%s%r: %s", event, args, e)
      return
    if data is not None:
      await self.emit(event, data, to=sid)

  # ---- connect: the legacy push_updates() -------------------------------
  async def on_connect(self, sid: str, environ: dict, auth: Any = None) -> None:
    """Send what the legacy server pushed on connect: pmaps, maxclnum, arch, pictures, straces."""
    await self.emit("pmaps", await self._call(pmaps_dict, self.state), to=sid)
    await self.emit("maxclnum", await self._call(maxclnum_dict, self.state), to=sid)
    if self.state.program is not None:
      await self.emit("arch", arch_list(self.state), to=sid)
    for fork in self.state.forks():
      try:
        tl, sc = await self._call(_picture_and_strace, self.state, fork)
      except LookupError:
        continue
      if tl.picture is not None:
        await self.emit("setpicture", setpicture(tl), to=sid)
      await self.emit("strace", {"forknum": fork, "dat": _strace_dat(sc)}, to=sid)

  # ---- trace queries -----------------------------------------------------
  async def on_getclnum(self, sid: str, forknum, clnum, types, limit) -> None:  # type: ignore[no-untyped-def]
    """The changes of a clnum: ``clnum`` (a list of changes, hex address/data)."""
    await self._reply(sid, "clnum", _getclnum, self.state, forknum, clnum, types, limit)

  async def on_getchanges(self, sid: str, forknum, address, typ, cview, cscale, clnum) -> None:  # type: ignore[no-untyped-def]
    """When an address had a record type, in every fork (``-1``) or one: ``changes``."""
    await self._reply(
      sid, "changes", _getchanges, self.state, forknum, address, typ, cview, cscale, clnum
    )

  async def on_getinstructions(self, sid: str, forknum, clnum, clstart, clend) -> None:  # type: ignore[no-untyped-def]
    """The instructions from ``clstart`` to ``clend`` around ``clnum``: ``instructions``."""
    await self._reply(
      sid, "instructions", _getinstructions, self.state, forknum, clnum, clstart, clend
    )

  async def on_getmemory(self, sid: str, forknum, clnum, address, ln) -> None:  # type: ignore[no-untyped-def]
    """Memory at a clnum: ``memory`` (``dat`` maps offsets to bytes)."""
    await self._reply(sid, "memory", _getmemory, self.state, forknum, clnum, address, ln)

  async def on_getregisters(self, sid: str, forknum, clnum) -> None:  # type: ignore[no-untyped-def]
    """The registers at a clnum: ``registers``."""
    await self._reply(sid, "registers", _getregisters, self.state, forknum, clnum)

  async def on_navigatefunction(self, sid: str, forknum, clnum, start) -> None:  # type: ignore[no-untyped-def]
    """The start (``start``) or end of the call ``clnum`` is in: ``setclnum``."""
    await self._reply(sid, "setclnum", _navigate, self.state, forknum, clnum, bool(start))

  async def on_navigateiaddr(self, sid: str, iaddr=None) -> None:  # type: ignore[no-untyped-def]
    """The UI's current address changed; nothing to do (the legacy server had no handler)."""
    logger.debug("navigateiaddr %s (ignored)", iaddr)

  async def on_doslice(self, sid: str, forknum, clnum) -> None:  # type: ignore[no-untyped-def]
    """The backward slice of a clnum: ``slice`` with ``(forknum, clnums)``."""
    if forknum is None or clnum is None:
      return
    try:
      out = await self._call(actions.slice_at, self.state, _int(forknum), _int(clnum))
    except (LookupError, ValueError) as e:
      logger.info("doslice: %s", e)
      return
    await self.emit("slice", (out.fork, out.clnums), to=sid)

  async def on_doanalysis(self, sid: str, forknum) -> None:  # type: ignore[no-untyped-def]
    """Recompute a trace's analysis: ``setpicture``."""
    await self._reply(sid, "setpicture", _doanalysis, self.state, forknum)

  # ---- actions -------------------------------------------------------------
  async def on_forkat(self, sid: str, forknum, clnum, pending) -> None:  # type: ignore[no-untyped-def]
    """Fork a trace with ``{daddr, ddata}`` edits; its input comes from the fork port with --server."""
    if forknum is None or clnum is None:
      return
    socat = getattr(self.app.state, "socat", None)
    req = s.ForkRequest(
      clnum=_int(clnum),
      pending=[s.PendingEdit(**p) for p in (pending or [])],
      stdin="fork_port" if socat is not None else "empty",
    )
    try:
      await actions.fork(self.state, self.app.state.runs, socat, _int(forknum), req)
    except (LookupError, ValueError, RuntimeError) as e:
      logger.warning("forkat %s at %s: %s", forknum, clnum, e)

  async def on_deletefork(self, sid: str, forknum) -> None:  # type: ignore[no-untyped-def]
    """Delete a trace, then push the new ``maxclnum`` to everyone (legacy ``push_updates``)."""
    if forknum is None:
      return
    try:
      await self._call(actions.delete_trace, self.state, self.app.state.runs, _int(forknum))
    except (LookupError, RuntimeError) as e:
      logger.info("deletefork %s: %s", forknum, e)
      return
    await self.emit("maxclnum", await self._call(maxclnum_dict, self.state))

  # ---- static ------------------------------------------------------------
  async def on_getnames(self, sid: str, addrs) -> None:  # type: ignore[no-untyped-def]
    """The names of addresses: ``names``."""
    await self._reply(sid, "names", lambda st, a: static.names(st, map(_int, a)), self.state, addrs)

  async def on_gotoname(self, sid: str, name) -> None:  # type: ignore[no-untyped-def]
    """Go to a named address: ``setiaddr``."""
    await self._reply(sid, "setiaddr", lambda st, n: hex(static.goto(st, n)), self.state, name)

  async def on_settags(self, sid: str, tags) -> None:  # type: ignore[no-untyped-def]
    """Set tags: ``{address: {tag: value}}``."""
    if not tags:
      return
    try:
      await self._call(static.set_tags, self.state, {_int(a): v for a, v in tags.items()})
    except (LookupError, ValueError) as e:
      logger.info("settags: %s", e)

  async def on_getstaticview(self, sid: str, haddr, flat, flatrange) -> None:  # type: ignore[no-untyped-def]
    """The static view at an address: ``function`` (blocks) or ``flat`` (a listing)."""
    if haddr is None or flatrange is None:
      return
    try:
      view = await self._call(
        static.view,
        self.state,
        _int(haddr),
        bool(flat),
        abs(_int(flatrange[0])),
        _int(flatrange[1]),
      )
    except (LookupError, ValueError) as e:
      logger.info("getstaticview: %s", e)
      return
    if view.kind == "function":
      await self.emit("function", {"blocks": [[_row(r) for r in b] for b in view.blocks]}, to=sid)
    else:
      await self.emit("flat", [_row(r) for r in view.rows], to=sid)

  async def on_make(self, sid: str, typ, iaddr) -> None:  # type: ignore[no-untyped-def]
    """Mark an address as function, code, data, string or undefined."""
    if typ is None or iaddr is None:
      return
    try:
      await self._call(static.make, self.state, typ, _int(iaddr))
    except (LookupError, ValueError) as e:
      logger.info("make %s at %s: %s", typ, iaddr, e)

  async def on_setfunctionargswrap(self, sid: str, func, args) -> None:  # type: ignore[no-untyped-def]
    """Set a function's argument count (and ABI)."""
    if func is None or args is None:
      return
    try:
      await self._call(static.set_function_args, self.state, _int(func), str(args))
    except (LookupError, ValueError) as e:
      logger.info("setfunctionargswrap %s %r: %s", func, args, e)


# ---- the service calls, reshaped for web/ ----------------------------------------------
def maxclnum_dict(state: ServerState) -> dict[int, list[int]]:
  """``{fork: [minclnum, maxclnum]}`` (the legacy ``maxclnum`` push)."""
  return {t.fork: [t.minclnum, t.maxclnum] for t in services.traces(state)}


def pmaps_dict(state: ServerState) -> dict[str, str]:
  """``{"0x…": kind}`` (the legacy ``pmaps`` push)."""
  return {hex(p.address): p.kind for p in services.pmaps(state)}


def arch_list(state: ServerState) -> list:
  """``[register names, register size, big endian, arch name]`` (the legacy ``tregs``)."""
  a = services.arch(state)
  return [a.register_names, a.register_size, a.big_endian, a.name]


def setpicture(tl: s.TimelineOut) -> dict:
  """The legacy ``setpicture`` message."""
  return {"forknum": tl.fork, "data": tl.picture, "minclnum": tl.minclnum, "maxclnum": tl.maxclnum}


def _picture_and_strace(state: ServerState, fork: int) -> tuple[s.TimelineOut, list[s.SyscallOut]]:
  """A trace's timeline and syscalls (for the connect push)."""
  return services.timeline(state, fork), services.strace(state, fork)


def _getclnum(state: ServerState, forknum, clnum, types, limit) -> list:  # type: ignore[no-untyped-def]
  """``getclnum`` on :func:`services.changes_at`."""
  out = services.changes_at(state, _int(forknum), _int(clnum), "".join(types), max(1, _int(limit)))
  return [_json(c) for c in out]


def _getchanges(state: ServerState, forknum, address, typ, cview, cscale, clnum) -> dict:  # type: ignore[no-untyped-def]
  """``getchanges`` on :func:`services.changes`, for one fork or every fork (``-1``)."""
  fork = _int(forknum)
  forks = state.forks() if fork == -1 else [fork]
  ctype = typ[0]
  ret = {}
  for f in forks:
    try:
      out = services.changes(
        state, f, _int(address), ctype, _int(cview[0]), _int(cview[1]), _int(cscale), _int(clnum)
      )
    except LookupError:
      continue
    ret[f] = out.clnums
  return {"type": typ, "clnums": ret}


def _getinstructions(state: ServerState, forknum, clnum, clstart, clend) -> list:  # type: ignore[no-untyped-def]
  """``getinstructions``: ``clnum - clstart`` before ``clnum``, ``clend - clnum`` from it on."""
  c = _int(clnum)
  before, after = max(0, c - _int(clstart)), max(0, _int(clend) - c)
  rows = services.instructions(state, _int(forknum), c, before, after)
  return [_json(r, exclude_none=True) for r in rows]


def _getmemory(state: ServerState, forknum, clnum, address, ln) -> dict:  # type: ignore[no-untyped-def]
  """``getmemory``: ``dat`` maps each known offset to its byte (unknown ones are left out)."""
  mem = services.memory(state, _int(forknum), _int(clnum), _int(address), _int(ln))
  return {
    "address": hex(mem.address),
    "len": mem.length,
    "dat": {i: b for i, b in enumerate(mem.data) if b is not None},
    "is_big_endian": mem.big_endian,
    "ptrsize": mem.ptrsize,
  }


def _getregisters(state: ServerState, forknum, clnum) -> list:  # type: ignore[no-untyped-def]
  """``getregisters`` on :func:`services.registers`."""
  return [_json(r) for r in services.registers(state, _int(forknum), _int(clnum))]


def _navigate(state: ServerState, forknum, clnum, start: bool) -> dict:  # type: ignore[no-untyped-def]
  """``navigatefunction`` on :func:`actions.navigate`."""
  out = actions.navigate(state, _int(forknum), _int(clnum), "back" if start else "forward")
  return {"forknum": out.fork, "clnum": out.clnum}


def _doanalysis(state: ServerState, forknum) -> dict | None:  # type: ignore[no-untyped-def]
  """``doanalysis`` on :func:`actions.analyse`."""
  tl = actions.analyse(state, _int(forknum))
  return setpicture(tl) if tl.picture is not None else None


def _row(row: s.StaticRow) -> dict:
  """A static-view row as ``web/client/static`` reads it (``type``/``comment`` always present)."""
  d = _json(row)
  for key in ("instruction", "bytes", "dests"):
    if d.get(key) is None:
      d.pop(key, None)
  return d


# ---- pushes from the hub ------------------------------------------------------------------
class Pusher:
  """Turns hub messages into the legacy pushes, emitted to every connected UI."""

  def __init__(self, sio: socketio.AsyncServer, app: FastAPI):
    self.sio = sio
    self.app = app
    self._tasks: set[asyncio.Task[None]] = set()

  def __call__(self, message: BaseModel) -> None:
    """A hub listener: schedule the matching legacy push."""
    push = self._push(message)
    if push is None:
      return
    task = asyncio.get_running_loop().create_task(push)
    self._tasks.add(task)
    task.add_done_callback(self._tasks.discard)

  def _push(self, message: BaseModel):  # type: ignore[no-untyped-def]
    """The coroutine that emits ``message``'s legacy counterpart, or ``None``."""
    state: ServerState = self.app.state.qira
    if isinstance(message, (ws.TraceAdded, ws.TraceUpdated, ws.TraceRemoved)):
      return self._emit_thread("maxclnum", maxclnum_dict, state)
    if isinstance(message, ws.TimelineUpdated) and message.payload.picture is not None:
      return self.sio.emit("setpicture", setpicture(message.payload), namespace=NAMESPACE)
    if isinstance(message, ws.StraceAppend):
      fork = message.payload.fork
      return self._emit_thread(
        "strace", lambda st: {"forknum": fork, "dat": _strace_dat(services.strace(st, fork))}, state
      )
    if isinstance(message, ws.PmapsUpdated):
      pages = {hex(p.address): p.kind for p in message.payload.pages}
      return self.sio.emit("pmaps", pages, namespace=NAMESPACE)
    return None

  async def _emit_thread(
    self, event: str, fn: Callable[[ServerState], Any], state: ServerState
  ) -> None:
    """Compute a push in a worker thread and emit it to everyone."""
    try:
      data = await asyncio.to_thread(fn, state)
    except LookupError:
      return
    await self.sio.emit(event, data, namespace=NAMESPACE)

  async def close(self) -> None:
    """Wait for the pushes in flight."""
    await asyncio.gather(*self._tasks, return_exceptions=True)


# ---- wiring ----------------------------------------------------------------------------------
def install(app: FastAPI, *, serve_web: bool = True) -> socketio.ASGIApp:
  """Add the adapter to ``app``: the ``/qira`` namespace, the legacy HTTP routes and ``web/``.

  Returns the ASGI app to serve: Socket.IO at ``/socket.io`` in front of ``app``. Call it before
  the app starts; the hub listener is attached in the app's lifespan (``app.state.legacy``).
  """
  sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=[])
  sio.register_namespace(LegacyNamespace(app))
  pusher = Pusher(sio, app)
  app.state.legacy = pusher  # the lifespan subscribes it to the hub

  @app.get("/hasstatic", include_in_schema=False)
  def hasstatic(request: Request) -> PlainTextResponse:
    """``True``/``False``: whether the static views are available (legacy)."""
    return PlainTextResponse(str(bool(request.app.state.qira.settings.with_static)))

  @app.post("/gettagsa", include_in_schema=False)
  async def gettagsa(request: Request) -> Response:
    """Display tags of a JSON list of addresses (legacy)."""
    addrs = [_int(a) for a in json.loads(await request.body() or b"[]")]
    try:
      out = await asyncio.to_thread(static.tags, request.app.state.qira, addrs)
    except LookupError:
      return JSONResponse([])
    return JSONResponse([_json(t) for t in out])

  @app.post("/gettagss", include_in_schema=False)
  async def gettagss(request: Request) -> Response:
    """Every tag of a JSON list of addresses (legacy)."""
    addrs = [_int(a) for a in json.loads(await request.body() or b"[]")]
    try:
      out = await asyncio.to_thread(static.all_tags, request.app.state.qira, addrs)
    except LookupError:
      return JSONResponse([])
    return JSONResponse(out)

  @app.post("/dot", include_in_schema=False)
  async def dot(request: Request) -> Response:
    """Lay out the client's Graphviz source (legacy; 503 without Graphviz)."""
    src = (await request.body()).decode("utf-8", errors="replace")
    try:
      out = await asyncio.to_thread(static.layout, src)
    except static.GraphvizMissingError as e:
      return PlainTextResponse(str(e), status_code=503)
    except ValueError as e:
      return PlainTextResponse(str(e), status_code=422)
    return PlainTextResponse(out)

  if serve_web:
    app.mount("/", LegacyWebFiles(directory=web_dir(), html=True), name="web")
  return socketio.ASGIApp(sio, other_asgi_app=app, socketio_path="socket.io")


__all__ = ["NAMESPACE", "LegacyNamespace", "LegacyWebFiles", "Pusher", "install", "web_dir"]
