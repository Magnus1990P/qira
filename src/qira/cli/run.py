"""``qira run``: trace a program and serve the UI on the new server (Task 28).

``qira run BINARY [ARGS]...`` (or just ``qira BINARY [ARGS]...``) is what the legacy launcher did,
on the new stack:

1. empty the trace directory (unless ``--keep-runs``; the directory itself is kept);
2. start the server: the web UI at ``http://HOST:PORT/``, the REST API under ``/api/v1``, the
   WebSocket at ``/api/v1/ws``;
3. trace the program as run 0, with its stdin and stdout on this terminal, or, with ``--server``,
   once per connection to the socat port (the fork port is the next one);
4. keep serving until Ctrl-C, after the program has exited too.

If a QIRA server already listens on the port, ``qira run`` (without ``--server``) only traces the
program into the shared trace directory, in the foreground, as the legacy launcher did; the
running server picks the trace up.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from typing import Any

import click

from qira.cli.clean import _refuse, empty_dir
from qira.cli.common import load_settings
from qira.config import Settings


def _parse_env(envs: tuple[str, ...]) -> dict[str, str]:
  """``NAME=VALUE`` options as a dict.

  Raises:
    click.BadParameter: One has no ``=`` or an empty name.
  """
  extra = {}
  for v in envs:
    key, sep, val = v.partition("=")
    if not sep or not key:
      raise click.BadParameter("expected NAME=VALUE, got %r" % v, param_hint="--env")
    extra[key] = val
  return extra


def server_running(host: str, port: int) -> bool:
  """Whether something accepts connections on ``host:port`` (an already running QIRA)."""
  try:
    with socket.create_connection((host, port), timeout=0.5):
      return True
  except OSError:
    return False


@click.command(context_settings={"allow_interspersed_args": False})
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
@click.option(
  "-s", "--server", is_flag=True, help="trace BINARY once per connection to the socat port"
)
@click.option("--gate-trace", metavar="ADDRESS", help="trace nothing until this address runs")
@click.option(
  "-t",
  "--trace-libraries",
  "--tracelibraries",
  "trace_libraries",
  is_flag=True,
  default=None,
  help="also trace shared-library code (QIRA_TRACE_LIBRARIES)",
)
@click.option(
  "-S", "--static", "with_static", is_flag=True, default=None, help="run static analysis"
)
@click.option("--no-run", is_flag=True, help="do not trace; serve the traces already there")
@click.option(
  "--keep-runs",
  "--no-delete-runs",
  "keep_runs",
  is_flag=True,
  help="do not empty the trace directory first",
)
@click.option("--host", help="address to listen on (QIRA_HOST, default 127.0.0.1)")
@click.option("--port", "--web-port", "port", type=int, help="web/API port (QIRA_PORT, 3002)")
@click.option("--socat-port", type=int, help="socat port for --server (QIRA_SOCAT_PORT, 4000)")
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where the traces live")
@click.option(
  "--env",
  "envs",
  multiple=True,
  metavar="NAME=VALUE",
  help="set a variable in the program's environment (recorded in meta.json)",
)
@click.pass_context
def run(
  ctx: click.Context,
  binary: str,
  args: tuple[str, ...],
  server: bool,
  gate_trace: str | None,
  trace_libraries: bool | None,
  with_static: bool | None,
  no_run: bool,
  keep_runs: bool,
  host: str | None,
  port: int | None,
  socat_port: int | None,
  trace_dir: str | None,
  envs: tuple[str, ...],
) -> None:
  """Trace BINARY with ARGS and serve the UI: http://HOST:PORT/ (Ctrl-C stops).

  Without --server the program's stdin and stdout are this terminal. With --server every
  connection to the socat port is a new traced run (`nc HOST 4000`), and forks made in the UI or
  the API wait for a connection on the fork port (the socat port + 1).
  """
  settings = load_settings(
    ctx,
    host=host,
    port=port,
    socat_port=socat_port,
    trace_dir=trace_dir,
    with_static=with_static,
    trace_libraries=trace_libraries,
  )
  try:
    gate = int(gate_trace, 0) if gate_trace is not None else None
  except ValueError:
    raise click.BadParameter("not an address: %r" % gate_trace, param_hint="--gate-trace") from None
  extra = _parse_env(envs)
  options: dict[str, Any] = {"gate": gate} if gate is not None else {}

  if server_running(settings.host, settings.port):
    if server or no_run:
      raise click.ClickException(
        "QIRA is already running on %s:%d; stop it or use --port" % (settings.host, settings.port)
      )
    _trace_into_running(settings, binary, list(args), extra, gate)
    return

  if not keep_runs and not no_run:
    why = _refuse(settings.trace_dir)
    if why:
      raise click.ClickException("will not empty %s: %s" % (settings.trace_dir, why))
    removed = empty_dir(settings.trace_dir)
    if removed:
      click.echo("emptied %s (%d files; --keep-runs keeps them)" % (settings.trace_dir, removed))
  settings.trace_dir.mkdir(parents=True, exist_ok=True)

  try:
    asyncio.run(_serve(settings, binary, list(args), server, no_run, extra, options))
  except KeyboardInterrupt:
    pass
  click.echo("QIRA stopped")


def _trace_into_running(
  settings: Settings, binary: str, args: list[str], extra: dict[str, str], gate: int | None
) -> None:
  """Trace in the foreground into the shared trace dir (a server is already running)."""
  from qira.core.tracers.qemu_plugin import QemuPluginBackend

  click.echo(
    "QIRA is already running on http://%s:%d/; tracing into %s"
    % (settings.host, settings.port, settings.trace_dir)
  )
  result = QemuPluginBackend(settings).trace(binary, args, env_extra=extra, gate=gate)
  click.echo("trace %d written (exit code %s)" % (result.run_id, result.returncode))


async def _serve(
  settings: Settings,
  binary: str,
  args: list[str],
  server: bool,
  no_run: bool,
  extra: dict[str, str],
  options: dict[str, Any],
) -> None:
  """Run uvicorn with the full app on this loop, and the program on the terminal or the socat port."""
  import uvicorn

  from qira.server import create_app, legacy_socketio

  def on_run(run: Any, peer: str) -> None:
    """Print each run a socat connection started."""
    click.echo("run %d: %s from %s" % (run.run_id, run.kind, peer))

  app = create_app(
    settings,
    binary=binary,
    socat=(binary, args) if server else None,
    socat_options={"env_extra": extra, "run_options": options, "on_run": on_run},
  )
  asgi = legacy_socketio.install(app)
  uv = uvicorn.Server(
    uvicorn.Config(
      asgi, host=settings.host, port=settings.port, log_level="warning", access_log=False
    )
  )
  serving = asyncio.create_task(uv.serve())
  while not uv.started:
    if serving.done():
      await serving  # failed to start (e.g. the port is taken): raise its error
      raise click.ClickException("the server stopped while starting")
    await asyncio.sleep(0.05)

  click.echo(
    "QIRA on http://%s:%d/ (API: /api/v1/docs); Ctrl-C stops" % (settings.host, settings.port)
  )
  waiter: asyncio.Task[None] | None = None
  if server:
    socat = app.state.socat
    click.echo(
      "tracing %s for each connection to %s:%d (forks: %d)"
      % (binary, socat.host, socat.port, socat.fork_port)
    )
  elif not no_run:
    runs = app.state.runs
    info = await runs.start(binary, args, env_extra=extra, inherit_stdio=True, **options)
    click.echo("run %d: tracing %s" % (info.run_id, " ".join([binary, *args])))

    async def report() -> None:
      """Print how run 0 ended."""
      done = await runs.wait(info.run_id)
      click.echo(
        "run %d %s (code %s); the UI stays up, Ctrl-C stops"
        % (done.run_id, done.state.value, done.returncode)
      )

    waiter = asyncio.create_task(report())
  try:
    await serving
  finally:
    if waiter is not None:
      waiter.cancel()
      with contextlib.suppress(asyncio.CancelledError):
        await waiter
