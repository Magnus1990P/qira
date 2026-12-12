"""The FastAPI application: :func:`create_app` builds it from :class:`~qira.config.Settings`.

The app has no module globals. Its lifespan opens the program and the trace store
(:class:`~qira.server.state.ServerState`, ``app.state.qira``), creates the
:class:`~qira.core.runs.RunManager` for runs started over the API (``app.state.runs``), the
WebSocket :class:`~qira.server.ws.Hub` (``app.state.hub``) with its
:class:`~qira.server.watcher.TraceWatcher`, and, for a ``--server`` run, the socat server
(``app.state.socat``). On shutdown the watcher and the runs are stopped. The WebSocket is
``/api/v1/ws``. The
REST API lives under ``/api/v1`` and its OpenAPI document at ``/api/v1/openapi.json``.

Example:
  >>> from qira.config import Settings
  >>> app = create_app(Settings(_env_file=None), binary="tests/fixtures/bin/loop")
  >>> app.openapi_url
  '/api/v1/openapi.json'
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp

from qira.config import Settings
from qira.core.runs import RunLimitError, RunManager, RunNotRunningError, UnknownRunError
from qira.core.tracers.socat import SocatServer
from qira.server import api, api_actions, api_static, ws
from qira.server.actions import ConflictError
from qira.server.state import NoProgramError, ServerState, TraceNotFoundError
from qira.server.static import GraphvizMissingError, StaticDisabledError, StaticLookupError
from qira.server.watcher import DEFAULT_INTERVAL, TraceWatcher
from qira.server.ws import Hub

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"

#: exception type -> HTTP status (the most specific class wins)
ERROR_STATUS: dict[type[Exception], int] = {
  TraceNotFoundError: 404,
  NoProgramError: 404,
  UnknownRunError: 404,
  StaticDisabledError: 404,
  StaticLookupError: 404,
  ConflictError: 409,
  RunNotRunningError: 409,
  RunLimitError: 429,
  GraphvizMissingError: 503,
  ValueError: 422,
}


def create_app(
  settings: Settings,
  *,
  binary: str | None = None,
  state: ServerState | None = None,
  manager: RunManager | None = None,
  socat: tuple[str, Sequence[str]] | None = None,
  socat_options: Mapping[str, Any] | None = None,
  watch_interval: float = DEFAULT_INTERVAL,
) -> FastAPI:
  """Build the QIRA server app.

  Args:
    settings: Paths, ``with_static``, ``cors_origins``, ``max_runs``, ports.
    binary: The program; without it, the binary of the lowest trace that names one.
    state: A ready :class:`ServerState` (tests); ``binary`` is then ignored.
    manager: The run manager (tests); default: one on the QEMU plugin backend.
    socat: ``(binary, args)`` to serve on the socat and fork ports (a ``--server`` run).
    socat_options: More :class:`~qira.core.tracers.socat.SocatServer` arguments (``env_extra``,
      ``run_options``, ``on_run``).
    watch_interval: Seconds between :class:`~qira.server.watcher.TraceWatcher` polls (``0``:
      no watcher, for tests that drive it by hand).
  """

  @asynccontextmanager
  async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the program and the trace store, and run the run manager, for the app's lifetime."""
    st = state
    if st is None:  # opening the ELF and the static analysis are blocking work
      st = await asyncio.to_thread(ServerState.load, settings, binary)
    runs = manager or RunManager(settings)
    app.state.qira = st
    app.state.runs = runs
    app.state.hub = Hub(runs)
    app.state.socat = None
    legacy = getattr(app.state, "legacy", None)  # the Socket.IO adapter (Task 21)
    if legacy is not None:
      app.state.hub.add_listener(legacy)
    watcher = TraceWatcher(st, app.state.hub, watch_interval)
    if watch_interval > 0:
      watcher.start()
    if socat is not None:
      app.state.socat = SocatServer(runs, socat[0], socat[1], **dict(socat_options or {}))
      await app.state.socat.start()
    logger.info(
      "serving %s (%d traces in %s)",
      st.program.path if st.program else "no program",
      len(st.forks()),
      settings.trace_dir,
    )
    try:
      yield
    finally:
      await watcher.stop()
      if app.state.socat is not None:
        await app.state.socat.close()
      await runs.shutdown()
      await app.state.hub.close()
      if legacy is not None:
        await legacy.close()

  app = FastAPI(
    title="QIRA",
    summary="A timeless debugger: record program traces, query them, fork them.",
    version="1",
    openapi_url=API_PREFIX + "/openapi.json",
    docs_url=API_PREFIX + "/docs",
    redoc_url=None,
    lifespan=lifespan,
  )
  if settings.cors_origins:
    app.add_middleware(
      CORSMiddleware,
      allow_origins=list(settings.cors_origins),
      allow_methods=["*"],
      allow_headers=["*"],
    )
  app.include_router(api.router, prefix=API_PREFIX)
  app.include_router(api_actions.router, prefix=API_PREFIX)
  app.include_router(api_static.router, prefix=API_PREFIX)
  app.include_router(ws.router, prefix=API_PREFIX)

  async def error(request: Request, exc: Exception) -> JSONResponse:
    """Map a service exception to its status (:data:`ERROR_STATUS`) with the message."""
    code = next((c for t, c in ERROR_STATUS.items() if isinstance(exc, t)), 500)
    detail = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
    return JSONResponse(status_code=code, content={"detail": str(detail)})

  for exc_type in ERROR_STATUS:
    app.add_exception_handler(exc_type, error)
  return app


def create_asgi_app(settings: Settings, **kwargs: Any) -> ASGIApp:
  """The whole server: :func:`create_app` plus the Socket.IO adapter and the ``web/`` UI.

  This is what ``qira-core serve`` runs. Takes the arguments of :func:`create_app`.
  """
  from qira.server import legacy_socketio

  return legacy_socketio.install(create_app(settings, **kwargs))


__all__ = ["API_PREFIX", "ERROR_STATUS", "create_app", "create_asgi_app"]
