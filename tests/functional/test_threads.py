"""Functional tests for multithreaded programs on the QEMU plugin tracer (Task 16).

They trace ``tests/fixtures/bin/<arch>/threads`` (the main thread starts two pthreads, then all
three call ``work(seed)`` with seeds 0x1000 / 0x2000 / 0x3000, and the main thread joins both)
and check, through the plugin's sidecars, qiradb and ``qira.core``:

* the thread count, and that each spawn clnum is a ``clone`` return in ``_strace`` whose value is
  the new thread's tid;
* per-thread register values: at ``work``'s first instruction each thread's first-argument
  register holds its own seed, while the process-wide view shows whichever thread wrote last;
* every record of the (interleaved, partly out-of-order) log is found by its clnum;
* thread exits, the thread list in ``qira.core``, and the per-thread instruction flow;
* a one-thread program is one thread.

Skipped unless the devenv shell's qemu and the built plugin are present.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest
from conftest import FIXTURES

from qira.config import QiraConfig
from qira.core import log
from qira.core.program import Program
from qira.core.threads import TidMap, read_thread_events
from qira.core.tracers.qemu_plugin import QemuPluginBackend

_plugin = QiraConfig.from_env().qemu_plugin
SEEDS = [0x1000, 0x2000, 0x3000]  # main thread, first pthread, second pthread

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(not os.path.exists(_plugin), reason="libqira.so not built"),
  pytest.mark.skipif(shutil.which("setarch") is None, reason="no setarch (util-linux)"),
]


def _binary(arch):
  return os.path.join(FIXTURES, "bin", arch, "threads")


def _config(tmp_path):
  return QiraConfig.from_env().with_overrides(
    trace_file_base=str(tmp_path) + "/", asm_file=str(tmp_path / "asm")
  )


def _trace(tmp_path, arch):
  """Trace the fixture; returns the trace and the address of work() (the fixture prints it)."""
  if shutil.which("qemu-%s" % arch) is None:
    pytest.skip("no qemu-%s (enter the devenv shell)" % arch)
  # a plain run prints work()'s address (static, not PIE: the same in the traced run)
  text = subprocess.run(
    ["qemu-%s" % arch, _binary(arch)], capture_output=True, text=True, check=True, timeout=60
  ).stdout
  assert text.endswith("ok\n"), text
  m = re.match(r"work ([0-9a-f]+)\n", text)
  assert m is not None, text
  work = int(m.group(1), 16)
  result = QemuPluginBackend(_config(tmp_path)).trace(
    _binary(arch), stdin=subprocess.DEVNULL, seed=7
  )
  return Program(_binary(arch), config=_config(tmp_path)).open_trace(result.run_id), work


@pytest.fixture(scope="module")
def x86(tmp_path_factory):
  tmp = tmp_path_factory.mktemp("threads_x86_64")
  t, work = _trace(tmp, "x86_64")
  return tmp, t, work


def _events(tmp, rid=0):
  return read_thread_events(str(tmp / ("%d_threads.jsonl" % rid)))


def _spawns(tmp):
  return [e for e in _events(tmp) if e.event == "spawn"]


def test_meta_is_format_2(x86):
  _tmp, t, _work = x86
  assert t.db.meta is not None
  assert (t.db.meta.format_version, t.db.meta.threads) == (2, True)


def test_three_threads(x86):
  tmp, t, work = x86
  assert len(t.db.threads()) == 3
  spawns = _spawns(tmp)
  assert len(spawns) == 3
  main = spawns[0]
  assert main.parent_tid is None and main.clnum == 0 and main.first_clnum == 1
  assert all(s.parent_tid == main.tid for s in spawns[1:])
  assert len({s.tid for s in spawns}) == 3


def test_each_spawn_is_a_clone_return(x86):
  tmp, _t, _work = x86
  clones = {}
  for line in (tmp / "0_strace").read_text(errors="replace").splitlines():
    m = re.match(r"(\d+) \d+ clone\(.*\) = (-?\d+)$", line)
    if m:
      clones[int(m.group(1))] = int(m.group(2))
  spawned = {s.clnum: s.tid for s in _spawns(tmp)[1:]}
  assert spawned == clones  # each spawn clnum is a clone() return, and its value is the tid


def test_each_thread_starts_where_its_first_run_starts(x86):
  tmp, t, work = x86
  tidmap = TidMap.load(str(tmp / "0_tidmap"))
  for s in _spawns(tmp):
    assert tidmap.tid(s.first_clnum) == s.tid
    first = t.db.changes(s.first_clnum, 1)[0]
    assert (first["type"], first["address"]) == ("I", s.pc)
    if s.parent_tid is not None:
      assert s.first_clnum > s.clnum  # a thread runs after the clone that made it


def test_per_thread_register_values(x86):
  tmp, t, work = x86
  seeds = dict(zip([s.tid for s in _spawns(tmp)], SEEDS, strict=True))
  entries = {}
  for tid, seed in seeds.items():
    hits = t.db.clnums_by_address(work, "I", 0, t.maxclnum() + 1, 0, tid=tid)
    assert len(hits) == 1, "each thread calls work() once"
    entries[tid] = hits[0]
    assert t.registers(hits[0], tid=tid)["RDI"] == seed
  # the threads ran work() at different clnums with different arguments: at each entry, every
  # other thread's own RDI is not that seed, so the per-thread view is not the process view
  for tid, clnum in entries.items():
    for other in seeds:
      if other != tid:
        assert t.registers(clnum, tid=other)["RDI"] != seeds[tid]


def test_every_record_is_found_by_its_clnum(x86):
  tmp, t, work = x86
  with open(tmp / "0", "rb") as f:
    records = log.read_log(f)
  i_clnums = [r[2] for r in records if r[3] & log.IS_START]
  assert i_clnums == sorted(i_clnums) and len(set(i_clnums)) == len(i_clnums)
  # the log really is interleaved: some records come after a later clnum's instruction
  last_i, late = 0, 0
  for _a, _d, clnum, flags in records:
    if flags & log.IS_START:
      last_i = clnum
    elif clnum != last_i:
      late += 1
  assert late > 0
  wanted = sum(1 for r in records if r[2] in set(i_clnums))
  assert sum(len(t.db.changes(c)) for c in i_clnums) == wanted


def test_thread_exits(x86):
  tmp, t, work = x86
  spawns = _spawns(tmp)
  exits = {e.tid: e.clnum for e in _events(tmp) if e.event == "exit"}
  assert set(exits) == {s.tid for s in spawns}
  with open(tmp / "0_syscalls.jsonl") as f:
    sys_exits = {
      s["tid"]: s["clnum"] for s in map(json.loads, f) if s["name"] in ("exit", "exit_group")
    }
  for s in spawns[1:]:
    assert exits[s.tid] == sys_exits[s.tid]  # a thread's exit() is its exit event
  assert exits[spawns[0].tid] == t.maxclnum()  # the main thread ends with the process


def test_core_thread_list(x86):
  tmp, t, work = x86
  threads = t.threads()
  spawns = _spawns(tmp)
  assert [th.tid for th in threads] == [s.tid for s in spawns]
  qdb = {x["tid"]: x for x in t.db.threads()}
  for th in threads:
    assert (th.first_clnum, th.last_clnum) == (
      qdb[th.tid]["first_clnum"],
      qdb[th.tid]["last_clnum"],
    )
    assert th.instructions == qdb[th.tid]["instructions"] > 0
    assert th.exit_clnum is not None
  assert sum(th.instructions for th in threads) == t.maxclnum()


def test_instruction_flow_of_one_thread(x86):
  tmp, t, work = x86
  tid = _spawns(tmp)[1].tid
  flow = t.analyse(tid=tid).flow
  assert len(flow) == next(x for x in t.threads() if x.tid == tid).instructions
  assert all(t.tid(clnum) == tid for _a, _d, clnum, _i in flow)
  assert work in {a for a, _d, _c, _i in flow}


def test_one_thread_program_is_one_thread(tmp_path):
  if shutil.which("qemu-x86_64") is None:
    pytest.skip("no qemu-x86_64 (enter the devenv shell)")
  loop = os.path.join(FIXTURES, "bin", "x86_64", "loop")
  result = QemuPluginBackend(_config(tmp_path)).trace(loop, seed=1)
  t = Program(loop, config=_config(tmp_path)).open_trace(result.run_id)
  [only] = t.threads()
  assert (only.first_clnum, only.last_clnum, only.switches) == (0, t.maxclnum(), 1)
  assert TidMap.load(str(tmp_path / "0_tidmap")).runs == [(0, only.tid)]


def test_aarch64_threads(tmp_path):
  t, work = _trace(tmp_path, "aarch64")
  spawns = _spawns(tmp_path)
  assert len(spawns) == 3 and len(t.db.threads()) == 3
  for s, seed in zip(spawns, SEEDS, strict=True):
    [hit] = t.db.clnums_by_address(work, "I", 0, t.maxclnum() + 1, 0, tid=s.tid)
    assert t.registers(hit, tid=s.tid)["x0"] == seed
