"""Unit tests for qira.config (QIRA_* env mapping, immutable settings)."""

import dataclasses

import pytest

from qira.config import QiraConfig

pytestmark = pytest.mark.unit


def test_from_env_reads_qira_vars():
  env = {
    "QIRA_TRACE_DIR": "/data/logs",
    "QIRA_ASM_FILE": "/data/asm",
    "QIRA_TRACER_DIR": "/data/tracers",
    "QIRA_QEMU_PLUGIN": "/data/libqira.so",
    "QIRA_TRACE_LIBRARIES": "1",
  }
  c = QiraConfig.from_env(env)
  assert c.trace_file_base == "/data/logs/"  # trailing slash kept (used as a prefix)
  assert c.asm_file == "/data/asm"
  assert c.tracer_dir == "/data/tracers/"
  assert c.qemu_plugin == "/data/libqira.so"
  assert c.trace_libraries is True


def test_from_env_defaults():
  c = QiraConfig.from_env({})
  assert c.trace_file_base == "/tmp/qira_logs/"
  assert c.asm_file == "/tmp/qira_asm"
  assert c.trace_libraries is False
  # the plugin default sits under the tracer dir (the meson build/ copy is preferred when built)
  assert c.qemu_plugin.endswith("libqira.so")
  assert "qemu-plugin" in c.qemu_plugin


def test_immutable_and_with_overrides():
  c = QiraConfig.from_env({})
  with pytest.raises(dataclasses.FrozenInstanceError):
    c.asm_file = "/x"
  c2 = c.with_overrides(asm_file="/x")
  assert c2.asm_file == "/x" and c.asm_file != "/x"


def test_trace_env_names():
  c = QiraConfig.from_env({"QIRA_TRACE_ENV": " FOO, ,BAR "})
  assert c.trace_env == ("FOO", "BAR")
  assert QiraConfig.from_env({}).trace_env == ()
