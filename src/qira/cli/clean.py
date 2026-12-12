"""``qira-core clean``: empty the trace dir and the static cache (replaces ``--flush-cache``)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import click

from qira.cli.common import load_settings


def empty_dir(path: Path) -> int:
  """Delete what is in ``path`` but keep ``path`` itself (it may be a mount point).

  Returns:
    How many entries were removed (0 if ``path`` does not exist).
  """
  if not path.is_dir():
    return 0
  count = 0
  for entry in os.scandir(path):
    if entry.is_dir(follow_symlinks=False):
      shutil.rmtree(entry.path)
    else:
      os.unlink(entry.path)
    count += 1
  return count


def _refuse(path: Path) -> str | None:
  """Why ``path`` must not be emptied (the root or the home dir), or ``None`` if it may be."""
  resolved = path.expanduser().resolve()
  if resolved == Path(resolved.anchor):
    return "it is a filesystem root"
  if resolved == Path.home().resolve():
    return "it is the home directory"
  return None


@click.command()
@click.option("--trace-dir", type=click.Path(file_okay=False), help="the trace dir to empty")
@click.option("--yes", "-y", is_flag=True, help="do not ask for confirmation")
@click.pass_context
def clean(ctx: click.Context, trace_dir: str | None, yes: bool) -> None:
  """Empty the trace dir and the static cache, and truncate the asm file.

  The directories themselves are kept: they can be mount points (a container volume, the
  sandbox's /tmp/qira_logs).
  """
  settings = load_settings(ctx, trace_dir=trace_dir)
  dirs = [settings.trace_dir, settings.cache_dir]
  for d in dirs:
    reason = _refuse(d)
    if reason:
      raise click.ClickException("refusing to empty %s: %s" % (d, reason))
  if not yes:
    click.confirm(
      "Delete everything in %s and truncate %s?"
      % (" and ".join(str(d) for d in dirs), settings.asm_file),
      abort=True,
    )
  for d in dirs:
    click.echo("emptied %s (%d entries)" % (d, empty_dir(d)))
  if settings.asm_file.is_file():
    settings.asm_file.write_bytes(b"")
    click.echo("truncated %s" % settings.asm_file)
