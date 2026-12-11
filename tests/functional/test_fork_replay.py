"""Functional tests for fork/replay on the QEMU plugin tracer (Task 15).

They trace ``tests/fixtures/bin/<arch>/forktest`` (reads one byte from stdin with ``read`` and
two with ``fread`` -- one ``readv`` of two iovecs in musl -- then forks; each process writes the
three bytes + 'P'/'C', the child exits 3) and check:

* a guest ``fork()`` gives the child process its own trace (lineage in the header + meta.json);
* fork-at-clnum replays the parent exactly up to the fork point (stdin comes from the parent's
  record, not the child's) and then runs live;
* register and memory edits applied at the fork point change what the child does.

Skipped unless the devenv shell's qemu and the built plugin are present.
"""

import json
import os
import shutil
import subprocess

import pytest
from click.testing import CliRunner
from conftest import FIXTURES

from qira.cli import cli
from qira.config import QiraConfig
from qira.core import log
from qira.core.models import TraceMeta
from qira.core.threads import read_thread_events, read_tidmap
from qira.core.trace import TraceStore
from qira.core.tracers.qemu_plugin import QemuPluginBackend

FORKTEST = os.path.join(FIXTURES, "bin", "x86_64", "forktest")
_plugin = QiraConfig.from_env().qemu_plugin

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(not os.path.exists(_plugin), reason="libqira.so not built"),
  pytest.mark.skipif(shutil.which("setarch") is None, reason="no setarch (util-linux)"),
]
needs_qemu_x86_64 = pytest.mark.skipif(
  shutil.which("qemu-x86_64") is None, reason="no qemu-x86_64 (enter the devenv shell)"
)


def _backend(tmp_path):
  config = QiraConfig.from_env().with_overrides(
    trace_file_base=str(tmp_path) + "/", asm_file=str(tmp_path / "asm")
  )
  return QemuPluginBackend(config)


def _records(tmp_path, rid):
  with open(tmp_path / str(rid), "rb") as f:
    return log.read_log(f)


def _header(tmp_path, rid):
  with open(tmp_path / str(rid), "rb") as f:
    return log.read_header(f)


def _syscalls(tmp_path, rid):
  with open(tmp_path / ("%d_syscalls.jsonl" % rid)) as f:
    return [json.loads(line) for line in f if line.strip()]


def _first(syscalls, *names):
  return next(s for s in syscalls if s["name"] in names)


def _outputs(out):
  """The 4-byte lines the processes wrote, sorted (parent and child interleave)."""
  return sorted(out[i : i + 4] for i in range(0, len(out), 4))


def _pcs(records):
  return [(clnum, addr) for addr, _, clnum, flags in records if log.flag_to_type(flags) == "I"]


def _trace_parent(tmp_path, stdin=b"ABC"):
  """Trace forktest with ``stdin`` as its input; returns the backend and the result."""
  backend = _backend(tmp_path)
  stdin_file = tmp_path / "stdin"
  stdin_file.write_bytes(stdin)
  with open(stdin_file, "rb") as f:
    result = backend.trace(FORKTEST, stdin=f, seed=1234)
  return backend, result


@pytest.fixture
def parent(tmp_path, capfd):
  backend, result = _trace_parent(tmp_path)
  out = capfd.readouterr().out
  return backend, result, out


# ---- environment ------------------------------------------------------------------------------


@needs_qemu_x86_64
def test_shell_secrets_stay_out_of_the_trace(tmp_path, monkeypatch):
  monkeypatch.setenv("QIRA_TEST_TOKEN", "tok-do-not-store")
  monkeypatch.setenv("LANG", "C.UTF-8")
  backend = _backend(tmp_path)
  result = backend.trace(
    FORKTEST, stdin=subprocess.DEVNULL, seed=1, env_extra={"QIRA_TEST_SET": "chosen"}
  )
  meta = TraceMeta.load(str(tmp_path / ("%d.meta.json" % result.run_id)))
  assert meta.env is not None
  assert "QIRA_TEST_TOKEN" not in meta.env
  assert (meta.env["LANG"], meta.env["QIRA_TEST_SET"]) == ("C.UTF-8", "chosen")
  assert meta.env["PWD"] == meta.cwd
  for f in tmp_path.iterdir():  # meta.json, the _env stack dump, every other trace file
    if f.is_file():
      assert b"tok-do-not-store" not in f.read_bytes(), f.name
  assert b"QIRA_TEST_SET=chosen" in (tmp_path / ("%d_env" % result.run_id)).read_bytes()


