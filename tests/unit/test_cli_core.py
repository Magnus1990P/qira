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


def test_trace_missing_binary_errors():
  res = CliRunner().invoke(cli, ["trace", "/no/such/binary"])
  assert res.exit_code != 0  # click validates the path exists
