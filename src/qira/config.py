"""QIRA settings as a plain, immutable object (no module-level mutable globals).

A carry-over of the ``QIRA_*`` environment mapping from ``middleware/qira_config.py``, plus the
new ``QIRA_TRACE_ENV`` (variable names a traced program inherits), built once with
:meth:`QiraConfig.from_env`. This is a stub: Stage 2 replaces it with
pydantic-settings (the field names stay valid as aliases). The legacy module kept everything as
module globals that ``qira.py`` mutated at runtime; here callers construct a config and pass it in.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _dir(value: str) -> str:
  """Normalise a directory used as a path prefix, keeping a trailing separator."""
  return os.path.join(value, "")


def _data_dir(environ: dict[str, str]) -> str:
  """The per-user data dir: ``$XDG_DATA_HOME/qira``, else ``~/.local/share/qira``."""
  base = environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
  return os.path.join(base, "qira")


def _default_dir(name: str, environ: dict[str, str]) -> str:
  """``<name>/`` next to the package in a checkout, else in the per-user data dir."""
  pkgdir = Path(__file__).resolve().parent  # src/qira
  checkout = pkgdir.parent.parent  # repo root (src/qira -> src -> repo)
  if (checkout / "tracers").is_dir():
    return str(checkout / name)
  return os.path.join(_data_dir(environ), name)


def _default_plugin(tracer_dir: str) -> str:
  """``libqira.so``: the meson ``build/`` output in a checkout, else the installed copy."""
  pdir = os.path.join(tracer_dir, "qemu-plugin")
  built = os.path.join(pdir, "build", "libqira.so")
  if os.path.exists(built):
    return built
  return os.path.join(pdir, "libqira.so")


@dataclass(frozen=True)
class QiraConfig:
  """Immutable QIRA settings (paths, ports, flags).

  Attributes:
    trace_file_base: ``QIRA_TRACE_DIR``, the directory prefix for ``<id>``, ``<id>_strace``, ...
    asm_file: ``QIRA_ASM_FILE``, where the plugin writes the disassembly.
    tracer_dir: ``QIRA_TRACER_DIR``, holds ``qemu/qemu-<arch>`` and the plugin.
    qemu_plugin: ``QIRA_QEMU_PLUGIN``, the path to ``libqira.so``.
    libs_dir: ``QIRA_LIBS_DIR``.
    static_cache_dir: ``QIRA_STATIC_CACHE_DIR``, the static analyser's name cache.
    trace_libraries: ``QIRA_TRACE_LIBRARIES``, also trace shared-library code.
    trace_env: ``QIRA_TRACE_ENV``, extra variable names a traced program inherits (see
      [guest_env][qira.core.tracers.guest_env]).
    web_port: The web UI port.
    socat_port: The legacy socat port.
  """

  trace_file_base: str  # QIRA_TRACE_DIR, dir prefix for <id>, <id>_strace, …
  asm_file: str  # QIRA_ASM_FILE
  tracer_dir: str  # QIRA_TRACER_DIR, holds qemu/qemu-<arch> and the plugin
  qemu_plugin: str  # QIRA_QEMU_PLUGIN, path to libqira.so
  libs_dir: str  # QIRA_LIBS_DIR
  static_cache_dir: str  # QIRA_STATIC_CACHE_DIR
  trace_libraries: bool = False
  # QIRA_TRACE_ENV: extra variable names a traced program inherits (see core/tracers/guest_env)
  trace_env: tuple[str, ...] = ()
  web_port: int = 3002
  socat_port: int = 4000

  @classmethod
  def from_env(cls, environ: dict[str, str] | None = None) -> QiraConfig:
    """Build a config from ``QIRA_*`` environment variables (defaults match the legacy ones)."""
    env = dict(os.environ if environ is None else environ)
    tracer_dir = _dir(env.get("QIRA_TRACER_DIR") or _default_dir("tracers", env))
    default_trace = "c:/qiratmp" if os.name == "nt" else "/tmp/qira_logs/"
    return cls(
      trace_file_base=_dir(env.get("QIRA_TRACE_DIR") or default_trace),
      asm_file=env.get("QIRA_ASM_FILE") or "/tmp/qira_asm",
      tracer_dir=tracer_dir,
      qemu_plugin=(env.get("QIRA_QEMU_PLUGIN") or _default_plugin(tracer_dir)),
      libs_dir=_dir(env.get("QIRA_LIBS_DIR") or _default_dir("libs", env)),
      static_cache_dir=_dir(env.get("QIRA_STATIC_CACHE_DIR") or "/tmp/qira_static_cache/"),
      trace_libraries=_env_bool(env.get("QIRA_TRACE_LIBRARIES")),
      trace_env=_env_names(env.get("QIRA_TRACE_ENV")),
    )

  def with_overrides(self, **changes: object) -> QiraConfig:
    """Return a copy with some fields replaced (config stays immutable)."""
    from dataclasses import replace

    return replace(self, **changes)  # type: ignore[arg-type]


def _env_bool(value: str | None) -> bool:
  """True for ``1``/``true``/``yes``/``on`` (any case, surrounding space ignored)."""
  return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _env_names(value: str | None) -> tuple[str, ...]:
  """A comma-separated list of names as a tuple (blanks dropped)."""
  return tuple(n.strip() for n in (value or "").split(",") if n.strip())
