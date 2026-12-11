"""Unit tests for the qira.cli wiring (no qemu; click in-process)."""

import pytest
from click.testing import CliRunner

from qira.cli import cli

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
  for cmd in ("trace", "info", "show"):
    assert cmd in res.output


def test_info_on_elf(tmp_path):
  from conftest import LOOP

  res = CliRunner().invoke(cli, ["info", LOOP])
  assert res.exit_code == 0, res.output
  assert "arch=x86_64" in res.output
  assert "format=elf" in res.output
  assert "functions=" in res.output
