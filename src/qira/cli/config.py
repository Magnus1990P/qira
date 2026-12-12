"""``qira-core config``: inspect the effective settings."""

from __future__ import annotations

import json

import click

from qira.cli.common import CliState, load_settings
from qira.config import env_names, value_sources


@click.group()
def config() -> None:
  """Inspect QIRA's settings."""


@config.command("show")
@click.option("--json", "as_json", is_flag=True, help="print JSON (value and source per setting)")
@click.pass_context
def show(ctx: click.Context, as_json: bool) -> None:
  """Print the effective settings and where each value came from.

  The source is one of: an option, the environment (with the variable's name), the .env file
  (with the variable's name) or the default.
  """
  settings = load_settings(ctx)
  state = ctx.find_object(CliState) or CliState()
  sources = value_sources(env_file=state.env_file)
  values = settings.model_dump(mode="json")
  if as_json:
    data = {k: {"value": values[k], "source": sources[k]} for k in values}
    click.echo(json.dumps(data, indent=2))
    return
  width = max(len(env_names(k)[0]) for k in values)
  for key, value in values.items():
    shown = ",".join(value) if isinstance(value, list) else value
    click.echo("%-*s = %s  [%s]" % (width, env_names(key)[0], shown, sources[key]))
