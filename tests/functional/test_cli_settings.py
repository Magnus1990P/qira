"""Functional tests for Task 18: the installed ``qira-core`` script with the new settings.

The script runs as a subprocess (the real console-script entry point ``qira.cli.main:main``),
with a scrubbed environment so the caller's ``QIRA_*`` variables and ``.env`` do not leak in.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import LOOP, REPO

from qira.config import Settings

pytestmark = pytest.mark.functional

QIRA_CORE = os.path.join(os.path.dirname(sys.executable), "qira-core")
_qemu = shutil.which("qemu-x86_64")
_plugin = Settings(_env_file=None).plugin


def _env(**extra):
  """The caller's environment without QIRA_* variables, plus ``extra``."""
  env = {k: v for k, v in os.environ.items() if not k.upper().startswith("QIRA_")}
  env.update(extra)
  return env


def _run(args, cwd, env=None, check=True):
  res = subprocess.run(
    [QIRA_CORE, *args], cwd=cwd, env=env or _env(), capture_output=True, text=True, timeout=120
  )
  if check:
    assert res.returncode == 0, res.stdout + res.stderr
  return res


def test_console_script_is_the_package_entry_point():
  assert os.path.exists(QIRA_CORE), "qira-core not installed in the venv (uv sync)"
  res = subprocess.run(
    [sys.executable, "-m", "qira.cli", "--help"], capture_output=True, text=True, check=True
  )
  for cmd in ("trace", "fork", "info", "show", "config", "clean"):
    assert cmd in res.stdout


@pytest.mark.skipif(_qemu is None, reason="no qemu-x86_64 (enter the devenv shell)")
@pytest.mark.skipif(not os.path.exists(_plugin), reason="libqira.so not built")
@pytest.mark.parametrize("how", ["env-file-option", "environment"])
def test_trace_loop_with_settings_from_env_file(tmp_path, how):
  """``qira-core trace loop`` writes where the settings say: via --env-file or the environment
  (``uv run --env-file .env`` exports the file's variables)."""
  traces = tmp_path / "traces"
  settings = {"QIRA_TRACE_DIR": str(traces), "QIRA_ASM_FILE": str(tmp_path / "asm" / "qira_asm")}
  if how == "env-file-option":
    env_file = tmp_path / "test.env"
    env_file.write_text("".join("%s=%s\n" % kv for kv in settings.items()))
    res = _run(["--env-file", str(env_file), "trace", LOOP], cwd=tmp_path)
  else:
    res = _run(["trace", LOOP], cwd=tmp_path, env=_env(**settings))
  assert "trace 0 written to %s" % (traces / "0") in res.stdout
  assert (traces / "0").stat().st_size > 0
  assert (traces / "0.meta.json").exists()
  assert (tmp_path / "asm").is_dir()  # the asm dir from QIRA_ASM_FILE was created and used


def test_config_show_reports_dotenv_and_environment(tmp_path):
  (tmp_path / ".env").write_text("QIRA_STATIC_CACHE_DIR=/srv/cache\nQIRA_PORT=5000\n")
  res = _run(["config", "show", "--json"], cwd=tmp_path, env=_env(QIRA_PORT="3012"))
  data = json.loads(res.stdout)
  assert data["port"] == {"value": 3012, "source": "environment (QIRA_PORT)"}
  assert data["cache_dir"] == {"value": "/srv/cache", "source": ".env (QIRA_STATIC_CACHE_DIR)"}
  assert data["trace_dir"]["source"] == "default"


def test_config_show_rejects_bad_settings(tmp_path):
  res = _run(["config", "show"], cwd=tmp_path, env=_env(QIRA_HOST="no such host"), check=False)
  assert res.returncode == 2
  assert "QIRA_HOST" in res.stderr


def test_clean_empties_the_configured_dirs(tmp_path):
  traces, cache = tmp_path / "traces", tmp_path / "cache"
  for d in (traces, cache):
    d.mkdir()
    (d / "f").write_text("x")
  env = _env(QIRA_TRACE_DIR=str(traces), QIRA_CACHE_DIR=str(cache), QIRA_ASM_FILE="/nonexistent")
  _run(["clean", "--yes"], cwd=tmp_path, env=env)
  assert traces.is_dir() and cache.is_dir()
  assert not any(traces.iterdir()) and not any(cache.iterdir())


def test_repo_env_example_loads(tmp_path):
  """The documented template is valid: every QIRA_* line in it (commented or not) is a known
  name and its example value loads."""
  from qira.config import env_names

  known = {n for f in Settings.model_fields for n in env_names(f)}
  lines = open(os.path.join(REPO, ".env.example")).read().splitlines()
  values = [ln.lstrip("#").strip() for ln in lines]
  values = [v for v in values if v.startswith("QIRA_") and "=" in v]
  names = {v.partition("=")[0] for v in values}
  assert names <= known, names - known
  assert {env_names(f)[0] for f in Settings.model_fields} <= names  # every field documented
  env_file = tmp_path / "example.env"
  env_file.write_text("\n".join(values) + "\n")
  Settings(_env_file=env_file)
