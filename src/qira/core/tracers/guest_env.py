"""The environment a traced program runs with.

A trace's environment is stored in ``meta.json``, because a fork must rebuild the same initial
stack. The program also sees it, and the plugin's ``<id>_env`` dump holds its first stack page.
So the tracer passes on only the variables the system needs, not the caller's whole shell
environment: tokens, keys and other secrets in that shell never reach the trace files.

Kept by default: :data:`SYSTEM_VARS` and the ``LC_*`` locale variables. ``QIRA_TRACE_ENV``
(comma-separated names) passes more variables through from the caller, and explicit
``NAME=VALUE`` settings (``qira-core trace --env``) are added last.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

#: the variables a program needs to behave as it would on this system: where to find
#: programs and the user's files, who the user is, locale, terminal and time zone.
SYSTEM_VARS = (
  "PATH",
  "HOME",
  "USER",
  "LOGNAME",
  "SHELL",
  "LANG",
  "LANGUAGE",
  "TERM",
  "TZ",
  "TMPDIR",
)


def guest_env(
  environ: Mapping[str, str],
  *,
  passthrough: Iterable[str] = (),
  extra: Mapping[str, str] | None = None,
  cwd: str | None = None,
) -> dict[str, str]:
  """The traced program's environment, built from ``environ`` (the caller's).

  Keeps :data:`SYSTEM_VARS`, ``LC_*`` and the ``passthrough`` names present in ``environ``;
  sets ``PWD`` to ``cwd``; then applies ``extra`` (explicit settings win). Keys are sorted, so
  the same inputs give the same initial stack.
  """
  keep = set(SYSTEM_VARS) | {n for n in passthrough if n}
  env = {k: v for k, v in environ.items() if k in keep or k.startswith("LC_")}
  if cwd is not None:
    env["PWD"] = cwd
  env.update(extra or {})
  return dict(sorted(env.items()))
