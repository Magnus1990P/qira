"""Unit tests for the fork/replay plumbing of the QEMU plugin backend (Task 15; no QEMU run)."""

import os

import pytest
from click.testing import CliRunner

from qira.cli import cli
from qira.config import QiraConfig
from qira.core import arch as _arch
from qira.core import log
from qira.core.models import TraceMeta
from qira.core.tracers.qemu_plugin import ForkError, QemuPluginBackend, mods_for

pytestmark = pytest.mark.unit

X64 = _arch.by_name("x86_64")
V, W, M = log.IS_VALID, log.IS_WRITE, log.IS_MEM


@pytest.fixture
def backend(tmp_path, monkeypatch):
  config = QiraConfig.from_env().with_overrides(trace_file_base=str(tmp_path) + "/")
  b = QemuPluginBackend(config)
  monkeypatch.setattr(b, "_find_qemu", lambda target: "/opt/qemu/bin/qemu-" + target)
  return b


# ---- mods_for ---------------------------------------------------------------------------------


def test_register_mod_is_a_W_record_at_clnum_minus_one():
  rdi = X64.register_names.index("RDI")
  out = mods_for(X64, 100, {"rdi": 42}, {})
  assert out == [(rdi * 8, 42, 99, V | W | 64)]


def test_register_mod_value_is_masked_to_the_register_size():
  i386 = _arch.by_name("i386")
  (rec,) = mods_for(i386, 5, {"EAX": -1}, {})
  assert rec[1] == 0xFFFFFFFF and rec[3] == V | W | 32


def test_memory_mod_is_one_S_record_per_byte():
  out = mods_for(X64, 10, {}, {0x601040: b"AB"})
  assert out == [(0x601040, 0x41, 9, V | W | M | 8), (0x601041, 0x42, 9, V | W | M | 8)]


def test_unknown_register_is_rejected():
  with pytest.raises(ForkError, match="no register"):
    mods_for(X64, 10, {"XMM0": 1}, {})


# ---- build_command ----------------------------------------------------------------------------


def test_build_command_runs_without_aslr_and_with_the_seed(backend, monkeypatch):
  monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
  from conftest import LOOP

  cmd = backend.build_command(LOOP, ["a"], 3, seed=1234)
  assert cmd[:2] == ["/usr/bin/setarch", "-R"]
  assert cmd[3:5] == ["-seed", "1234"]
  spec = cmd[cmd.index("-plugin") + 1]
  assert ",run=3," in spec and "parent=" not in spec
  assert cmd[-2:] == [LOOP, "a"]


def test_build_command_fork_arguments(backend):
  from conftest import LOOP

  cmd = backend.build_command(LOOP, [], 4, seed=1, parent=2, start_clnum=50)
  spec = cmd[cmd.index("-plugin") + 1]
  assert spec.endswith(",parent=2,start_clnum=50")


def test_build_command_without_setarch_still_works(backend, monkeypatch):
  monkeypatch.setattr(QemuPluginBackend, "_no_aslr_prefix", staticmethod(lambda: []))
  from conftest import LOOP

  assert backend.build_command(LOOP, [], 0)[0] == "/opt/qemu/bin/qemu-x86_64"


# ---- fork_at refusals (checked before anything runs) ------------------------------------------


def _parent(tmp_path, *, replay=True, seed=1, max_clnum=149, binary=None, sha1=None):
  from conftest import LOOP

  from qira.core.tracers.qemu_plugin import _sha1

  binary = binary or LOOP
  hdr_changes: list = []
  log.write_log(str(tmp_path / "0"), hdr_changes)
  with open(tmp_path / "0", "r+b") as f:  # set max_clnum in the header
    f.seek(4)
    f.write(max_clnum.to_bytes(4, "little"))
  if replay:
    log.write_log(str(tmp_path / "0_replay"), [])
  TraceMeta(
    tracer="qemu-plugin",
    arch="x86_64",
    register_names=list(X64.register_names),
    register_size=8,
    big_endian=False,
    binary_path=binary,
    binary_sha1=sha1 or _sha1(binary),
    env={} if seed is not None else None,
    seed=seed,
  ).save(tmp_path / "0.meta.json")


def test_fork_without_meta_is_refused(backend):
  with pytest.raises(ForkError, match="no meta.json"):
    backend.fork_at(0, 10)


def test_fork_without_replay_record_is_refused(backend, tmp_path):
  _parent(tmp_path, replay=False)
  with pytest.raises(ForkError, match="_replay"):
    backend.fork_at(0, 10)


def test_fork_of_a_trace_without_seed_is_refused(backend, tmp_path):
  _parent(tmp_path, seed=None)
  with pytest.raises(ForkError, match="seed"):
    backend.fork_at(0, 10)


@pytest.mark.parametrize("clnum", [0, 150])
def test_fork_outside_the_trace_is_refused(backend, tmp_path, clnum):
  _parent(tmp_path)
  with pytest.raises(ForkError, match="outside"):
    backend.fork_at(0, clnum)


def test_fork_of_a_changed_binary_is_refused(backend, tmp_path):
  _parent(tmp_path, sha1="0" * 40)
  with pytest.raises(ForkError, match="changed"):
    backend.fork_at(0, 10)


# ---- CLI --------------------------------------------------------------------------------------


def test_fork_command_is_registered():
  res = CliRunner().invoke(cli, ["fork", "--help"])
  assert res.exit_code == 0
  assert "--reg" in res.output and "--mem" in res.output


def test_fork_command_rejects_malformed_edits(tmp_path):
  res = CliRunner().invoke(cli, ["fork", "0", "5", "--reg", "RAX", "--trace-dir", str(tmp_path)])
  assert res.exit_code != 0 and "NAME=VALUE" in res.output


def test_fork_command_reports_fork_errors(tmp_path):
  res = CliRunner().invoke(cli, ["fork", "0", "5", "--trace-dir", str(tmp_path)])
  assert res.exit_code != 0 and "no meta.json" in res.output
  assert not os.path.exists(tmp_path / "1")  # nothing was run
