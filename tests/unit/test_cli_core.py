"""Unit tests for the qira.cli package (no qemu; click in-process)."""

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner
from conftest import LOOP

from qira.cli.main import cli

pytestmark = pytest.mark.unit


def test_trace_help_lists_the_command():
  res = CliRunner().invoke(cli, ["--help"])
  assert res.exit_code == 0
  assert "trace" in res.output


def test_trace_command_help():
  res = CliRunner().invoke(cli, ["trace", "--help"])
  assert res.exit_code == 0
  assert "--trace-dir" in res.output
  assert "--asm" in res.output
  assert "--env" in res.output


def test_trace_env_needs_name_equals_value():
  from conftest import LOOP

  res = CliRunner().invoke(cli, ["trace", "--env", "NOEQUALS", LOOP])
  assert res.exit_code != 0 and "NAME=VALUE" in res.output


def test_trace_missing_binary_errors():
  res = CliRunner().invoke(cli, ["trace", "/no/such/binary"])
  assert res.exit_code != 0  # click validates the path exists


def test_commands_are_registered():
  res = CliRunner().invoke(cli, ["--help"])
  assert res.exit_code == 0
  for cmd in ("trace", "fork", "info", "show", "config", "clean"):
    assert cmd in res.output


def test_info_on_elf(tmp_path):
  from conftest import LOOP

  res = CliRunner().invoke(cli, ["info", LOOP])
  assert res.exit_code == 0, res.output
  assert "arch=x86_64" in res.output
  assert "format=elf" in res.output
  assert "functions=" in res.output


@pytest.fixture
def no_qira_env(monkeypatch, tmp_path):
  """No QIRA_* variables, and a working dir without a .env."""
  for name in list(os.environ):
    if name.upper().startswith("QIRA_"):
      monkeypatch.delenv(name)
  monkeypatch.chdir(tmp_path)
  return tmp_path


def test_config_show_lists_values_and_sources(no_qira_env, monkeypatch):
  (no_qira_env / "my.env").write_text("QIRA_STATIC_CACHE_DIR=/from/dotenv\n")
  monkeypatch.setenv("QIRA_PORT", "3012")
  res = CliRunner().invoke(cli, ["--env-file", "my.env", "config", "show"])
  assert res.exit_code == 0, res.output
  lines = {line.split("=")[0].strip(): line for line in res.output.splitlines()}
  assert "3012" in lines["QIRA_PORT"] and "[environment (QIRA_PORT)]" in lines["QIRA_PORT"]
  assert "/from/dotenv" in lines["QIRA_CACHE_DIR"]
  assert "[my.env (QIRA_STATIC_CACHE_DIR)]" in lines["QIRA_CACHE_DIR"]
  assert lines["QIRA_TRACE_DIR"].endswith("/tmp/qira_logs  [default]")
  assert set(lines) >= {"QIRA_HOST", "QIRA_SOCAT_PORT", "QIRA_MAX_RUNS", "QIRA_LOG_LEVEL"}


def test_config_show_json(no_qira_env):
  (no_qira_env / ".env").write_text("QIRA_MAX_RUNS=2\n")  # the default --env-file
  res = CliRunner().invoke(cli, ["config", "show", "--json"])
  assert res.exit_code == 0, res.output
  data = json.loads(res.output)
  assert data["max_runs"] == {"value": 2, "source": ".env (QIRA_MAX_RUNS)"}
  assert data["port"] == {"value": 3002, "source": "default"}
  assert data["trace_env"]["value"] == []


def test_empty_env_file_option_reads_none(no_qira_env):
  (no_qira_env / ".env").write_text("QIRA_MAX_RUNS=2\n")
  res = CliRunner().invoke(cli, ["--env-file", "", "config", "show", "--json"])
  assert json.loads(res.output)["max_runs"] == {"value": 4, "source": "default"}


def test_invalid_setting_is_a_usage_error(no_qira_env, monkeypatch):
  monkeypatch.setenv("QIRA_PORT", "99999")
  res = CliRunner().invoke(cli, ["config", "show"])
  assert res.exit_code == 2
  assert "invalid settings" in res.output
  assert "QIRA_PORT: Input should be less than or equal to 65535 (got '99999')" in res.output