@needs_qemu_x86_64
def test_trace_env_passes_a_named_variable(tmp_path, monkeypatch):
  monkeypatch.setenv("QIRA_TEST_PASS", "wanted")
  backend = QemuPluginBackend(
    _backend(tmp_path).config.with_overrides(trace_env=("QIRA_TEST_PASS",))
  )
  result = backend.trace(FORKTEST, stdin=subprocess.DEVNULL, seed=1)
  assert result.meta.env is not None and result.meta.env["QIRA_TEST_PASS"] == "wanted"


# ---- guest fork() -----------------------------------------------------------------------------


@needs_qemu_x86_64
class TestGuestFork:
  def test_child_process_gets_its_own_trace(self, tmp_path, parent):
    _, result, out = parent
    assert _outputs(out) == ["ABCC", "ABCP"]  # both processes wrote
    assert result.run_id == 0 and result.forks == (1,)

    fork_sc = _first(_syscalls(tmp_path, 0), "fork", "clone", "vfork")
    child = _header(tmp_path, 1)
    assert child.parent_id == 0
    assert child.first_clnum == fork_sc["clnum"]  # the child starts where the parent forked
    assert _header(tmp_path, 0).parent_id == -1

    meta = TraceMeta.load(tmp_path / "1.meta.json")
    assert (meta.parent_id, meta.start_clnum) == (0, fork_sc["clnum"])
    assert TraceStore(str(tmp_path)).forks_of(0) == [1]

  def test_child_trace_holds_the_history_before_the_fork(self, tmp_path, parent):
    start = _header(tmp_path, 1).first_clnum
    p, c = _records(tmp_path, 0), _records(tmp_path, 1)
    assert [r for r in c if r[2] < start] == [r for r in p if r[2] < start]

  def test_each_process_records_its_own_syscalls(self, tmp_path, parent):
    p, c = _syscalls(tmp_path, 0), _syscalls(tmp_path, 1)
    fork_p = _first(p, "fork", "clone", "vfork")
    fork_c = [s for s in c if s["name"] == fork_p["name"]][-1]
    assert fork_p["ret"] > 0 and fork_c["ret"] == 0  # the child sees fork() == 0
    assert _first(c, "exit_group", "exit")["args"][0] == 3
    assert _first(p, "exit_group", "exit")["args"][0] == 0
    assert any(s["name"] == "wait4" for s in p) and not any(s["name"] == "wait4" for s in c)

  def test_child_trace_has_its_own_thread(self, tmp_path, parent):
    # Task 16: the child copies the parent's thread history, then runs as a new thread
    start = _header(tmp_path, 1).first_clnum
    [main] = read_thread_events(str(tmp_path / "0_threads.jsonl"))[:1]
    events = read_thread_events(str(tmp_path / "1_threads.jsonl"))
    fork = next(e for e in events if e.event == "fork")
    assert (fork.parent_tid, fork.clnum) == (main.tid, start) and fork.tid != main.tid
    assert read_tidmap(str(tmp_path / "1_tidmap")) == [(0, main.tid), (start + 1, fork.tid)]
    assert read_tidmap(str(tmp_path / "0_tidmap")) == [(0, main.tid)]
    assert [e.tid for e in events if e.event == "exit"] == [fork.tid]


# ---- fork-at-clnum ----------------------------------------------------------------------------


