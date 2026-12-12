"""Helpers shared by the command modules: building :class:`~qira.config.Settings` from options."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import click
from pydantic import ValidationError

from qira.config import Settings, env_names


@dataclass(frozen=True)
class CliState:
  """What the ``qira-core`` group passes to its commands.

  Attributes:
    env_file: The ``.env`` file to read, or ``None`` for none.
  """

  env_file: str | None = ".env"


def load_settings(ctx: click.Context, **options: Any) -> Settings:
  """The settings with the given CLI options applied (options that are ``None`` are skipped).

  CLI options take precedence over the environment, which beats ``.env`` and the defaults.

  Raises:
    click.UsageError: A setting (from an option, the environment or ``.env``) is invalid.
  """
  state = ctx.find_object(CliState) or CliState()
  overrides = {k: v for k, v in options.items() if v is not None}
  try:
    return Settings(_env_file=state.env_file, **overrides)  # type: ignore[call-arg]
  except ValidationError as e:
    raise click.UsageError("invalid settings:\n%s" % format_errors(e)) from e


def format_errors(error: ValidationError) -> str:
  """One ``  QIRA_NAME: message (got value)`` line per invalid setting."""
  lines = []
  for err in error.errors(include_url=False):
    loc = [str(p) for p in err["loc"]]
    if loc and loc[0] in Settings.model_fields:
      loc[0] = env_names(loc[0])[0]  # name the variable the user sets, not the field
    where = ".".join(loc) or "settings"
    lines.append("  %s: %s (got %r)" % (where, err["msg"], err.get("input")))
  return "\n".join(lines)