def _clean_setup(root: Path, monkeypatch):
  traces, cache, asm = root / "traces", root / "cache", root / "asm"
  (traces / "sub").mkdir(parents=True)
  (traces / "0").write_bytes(b"x")
  (traces / "sub" / "f").write_bytes(b"x")
  cache.mkdir()
  (cache / "abc.json").write_text("{}")
  asm.write_text("disasm")
  monkeypatch.setenv("QIRA_TRACE_DIR", str(traces))
  monkeypatch.setenv("QIRA_CACHE_DIR", str(cache))
  monkeypatch.setenv("QIRA_ASM_FILE", str(asm))
  return traces, cache, asm


def test_clean_empties_but_keeps_the_dirs(no_qira_env, monkeypatch):
  traces, cache, asm = _clean_setup(no_qira_env, monkeypatch)
  res = CliRunner().invoke(cli, ["clean", "--yes"])
  assert res.exit_code == 0, res.output
  assert traces.is_dir() and list(traces.iterdir()) == []
  assert cache.is_dir() and list(cache.iterdir()) == []
  assert asm.is_file() and asm.read_text() == ""
  assert "emptied %s (2 entries)" % traces in res.output


def test_clean_asks_first(no_qira_env, monkeypatch):
  traces, _, _ = _clean_setup(no_qira_env, monkeypatch)
  res = CliRunner().invoke(cli, ["clean"], input="n\n")
  assert res.exit_code == 1  # aborted
  assert (traces / "0").exists()


def test_clean_trace_dir_option_and_missing_dirs(no_qira_env, monkeypatch):
  monkeypatch.setenv("QIRA_CACHE_DIR", str(no_qira_env / "nocache"))
  monkeypatch.setenv("QIRA_ASM_FILE", str(no_qira_env / "noasm"))
  other = no_qira_env / "other"
  other.mkdir()
  (other / "1").write_bytes(b"x")
  res = CliRunner().invoke(cli, ["clean", "-y", "--trace-dir", str(other)])
  assert res.exit_code == 0, res.output
  assert list(other.iterdir()) == []
  assert "(0 entries)" in res.output  # the missing cache dir is skipped, not created
  assert not (no_qira_env / "nocache").exists()


@pytest.mark.parametrize("target", ["/", "~"])
def test_clean_refuses_root_and_home(no_qira_env, monkeypatch, target):
  monkeypatch.setenv("HOME", str(no_qira_env))
  monkeypatch.setenv("QIRA_TRACE_DIR", target)
  res = CliRunner().invoke(cli, ["clean", "--yes"])
  assert res.exit_code == 1 and "refusing to empty" in res.output
  assert (no_qira_env).is_dir()


# ---- trace --server (Task 22) -------------------------------------------------------------
def test_trace_server_options_need_server():
  res = CliRunner().invoke(cli, ["--env-file", "", "trace", "--socat-port", "4010", LOOP])
  assert res.exit_code == 2 and "need --server" in res.output


def test_trace_server_passes_the_settings_to_the_server(monkeypatch):
  from qira.cli import trace as trace_mod

  seen = {}

  async def fake_serve(config, binary, args, extra):
    seen.update(port=config.socat_port, fork=config.fork_port, host=config.host)
    seen.update(binary=binary, args=args, extra=extra)
    raise KeyboardInterrupt  # what Ctrl-C does inside asyncio.run

  monkeypatch.setattr(trace_mod, "_serve", fake_serve)
  res = CliRunner().invoke(
    cli,
    [
      "--env-file",
      "",
      "trace",
      "-s",
      "--socat-port",
      "4010",
      "--host",
      "localhost",
      "--env",
      "A=1",
      LOOP,
      "x",
    ],
  )
  assert res.exit_code == 0, res.output
  assert "server stopped" in res.output
  assert seen == {
    "port": 4010,
    "fork": 4011,
    "host": "localhost",
    "binary": LOOP,
    "args": ["x"],
    "extra": {"A": "1"},
  }


def test_trace_server_rejects_a_bad_port():
  res = CliRunner().invoke(cli, ["--env-file", "", "trace", "-s", "--socat-port", "70000", LOOP])
  assert res.exit_code == 2 and "QIRA_SOCAT_PORT" in res.output
