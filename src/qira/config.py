"""QIRA settings: one typed, immutable :class:`Settings` for the core, the server and the CLI.

Built with pydantic-settings. Every field is read from a ``QIRA_*`` environment variable or a
``.env`` file; the precedence is CLI option (passed as a keyword) > environment > ``.env`` >
default. The names used since Task 1 (assumption A3: ``QIRA_TRACE_DIR``, ``QIRA_ASM_FILE``,
``QIRA_STATIC_CACHE_DIR``, ``QIRA_TRACER_DIR``, ``QIRA_LIBS_DIR``, ``QIRA_QEMU_PLUGIN``,
``QIRA_TRACE_LIBRARIES``, ``QIRA_TRACE_ENV``) all keep working, as field names or aliases.

The model is flat (one variable per field) rather than nested as first sketched in UPGRADE.md §4:
the A3 names are flat, and pydantic-settings cannot alias a top-level variable to a nested field.

Example:
  >>> s = Settings(_env_file=None, trace_dir="/data/traces")
  >>> s.trace_dir
  PosixPath('/data/traces')
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Any, Literal

from dotenv import dotenv_values
from pydantic import (
  AfterValidator,
  AliasChoices,
  Field,
  PositiveInt,
  field_validator,
  model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Port = Annotated[int, Field(ge=1, le=65535)]
"""A TCP port number."""

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
"""A :mod:`logging` level name."""

_LABEL = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)")


def _check_host(value: str) -> str:
  """Accept an IP address or an RFC 1123 host name (``localhost``, ``devserver-01``).

  Addresses are normalised (``::0`` -> ``::``); names are lower-cased and not resolved (settings
  load without DNS). A name whose last label is all digits is rejected, so a mistyped IPv4
  address such as ``300.1.1.1`` is not taken for a host name.

  Raises:
    ValueError: ``value`` is neither an IP address nor a valid host name.
  """
  try:
    return str(ip_address(value.strip()))
  except ValueError:
    pass
  name = value.strip().rstrip(".").lower()
  labels = name.split(".")
  if (
    not name
    or len(name) > 253
    or not all(_LABEL.fullmatch(label) for label in labels)
    or labels[-1].isdigit()
  ):
    raise ValueError("not an IP address or a valid host name")
  return name


Host = Annotated[str, AfterValidator(_check_host)]
"""An IP address or a DNS host name (RFC 1123), normalised, not resolved."""

ENV_PREFIX = "QIRA_"


def _data_dir() -> Path:
  """The per-user data dir: ``$XDG_DATA_HOME/qira``, else ``~/.local/share/qira``."""
  base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
  return Path(base) / "qira"


def _default_dir(name: str) -> Path:
  """``<name>/`` at the root of a checkout, else in the per-user data dir."""
  checkout = Path(__file__).resolve().parent.parent.parent  # src/qira -> src -> repo
  if (checkout / "tracers").is_dir():
    return checkout / name
  return _data_dir() / name


def _default_plugin(tracer_dir: Path) -> Path:
  """``libqira.so``: the meson ``build/`` output in a checkout, else the installed copy."""
  built = tracer_dir / "qemu-plugin" / "build" / "libqira.so"
  if built.exists():
    return built
  return tracer_dir / "qemu-plugin" / "libqira.so"


def _names(value: Any) -> Any:
  """A comma-separated string as a tuple of names (blanks dropped); other values unchanged."""
  if isinstance(value, str):
    return tuple(n.strip() for n in value.split(",") if n.strip())
  return value


def _aliases(field: str, *legacy: str) -> AliasChoices:
  """Accept ``QIRA_<FIELD>`` plus the ``legacy`` variable names."""
  return AliasChoices(ENV_PREFIX + field.upper(), *legacy)


class Settings(BaseSettings):
  """Immutable QIRA settings (paths, ports, flags), read from ``QIRA_*`` variables.

  Build it with ``Settings()`` (environment + ``.env`` in the working directory), with keyword
  overrides for CLI options, or ``Settings(_env_file=None)`` to ignore ``.env``. Change a copy
  with :meth:`with_overrides`.

  Attributes:
    trace_dir: ``QIRA_TRACE_DIR``: where the numbered traces and their sidecars live.
    asm_file: ``QIRA_ASM_FILE``: where the plugin writes its disassembly (its directory is passed
      to the plugin as ``asm=``).
    cache_dir: ``QIRA_CACHE_DIR`` or ``QIRA_STATIC_CACHE_DIR``: the static analyser's name cache.
    tracer_dir: ``QIRA_TRACER_DIR``: holds ``qemu/qemu-<arch>`` and ``qemu-plugin/``. Default: the
      checkout's ``tracers/``, else ``$XDG_DATA_HOME/qira/tracers``.
    qemu_plugin: ``QIRA_QEMU_PLUGIN``: ``libqira.so``. Default: the meson build in the tracer dir,
      else ``<tracer_dir>/qemu-plugin/libqira.so``.
    libs_dir: ``QIRA_LIBS_DIR``: guest libraries for foreign-arch binaries.
    trace_libraries: ``QIRA_TRACE_LIBRARIES``: also trace shared-library code.
    trace_env: ``QIRA_TRACE_ENV``: extra variable names a traced program inherits, comma-separated
      (see [guest_env][qira.core.tracers.guest_env]).
    host: ``QIRA_HOST``: the address the server binds to: an IP address or a host name
      (``localhost``, ``devserver-01``), resolved when the server binds.
    port: ``QIRA_PORT`` (or ``QIRA_WEB_PORT``): the web/API port.
    socat_port: ``QIRA_SOCAT_PORT``: the port a ``--server`` run listens on; the fork port is
      :attr:`fork_port`, one above it.
    with_static: ``QIRA_WITH_STATIC``: run static analysis when a program is opened.
    cors_origins: ``QIRA_CORS_ORIGINS``: origins allowed to call the API, comma-separated.
    log_level: ``QIRA_LOG_LEVEL``: the logging level name.
    max_runs: ``QIRA_MAX_RUNS``: how many traced runs may execute at once.
  """

  model_config = SettingsConfigDict(
    env_prefix=ENV_PREFIX,
    env_file=".env",
    env_file_encoding="utf-8",
    extra="ignore",
    frozen=True,
    populate_by_name=True,
    validate_default=True,
  )

  trace_dir: Path = Path("/tmp/qira_logs")
  asm_file: Path = Path("/tmp/qira_asm")
  cache_dir: Path = Field(
    default=Path("/tmp/qira_static_cache"),
    validation_alias=_aliases("cache_dir", "QIRA_STATIC_CACHE_DIR"),
  )
  tracer_dir: Path = Field(default_factory=lambda: _default_dir("tracers"))
  qemu_plugin: Path | None = None  # resolved from tracer_dir by _resolve_plugin
  libs_dir: Path = Field(default_factory=lambda: _default_dir("libs"))
  trace_libraries: bool = False
  trace_env: Annotated[tuple[str, ...], NoDecode] = ()

  host: Host = "127.0.0.1"
  port: Port = Field(default=3002, validation_alias=_aliases("port", "QIRA_WEB_PORT"))
  socat_port: Annotated[int, Field(ge=1, le=65534)] = 4000
  with_static: bool = False
  cors_origins: Annotated[tuple[str, ...], NoDecode] = ()
  log_level: LogLevel = "INFO"
  max_runs: PositiveInt = 4

  @field_validator("trace_env", "cors_origins", mode="before")
  @classmethod
  def _split_names(cls, value: Any) -> Any:
    """Read ``A,B`` from the environment as ``("A", "B")``."""
    return _names(value)

  @field_validator("log_level", mode="before")
  @classmethod
  def _upper_level(cls, value: Any) -> Any:
    """Accept ``info`` as well as ``INFO``."""
    return value.strip().upper() if isinstance(value, str) else value

  @field_validator("trace_dir", "asm_file", "cache_dir", "tracer_dir", "libs_dir", "qemu_plugin")
  @classmethod
  def _expand(cls, value: Path | None) -> Path | None:
    """Expand ``~`` so ``QIRA_TRACE_DIR=~/traces`` works as in a shell."""
    return value.expanduser() if value is not None else None

  @model_validator(mode="after")
  def _resolve_plugin(self) -> Settings:
    """Fill :attr:`qemu_plugin` from :attr:`tracer_dir` when it was not set."""
    if self.qemu_plugin is None:
      object.__setattr__(self, "qemu_plugin", _default_plugin(self.tracer_dir))
    return self

  @property
  def plugin(self) -> Path:
    """The resolved ``libqira.so`` path (never ``None``)."""
    assert self.qemu_plugin is not None  # set by _resolve_plugin
    return self.qemu_plugin

  @property
  def fork_port(self) -> int:
    """The port for forks of a ``--server`` run: :attr:`socat_port` + 1."""
    return self.socat_port + 1

  @property
  def bind_host(self) -> str:
    """:attr:`host` for socket APIs (an address or a host name)."""
    return self.host

  def with_overrides(self, **changes: Any) -> Settings:
    """Return a validated copy with some fields replaced (the settings stay immutable).

    Raises:
      pydantic.ValidationError: A new value is invalid.
    """
    data = self.model_dump()
    if "tracer_dir" in changes and "qemu_plugin" not in changes:
      data["qemu_plugin"] = None  # re-derive the plugin from the new tracer dir
    data.update(changes)
    return type(self).model_validate(data)


def env_names(field: str) -> tuple[str, ...]:
  """The environment variable names that set ``field`` (``QIRA_<FIELD>`` first).

  Raises:
    KeyError: ``field`` is not a settings field.
  """
  info = Settings.model_fields[field]
  alias = info.validation_alias
  if isinstance(alias, AliasChoices):
    return tuple(str(a) for a in alias.choices)
  return (ENV_PREFIX + field.upper(),)


def value_sources(
  options: Mapping[str, Any] | None = None,
  env_file: str | os.PathLike[str] | None = ".env",
  environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
  """Where each setting's value comes from, in precedence order.

  Args:
    options: The fields given as CLI options (keyword overrides); ``None`` values are ignored.
    env_file: The ``.env`` file the settings were read with, or ``None``.
    environ: The environment (default: ``os.environ``).

  Returns:
    For each field, ``"option"``, ``"environment (NAME)"``, ``"<env_file> (NAME)"`` or
    ``"default"``.
  """
  given = {k for k, v in (options or {}).items() if v is not None}
  env = {k.upper() for k in (os.environ if environ is None else environ)}
  dotenv: set[str] = set()
  if env_file is not None and os.path.isfile(env_file):
    dotenv = {k.upper() for k, v in dotenv_values(env_file).items() if v is not None}
  out = {}
  for field in Settings.model_fields:
    names = env_names(field)
    in_env = next((n for n in names if n in env), None)
    in_dotenv = next((n for n in names if n in dotenv), None)
    if field in given:
      out[field] = "option"
    elif in_env:
      out[field] = "environment (%s)" % in_env
    elif in_dotenv:
      out[field] = "%s (%s)" % (os.fspath(env_file or ""), in_dotenv)
    else:
      out[field] = "default"
  return out


__all__ = ["Host", "LogLevel", "Port", "Settings", "env_names", "value_sources"]