@needs_qemu_x86_64
class TestForkAtClnum:
  def test_replays_the_parent_up_to_the_fork_point(self, tmp_path, parent, capfd):
    backend, _, _ = parent
    readv_sc = _first(_syscalls(tmp_path, 0), "readv")
    start = readv_sc["clnum"] + 1  # after both reads, before the guest fork

    result = backend.fork_at(0, start)  # stdin is /dev/null: "ABC" must come from the replay
    out = capfd.readouterr().out
    assert _outputs(out) == ["ABCC", "ABCP"]

    rid = result.run_id
    assert rid == 2 and result.forks == (3,)  # its own fork() ran live: a grandchild trace
    hdr = _header(tmp_path, rid)
    assert (hdr.parent_id, hdr.first_clnum) == (0, start)
    assert (result.meta.parent_id, result.meta.start_clnum) == (0, start)

    p, c = _records(tmp_path, 0), _records(tmp_path, rid)
    assert [r for r in c if r[2] < start - 1] == [r for r in p if r[2] < start - 1]
    assert _pcs(c) == _pcs(p)  # no edits: the same path after the fork point too
    assert _first(_syscalls(tmp_path, rid), "read")["ret"] == 1  # replayed, not EOF
    assert _first(_syscalls(tmp_path, rid), "readv")["ret"] == 2

  def test_reads_after_the_fork_point_use_the_new_stdin(self, tmp_path, parent, capfd):
    backend, _, _ = parent
    read_sc = _first(_syscalls(tmp_path, 0), "read")
    stdin = tmp_path / "new-stdin"
    stdin.write_bytes(b"XYZ")  # a regular file, like the parent's: must not be read before the fork
    with open(stdin, "rb") as f:  # fork between the read (replayed) and the readv (live)
      backend.fork_at(0, read_sc["clnum"] + 1, stdin=f)
    assert _outputs(capfd.readouterr().out) == ["AXYC", "AXYP"]

  def test_fork_after_the_guest_fork_replays_it_without_forking(self, tmp_path, parent, capfd):
    backend, _, _ = parent
    fork_sc = _first(_syscalls(tmp_path, 0), "fork", "clone", "vfork")
    result = backend.fork_at(0, fork_sc["clnum"] + 1)
    assert capfd.readouterr().out == "ABCP"  # only the parent's path, and only its live write
    assert result.forks == ()
    assert _first(_syscalls(tmp_path, result.run_id), fork_sc["name"])["ret"] == fork_sc["ret"]

  def test_register_edit_is_applied_at_the_fork_point(self, tmp_path, parent):
    backend, _, _ = parent
    exit_sc = _first(_syscalls(tmp_path, 0), "exit_group")
    last = _header(tmp_path, 0).max_clnum  # the exit_group syscall instruction
    assert exit_sc["clnum"] == last

    result = backend.fork_at(0, last, registers={"RDI": 42})
    rid = result.run_id
    assert _first(_syscalls(tmp_path, rid), "exit_group")["args"][0] == 42
    rdi = result.meta.register_names.index("RDI") * 8
    writes = [r for r in _records(tmp_path, rid) if r[0] == rdi and log.flag_to_type(r[3]) == "W"]
    assert (rdi, 42, last - 1) == writes[-1][:3]  # the edit is in the log at clnum - 1

  def test_memory_edit_is_applied_at_the_fork_point(self, tmp_path, parent, capfd):
    backend, _, _ = parent
    read_sc = _first(_syscalls(tmp_path, 0), "read")
    buf = read_sc["args"][1]  # where the program keeps the byte read(2) got
    stdin = tmp_path / "new-stdin"
    stdin.write_bytes(b"BC")  # the fread after the fork point runs live
    with open(stdin, "rb") as f:  # (right after the read: later the byte is in a register)
      backend.fork_at(0, read_sc["clnum"] + 1, memory={buf: b"Z"}, stdin=f)
    assert _outputs(capfd.readouterr().out) == ["ZBCC", "ZBCP"]

  def test_cli_fork_with_a_register_edit(self, tmp_path, parent):
    last = _header(tmp_path, 0).max_clnum
    res = CliRunner().invoke(
      cli, ["fork", "0", str(last), "--reg", "RDI=7", "--trace-dir", str(tmp_path)]
    )
    assert res.exit_code == 0, res.output
    assert "fork of trace 0 at clnum %d" % last in res.output
    assert _first(_syscalls(tmp_path, 2), "exit_group")["args"][0] == 7


# ---- other arches -----------------------------------------------------------------------------


AARCH64_FORKTEST = os.path.join(FIXTURES, "bin", "aarch64", "forktest")


@pytest.mark.skipif(shutil.which("qemu-aarch64") is None, reason="no qemu-aarch64 (devenv shell)")
@pytest.mark.skipif(not os.path.exists(AARCH64_FORKTEST), reason="aarch64 forktest not built")
def test_aarch64_clone_fork_and_replay(tmp_path):
  """aarch64 has no fork syscall: musl forks with clone(SIGCHLD), which must count as a fork."""
  backend = _backend(tmp_path)
  result = backend.trace(AARCH64_FORKTEST, stdin=subprocess.DEVNULL, seed=5)
  assert result.forks == (1,)
  clone = _first(_syscalls(tmp_path, 0), "clone")
  assert _header(tmp_path, 1).first_clnum == clone["clnum"]

  forked = backend.fork_at(0, clone["clnum"] + 1, registers={"X0": 0})
  # the clone is replayed as the parent; X0 := 0 then makes it take the child's branch
  assert _first(_syscalls(tmp_path, forked.run_id), "exit_group")["args"][0] == 3
