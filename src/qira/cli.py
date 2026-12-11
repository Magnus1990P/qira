"""The ``qira`` command line (click).

Task 10 adds ``qira trace BINARY [ARGS]...``, which drives the QEMU plugin backend to record a
trace and its ``meta.json``. It is installed as the ``qira-core`` console script to avoid
clobbering the legacy ``qira`` web launcher; Stage 2 unifies them (and Task 6 removes the legacy
one). Run it as ``qira-core trace …`` or ``python -m qira.cli trace …``.
"""

from __future__ import annotations

import os

import click

from qira.config import QiraConfig
from qira.core.tracers.qemu_plugin import QemuPluginBackend


def _config_with_overrides(trace_dir: str | None, asm_file: str | None = None) -> QiraConfig:
  config = QiraConfig.from_env()
  overrides: dict[str, object] = {}
  if trace_dir:
    overrides["trace_file_base"] = os.path.join(trace_dir, "")
  if asm_file:
    overrides["asm_file"] = asm_file
  return config.with_overrides(**overrides) if overrides else config


@click.group()
@click.version_option(package_name="qira")
def cli() -> None:
  """QIRA — a timeless debugger (core CLI)."""


@cli.command()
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
def trace(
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
  config = _config_with_overrides(trace_dir, asm_file)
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
  out = []
  for v in values:
    key, sep, val = v.partition("=")
    if not sep or not key or not val:
      raise click.BadParameter("expected %s=VALUE, got %r" % (what, v))
    out.append((key, val))
  return out


@cli.command()
@click.argument("run_id", type=int)
@click.argument("clnum", type=int)
@click.option(
  "--reg", "regs", multiple=True, metavar="NAME=VALUE", help="set a register (int, 0x ok)"
)
@click.option(
  "--mem", "mems", multiple=True, metavar="ADDR=HEX", help="write bytes, e.g. 0x601040=41424344"
)
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where the traces live")
def fork(
  run_id: int, clnum: int, regs: tuple[str, ...], mems: tuple[str, ...], trace_dir: str | None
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
  backend = QemuPluginBackend(_config_with_overrides(trace_dir))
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


@cli.command()
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
def info(binary: str) -> None:
  """Identify BINARY and summarise its static view (arch, entry, functions)."""
  from qira.core.program import Program

  program = Program(binary)
  b = program.binary
  click.echo("binary: %s" % b.path)
  click.echo("format=%s os=%s arch=%s sha1=%s" % (b.format, b.os, b.arch, b.sha1[:12]))
  if b.format == "elf":
    program.analyze()
    entry = program.static["entry"]
    click.echo("entry=0x%x functions=%d" % (entry, len(program.static["functions"])))


@cli.command()
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
@click.option("--run", "run_id", type=int, default=0, help="which numbered trace to open")
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where the trace lives")
def show(binary: str, run_id: int, trace_dir: str | None) -> None:
  """Open a recorded trace of BINARY and print a summary (registers, memory, syscalls)."""
  from qira.core.program import Program

  config = _config_with_overrides(trace_dir)
  program = Program(binary, config=config)
  trace = program.open_trace(run_id)
  mn, mx = trace.minclnum(), trace.maxclnum()
  click.echo("trace %d: clnums %d..%d" % (run_id, mn, mx))
  regs = trace.registers(mx - 1)
  pc = regs.get("RIP") or regs.get("EIP") or regs.get("PC")
  click.echo("final pc=%s registers=%d" % (hex(pc) if pc else "?", len(regs)))
  click.echo("syscalls=%d" % len(trace.syscalls()))


def main() -> None:
  """Console-script entry point."""
  cli()


if __name__ == "__main__":
  main()
