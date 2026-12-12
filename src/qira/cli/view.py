"""``qira-core info`` and ``qira-core show``: inspect a binary and a recorded trace."""

from __future__ import annotations

import click

from qira.cli.common import load_settings


@click.command()
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
@click.pass_context
def info(ctx: click.Context, binary: str) -> None:
  """Identify BINARY and summarise its static view (arch, entry, functions)."""
  from qira.core.program import Program

  program = Program(binary, config=load_settings(ctx))
  b = program.binary
  click.echo("binary: %s" % b.path)
  click.echo("format=%s os=%s arch=%s sha1=%s" % (b.format, b.os, b.arch, b.sha1[:12]))
  if b.format == "elf":
    program.analyze()
    entry = program.static["entry"]
    click.echo("entry=0x%x functions=%d" % (entry, len(program.static["functions"])))


@click.command()
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
@click.option("--run", "run_id", type=int, default=0, help="which numbered trace to open")
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where the trace lives")
@click.pass_context
def show(ctx: click.Context, binary: str, run_id: int, trace_dir: str | None) -> None:
  """Open a recorded trace of BINARY and print a summary (registers, memory, syscalls)."""
  from qira.core.program import Program

  program = Program(binary, config=load_settings(ctx, trace_dir=trace_dir))
  trace = program.open_trace(run_id)
  mn, mx = trace.minclnum(), trace.maxclnum()
  click.echo("trace %d: clnums %d..%d" % (run_id, mn, mx))
  regs = trace.registers(mx - 1)
  pc = regs.get("RIP") or regs.get("EIP") or regs.get("PC")
  click.echo("final pc=%s registers=%d" % (hex(pc) if pc else "?", len(regs)))
  click.echo("syscalls=%d" % len(trace.syscalls()))
