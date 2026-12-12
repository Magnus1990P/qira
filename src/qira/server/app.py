"""The FastAPI application: :func:`create_app` builds it from :class:`~qira.config.Settings`.

The app has no module globals. Its lifespan opens the program and the trace store
(:class:`~qira.server.state.ServerState`, reached by the endpoints as ``app.state.qira``). The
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
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from qira.config import Settings
from qira.server import api
from qira.server.state import NoProgramError, ServerState, TraceNotFoundError

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"


def create_app(
  settings: Settings,
  *,
  binary: str | None = None,
  state: ServerState | None = None,
) -> FastAPI:
  """Build the QIRA server app.

  Args:
    settings: Paths, ``with_static``, ``cors_origins``.
    binary: The program; without it, the binary of the lowest trace that names one.
    state: A ready :class:`ServerState` (tests); ``binary`` is then ignored.
  """

  @asynccontextmanager
  async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the program and the trace store for the app's lifetime."""
    st = state
    if st is None:  # opening the ELF and the static analysis are blocking work
      st = await asyncio.to_thread(ServerState.load, settings, binary)
    app.state.qira = st
    logger.info(
      "serving %s (%d traces in %s)",
      st.program.path if st.program else "no program",
      len(st.forks()),
      settings.trace_dir,
    )
    yield

  app = FastAPI(
    title="QIRA",
    summary="A timeless debugger: query recorded program traces.",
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

  @app.exception_handler(TraceNotFoundError)
  @app.exception_handler(NoProgramError)
  async def not_found(request: Request, exc: Exception) -> JSONResponse:
    """An unknown trace, or no program: 404."""
    return JSONResponse(status_code=404, content={"detail": str(exc)})

  @app.exception_handler(ValueError)
  async def bad_value(request: Request, exc: Exception) -> JSONResponse:
    """A parameter the service rejected: 422."""
    return JSONResponse(status_code=422, content={"detail": str(exc)})

  return app


__all__ = ["API_PREFIX", "create_app"]
