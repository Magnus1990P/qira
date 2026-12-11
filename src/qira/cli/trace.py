"""``qira-core trace`` and ``qira-core fork``: record traces with the QEMU plugin backend.

* ``trace BINARY [ARGS]...`` records a trace and writes its ``meta.json`` (``--env NAME=VALUE``
  adds to the program's minimal environment).
* ``fork RUN_ID CLNUM`` re-runs trace ``RUN_ID``, replaying it up to ``CLNUM``, applies
  ``--reg``/``--mem`` edits there and records the rest live as a new trace (Task 15).
"""

from __future__ import annotations

import click

from qira.cli.common import load_settings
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
@click.pass_context
def trace(
  ctx: click.Context,
  binary: str,
  args: tuple[str, ...],
  trace_dir: str | None,
  asm_file: str | None,
  envs: tuple[str, ...],
) -> None:
  """Trace BINARY (with optional ARGS) using the QEMU plugin tracer.

  The program gets only the system's variables (PATH, HOME, locale, ...), the names listed in
  QIRA_TRACE_ENV, and --env settings: never the rest of this shell's environment.
  """
  config = load_settings(ctx, trace_dir=trace_dir, asm_file=asm_file)
  extra = {}
  for v in envs:
    key, sep, val = v.partition("=")
    if not sep or not key:
      raise click.BadParameter("expected NAME=VALUE, got %r" % v, param_hint="--env")
    extra[key] = val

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
