"""The ``qira-core`` command group and its console-script entry point.

It is named ``qira-core`` so as not to clobber the legacy ``qira`` web launcher until the
cut-over (Task 28), which adds ``run``/``serve`` and renames it ``qira``.
"""

from __future__ import annotations

import click

from qira.cli import clean, config, serve, trace, view
from qira.cli.common import CliState


@click.group()
@click.version_option(package_name="qira")
@click.option(
  "--env-file",
  default=".env",
  show_default=True,
  metavar="PATH",
  help="read QIRA_* settings from this file (an empty value reads none)",
)
@click.pass_context
def cli(ctx: click.Context, env_file: str) -> None:
  """QIRA — a timeless debugger (core CLI).

  Settings come from command options, then QIRA_* environment variables, then the --env-file,
  then the defaults; `qira-core config show` prints the result.
  """
  ctx.obj = CliState(env_file=env_file or None)


cli.add_command(trace.trace)
cli.add_command(trace.fork)
cli.add_command(view.info)
cli.add_command(view.show)
cli.add_command(config.config)
cli.add_command(clean.clean)
cli.add_command(serve.serve)


def main() -> None:
  """Console-script entry point."""
  cli()


if __name__ == "__main__":
  main()
