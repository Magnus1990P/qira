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


@click.group()
@click.version_option(package_name="qira")
def cli() -> None:
  """QIRA — a timeless debugger (core CLI)."""


@cli.command()
@click.argument("binary", type=click.Path(exists=True, dir_okay=False))
@click.argument("args", nargs=-1)
@click.option("--trace-dir", type=click.Path(file_okay=False), help="where to write the trace")
@click.option("--asm", "asm_file", type=click.Path(dir_okay=False), help="disassembly output file")
def trace(binary: str, args: tuple[str, ...], trace_dir: str | None, asm_file: str | None) -> None:
  """Trace BINARY (with optional ARGS) using the QEMU plugin tracer."""
  config = QiraConfig.from_env()
  overrides: dict[str, object] = {}
  if trace_dir:
    overrides["trace_file_base"] = os.path.join(trace_dir, "")
  if asm_file:
    overrides["asm_file"] = asm_file
  if overrides:
    config = config.with_overrides(**overrides)

  backend = QemuPluginBackend(config)
  result = backend.trace(binary, list(args))
  meta = result.meta
  click.echo("trace %d written to %s" % (result.run_id, result.log_path))
  click.echo(
    "meta: arch=%s regs=%d qemu=%s sha1=%s"
    % (meta.arch, meta.register_count, meta.qemu_version, meta.binary_sha1[:12])
  )


def main() -> None:
  """Console-script entry point."""
  cli()


if __name__ == "__main__":
  main()
