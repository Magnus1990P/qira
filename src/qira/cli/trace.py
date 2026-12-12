"""``qira-core trace`` and ``qira-core fork``: record traces with the QEMU plugin backend.

* ``trace BINARY [ARGS]...`` records a trace and writes its ``meta.json`` (``--env NAME=VALUE``
  adds to the program's minimal environment). With ``--server`` it listens on the socat port
  instead and traces the binary once per connection, with the program's stdin/stdout on the
  socket (Task 22; Task 28 moves this to ``qira run --server``).
* ``fork RUN_ID CLNUM`` re-runs trace ``RUN_ID``, replaying it up to ``CLNUM``, applies
  ``--reg``/``--mem`` edits there and records the rest live as a new trace (Task 15).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

import click

from qira.cli.common import load_settings
from qira.config import Settings
from qira.core.tracers.qemu_plugin import QemuPluginBackend


@click.command()
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
@click.argument("args", nargs=-1)
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where to write the trace")
@click.option("--asm", "asm_file", type=click.Path(dir_okay=False), help="disassembly output file")
@click.option(
  "--env",
  "envs",
  multiple=True,
  metavar="NAME=VALUE",
  help="set a variable in the program's environment (recorded in meta.json)",
)
@click.option(
  "-s",
  "--server",
  is_flag=True,
  help="listen on the socat port and trace BINARY once per connection, until Ctrl-C",
)
@click.option("--socat-port", type=int, help="port for --server (forks: the port + 1)")
@click.option("--host", help="address for --server to listen on")
@click.pass_context
def trace(
  ctx: click.Context,
  binary: str,
  args: tuple[str, ...],
  trace_dir: str | None,
  asm_file: str | None,
  envs: tuple[str, ...],
  server: bool,
  socat_port: int | None,
  host: str | None,
) -> None:
  """Trace BINARY (with optional ARGS) using the QEMU plugin tracer.

  The program gets only the system's variables (PATH, HOME, locale, ...), the names listed in
  QIRA_TRACE_ENV, and --env settings: never the rest of this shell's environment.

  With --server, every connection to the socat port (QIRA_SOCAT_PORT, default 4000) is a new
  traced run with the program's stdin and stdout on the socket; each run id is printed.
  """
  if not server and (socat_port is not None or host is not None):
    raise click.UsageError("--socat-port and --host need --server")
  config = load_settings(
    ctx, trace_dir=trace_dir, asm_file=asm_file, socat_port=socat_port, host=host
  )
  extra = {}
  for v in envs:
    key, sep, val = v.partition("=")
    if not sep or not key:
      raise click.BadParameter("expected NAME=VALUE, got %r" % v, param_hint="--env")
    extra[key] = val

  if server:
    try:
      asyncio.run(_serve(config, binary, list(args), extra))
    except KeyboardInterrupt:
      pass
    click.echo("server stopped")
    return

  backend = QemuPluginBackend(config)
  result = backend.trace(binary, list(args), env_extra=extra)
  meta = result.meta
  click.echo("trace %d written to %s" % (result.run_id, result.log_path))
  click.echo(
    "meta: arch=%s regs=%d qemu=%s sha1=%s"
    % (meta.arch, meta.register_count, meta.qemu_version, meta.binary_sha1[:12])
  )
  for fid in result.forks:
    click.echo("trace %d: forked child process" % fid)


async def _serve(config: Settings, binary: str, args: list[str], extra: Mapping[str, str]) -> None:
  """Run the socat server until cancelled; print each run as it starts and ends."""
  from qira.core.runs import RunInfo, RunManager
  from qira.core.tracers.socat import SocatServer

  manager = RunManager(config)
  watchers: set[asyncio.Task[None]] = set()

  async def report_exit(run_id: int) -> None:
    """Print the run's end once it has ended."""
    info = await manager.wait(run_id)
    click.echo("run %d %s (code %s)" % (run_id, info.state.value, info.returncode))

  def on_run(run: RunInfo, peer: str) -> None:
    """Print a new run and watch for its end."""
    click.echo("run %d: %s from %s" % (run.run_id, run.kind, peer))
    task = asyncio.create_task(report_exit(run.run_id))
    watchers.add(task)
    task.add_done_callback(watchers.discard)

  server = SocatServer(manager, binary, args, env_extra=extra, on_run=on_run)
  await server.start()
  click.echo(
    "listening on %s:%d (forks on %d); Ctrl-C stops" % (server.host, server.port, server.fork_port)
  )
  try:
    await server.serve_forever()
  finally:
    await server.close()
    await manager.shutdown()


def _parse_assignments(values: tuple[str, ...], what: str) -> list[tuple[str, str]]:
  """Split ``KEY=VALUE`` options into pairs.

  Raises:
    click.BadParameter: A value has no ``=``, or an empty key or value.
  """
  out = []
  for v in values:
    key, sep, val = v.partition("=")
    if not sep or not key or not val:
      raise click.BadParameter("expected %s=VALUE, got %r" % (what, v))
    out.append((key, val))
  return out


@click.command()
@click.argument("run_id", type=int)
@click.argument("clnum", type=int)
@click.option(
  "--reg", "regs", multiple=True, metavar="NAME=VALUE", help="set a register (int, 0x ok)"
)
@click.option(
  "--mem", "mems", multiple=True, metavar="ADDR=HEX", help="write bytes, e.g. 0x601040=41424344"
)
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where the traces live")
@click.pass_context
def fork(
  ctx: click.Context,
  run_id: int,
  clnum: int,
  regs: tuple[str, ...],
  mems: tuple[str, ...],
  trace_dir: str | None,
) -> None:
  """Fork trace RUN_ID at CLNUM: replay it up to there, apply the edits, run on live.

  The program's reads before CLNUM are replayed from the trace; reads after it use stdin.
  """
  from qira.core.tracers.qemu_plugin import ForkError

  try:
    registers = {k: int(v, 0) for k, v in _parse_assignments(regs, "NAME")}
    memory = {int(k, 0): bytes.fromhex(v) for k, v in _parse_assignments(mems, "ADDR")}
  except ValueError as e:
    raise click.BadParameter(str(e)) from e
  backend = QemuPluginBackend(load_settings(ctx, trace_dir=trace_dir))
  try:
    result = backend.fork_at(run_id, clnum, registers=registers, memory=memory, stdin=None)
  except ForkError as e:
    raise click.ClickException(str(e)) from e
  click.echo(
    "trace %d: fork of trace %d at clnum %d, written to %s"
    % (result.run_id, run_id, clnum, result.log_path)
  )
  for fid in result.forks:
    click.echo("trace %d: forked child process" % fid)
