"""The ``qira`` command group and its console-script entry point.

Since Task 28 this is the one QIRA command line: ``run``, ``serve``, ``trace``, ``fork``, ``info``,
``show``, ``clean`` and ``config``. ``qira BINARY [ARGS]...`` without a command is ``qira run``
(:class:`QiraGroup`), as the legacy launcher was invoked. ``qira-core`` is the same command, kept
as an alias until Task 6; the legacy launcher is only ``python -m qira.legacy.qira``.
"""

from __future__ import annotations

import click

from qira.cli import clean, config, run, serve, trace, view
from qira.cli.common import CliState

#: group options that take a value (they are skipped when looking for the command name)
_VALUE_OPTIONS = ("--env-file",)


class QiraGroup(click.Group):
  """A group whose default command is ``run``: ``qira BINARY`` means ``qira run BINARY``.

  Before parsing, the first argument after the group's own options is looked at. If it is not a
  command name (and not ``--help``/``--version``), ``run`` is inserted in front of it, so
  ``qira -s ./server`` and ``qira ./prog arg`` work as they did with the legacy launcher.
  """

  def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
    """Insert ``run`` when the command name is missing."""
    i = 0
    while i < len(args):
      a = args[i]
      if a in _VALUE_OPTIONS:
        i += 2
      elif any(a.startswith(o + "=") for o in _VALUE_OPTIONS):
        i += 1
      else:
        break
    rest = args[i:]
    if rest and rest[0] not in self.commands and rest[0] not in ("--help", "-h", "--version"):
      args = [*args[:i], "run", *rest]
    return super().parse_args(ctx, args)


@click.group(cls=QiraGroup, context_settings={"help_option_names": ["-h", "--help"]})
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
  """QIRA, a timeless debugger.

  `qira BINARY [ARGS]...` traces BINARY and serves the UI (the same as `qira run`).

  Settings come from command options, then QIRA_* environment variables, then the --env-file,
  then the defaults; `qira config show` prints the result.
  """
  ctx.obj = CliState(env_file=env_file or None)


cli.add_command(run.run)
cli.add_command(serve.serve)
cli.add_command(trace.trace)
cli.add_command(trace.fork)
cli.add_command(view.info)
cli.add_command(view.show)
cli.add_command(config.config)
cli.add_command(clean.clean)


def main() -> None:
  """Console-script entry point (``qira``, and ``qira-core`` until Task 6)."""
  cli()


if __name__ == "__main__":
  main()
