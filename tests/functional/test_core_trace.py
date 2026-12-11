"""Functional tests for the core trace path: qemu_plugin backend + core.db.

Two levels:
- opening the committed golden `loop` trace through core.db with an arch fallback (qiradb only,
  no qemu) — runs in CI;
- capturing `loop` live with the QEMU plugin backend and reading it back via meta.json — skipped
  unless the devenv shell's qemu + the built plugin are present.
"""

import os
import shutil

import pytest
from conftest import FIXTURES, LOOP

from qira.config import QiraConfig
from qira.core import db
from qira.core.tracers.qemu_plugin import QemuPluginBackend

pytestmark = pytest.mark.functional

GOLDEN_LOOP = os.path.join(FIXTURES, "golden", "loop")
_qemu = shutil.which("qemu-x86_64")
_plugin = QiraConfig.from_env().qemu_plugin


def test_open_golden_loop_with_arch_fallback():
  """core.db opens a committed trace that has no meta.json, using the arch fallback."""
  t = db.open_trace(GOLDEN_LOOP, 0, arch="x86_64")
  assert t.maxclnum() == 149  # the Task 2 headline (149 instructions)
  regs = t.registers(t.maxclnum() - 1)
  # 26 named registers: 16 GPRs + RIP + EFLAGS + 6 segment selectors + FS_BASE/GS_BASE
  # (Task 11b widened x86_64; the 4 lazy-flag padding slots are unnamed and dropped)
  assert "RIP" in regs and len(regs) == 26
  assert {"EFLAGS", "FS_BASE", "CS"} <= regs.keys()


def test_open_without_meta_or_arch_raises(tmp_path):
  # a bare log with neither meta.json nor an arch fallback is ambiguous
  shutil.copy(os.path.join(GOLDEN_LOOP, "0"), tmp_path / "0")
  with pytest.raises(ValueError):
    db.open_trace(str(tmp_path), 0)


@pytest.mark.skipif(_qemu is None, reason="no qemu-x86_64 (enter the devenv shell)")
@pytest.mark.skipif(not os.path.exists(_plugin), reason="libqira.so not built")
def test_capture_and_read_back_via_meta(tmp_path):
  """qira trace loop writes a trace + meta.json that core.db opens via the meta alone."""
  config = QiraConfig.from_env().with_overrides(
    trace_file_base=str(tmp_path) + "/", asm_file=str(tmp_path / "asm")
  )
  result = QemuPluginBackend(config).trace(LOOP)

  assert result.run_id == 0
  assert os.path.exists(result.log_path)
  assert os.path.exists(os.path.join(str(tmp_path), "0.meta.json"))
  meta = result.meta
  assert meta.arch == "x86_64"
  assert meta.register_size == 8 and meta.register_count == 30  # Task 11b widened x86_64
  assert meta.tracer == "qemu-plugin"
  assert meta.qemu_version and meta.qemu_version.startswith("11.")

  # open with NO arch argument: the register layout must come from meta.json
  t = db.open_trace(str(tmp_path), 0)
  assert t.arch.name == "x86_64"
  assert t.maxclnum() == 149
  assert "RIP" in t.registers(t.maxclnum() - 1)
