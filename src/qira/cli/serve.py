"""``qira-core serve``: run the server (REST, WebSocket, the legacy UI) on existing traces (Task 21).

It serves ``QIRA_TRACE_DIR`` with uvicorn: the API under ``/api/v1``, the Socket.IO adapter and
the ``web/`` UI at ``/``. Runs can be started from the API. Task 28 makes this ``qira serve``
and adds ``qira run``.
"""

from __future__ import annotations

import click

from qira.cli.common import load_settings


@click.command()
@click.argument("binary", required=False, type=click.Path(exists=True, dir_okay=False))
@click.option("--host", help="address to listen on (QIRA_HOST, default 127.0.0.1)")
@click.option("--port", type=int, help="web/API port (QIRA_PORT, default 3002)")
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where the traces live")
@click.option(
  "--static/--no-static",
  "with_static",
  default=None,
  help="run static analysis on the program (QIRA_WITH_STATIC)",
)
@click.pass_context
def serve(
  ctx: click.Context,
  binary: str | None,
  host: str | None,
  port: int | None,
  trace_dir: str | None,
  with_static: bool | None,
) -> None:
  """Serve the traces in the trace directory: the UI at http://HOST:PORT/, the API at /api/v1.

  BINARY is the program the traces belong to; without it, the binary named by the lowest trace's
  meta.json. Stop it with Ctrl-C.
  """
  import uvicorn

  from qira.server import create_asgi_app

  settings = load_settings(ctx, host=host, port=port, trace_dir=trace_dir, with_static=with_static)
  app = create_asgi_app(settings, binary=binary)
  click.echo("QIRA on http://%s:%d/ (API: /api/v1/docs)" % (settings.host, settings.port))
  uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())
