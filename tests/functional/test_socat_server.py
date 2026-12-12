"""Functional tests for the run manager and the socat server (Task 22).

Server and clients run in one pytest process on ephemeral ports (rule 9). They trace
``tests/fixtures/bin/x86_64/interact`` (prompts for a name and a number; 42 prints the secret,
anything else "wrong"; ``quit`` or EOF ends it) and check:

* two clients on the socat port at once each get their own run, output and trace, and the bytes
  each typed are in that trace's ``read`` syscalls and ``S`` records;
* a client on the fork port runs a queued fork of the first run at the ``cmp edi, 0x2a`` clnum with
  ``RDI = 42`` and gets the other branch's output;
* closing the socket ends the program's input: it reads EOF and exits 0;
* ``RunManager`` on its own: stdin/stdout through pipes, two listeners, ``max_runs``, kill.

Skipped unless the devenv shell's qemu and the built plugin are present.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil

import capstone
import pytest
from conftest import FIXTURES
from elftools.elf.elffile import ELFFile

from qira.config import Settings
from qira.core import log
from qira.core.models import TraceMeta
from qira.core.runs import RunLimitError, RunManager, RunState
from qira.core.tracers.socat import SocatServer

INTERACT = os.path.join(FIXTURES, "bin", "x86_64", "interact")
_plugin = Settings(_env_file=None).plugin

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(not os.path.exists(_plugin), reason="libqira.so not built"),
  pytest.mark.skipif(shutil.which("qemu-x86_64") is None, reason="no qemu-x86_64 (devenv shell)"),
  pytest.mark.skipif(shutil.which("setarch") is None, reason="no setarch (util-linux)"),
]

TIMEOUT = 60


def _settings(tmp_path, **kw):
  return Settings(_env_file=None, trace_dir=tmp_path, asm_file=tmp_path / "asm", **kw)


def _run(coro):
  return asyncio.run(asyncio.wait_for(coro, TIMEOUT))


async def _session(port, data: bytes) -> bytes:
  """Connect, send ``data``, close our side, and read until the server closes."""
  reader, writer = await asyncio.open_connection("127.0.0.1", port)
  writer.write(data)
  await writer.drain()
  writer.write_eof()
  out = await reader.read()
  writer.close()
  return out


def _read_bytes(trace_dir, rid) -> bytes:
  """The bytes the kernel wrote into the program's buffers for its ``read(0, …)`` calls."""
  with open(trace_dir / ("%d_syscalls.jsonl" % rid)) as f:
    reads = [json.loads(line) for line in f if line.strip()]
  reads = [s for s in reads if s["name"] == "read" and s["args"][0] == 0 and s["ret"] == 1]
  with open(trace_dir / str(rid), "rb") as f:
    records = log.read_log(f)
  s_recs = {(clnum, addr): data for addr, data, clnum, fl in records if log.flag_to_type(fl) == "S"}
  return bytes(s_recs[(s["clnum"], s["args"][1])] for s in reads)


def _compare_address() -> tuple[int, str]:
  """The address of ``cmp <reg>, 0x2a`` in ``check()`` and the register it compares."""
  with open(INTERACT, "rb") as f:
    text = ELFFile(f).get_section_by_name(".text")
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    for insn in md.disasm(text.data(), text["sh_addr"]):
      if insn.mnemonic == "cmp" and insn.op_str.endswith(", 0x2a"):
        reg = insn.op_str.split(",")[0]
        return insn.address, {"edi": "RDI", "eax": "RAX", "esi": "RSI"}[reg]
  raise AssertionError("no cmp with 42 in interact")


def _clnums_at(trace_dir, rid, address) -> list[int]:
  with open(trace_dir / str(rid), "rb") as f:
    records = log.read_log(f)
  return [
    clnum for addr, _, clnum, fl in records if log.flag_to_type(fl) == "I" and addr == address
  ]


def test_two_clients_get_their_own_runs_and_traces(tmp_path):
  async def main():
    manager = RunManager(_settings(tmp_path))
    async with SocatServer(manager, INTERACT, port=0) as srv:
      outs = await asyncio.gather(
        _session(srv.port, b"alice\n7\nquit\n"), _session(srv.port, b"bob\n42\nquit\n")
      )
      runs = [await manager.wait(r.run_id) for r in manager.runs()]
    await manager.shutdown()
    return outs, runs

  (alice, bob), runs = _run(main())
  assert alice == b"name? hello, alice\nnumber? wrong\nname? bye\n"
  assert bob == b"name? hello, bob\nnumber? secret: qira-42\nname? bye\n"
  assert sorted(r.run_id for r in runs) == [0, 1]
  assert all(r.state == RunState.EXITED and r.returncode == 0 for r in runs)

  typed = {_read_bytes(tmp_path, r.run_id) for r in runs}
  assert typed == {b"alice\n7\nquit\n", b"bob\n42\nquit\n"}
  for r in runs:
    meta = TraceMeta.load(tmp_path / ("%d.meta.json" % r.run_id))
    assert meta.binary_path == os.path.realpath(INTERACT) and meta.parent_id == -1


def test_fork_port_runs_a_queued_fork_with_an_edited_register(tmp_path):
  address, reg = _compare_address()

  async def main():
    manager = RunManager(_settings(tmp_path))
    async with SocatServer(manager, INTERACT, port=0) as srv:
      first = await _session(srv.port, b"carol\n7\nquit\n")
      (parent,) = manager.runs()
      await manager.wait(parent.run_id)
      clnum = _clnums_at(tmp_path, parent.run_id, address)[0]
      assert srv.queue_fork(parent.run_id, clnum, registers={reg: 42}) == 1
      forked = await _session(srv.fork_port, b"quit\n")
      empty = await _session(srv.fork_port, b"")  # nothing queued any more
      child = [r for r in manager.runs() if r.kind == "fork"][0]
      child = await manager.wait(child.run_id)
    await manager.shutdown()
    return first, forked, empty, parent, child, clnum

  first, forked, empty, parent, child, clnum = _run(main())
  assert first.endswith(b"number? wrong\nname? bye\n")
  # the replay re-ran everything before the compare silently; the edit took the other branch
  assert forked == b"secret: qira-42\nname? bye\n"
  assert empty == b"qira: no fork queued\n"
  assert child.parent_id == parent.run_id and child.clnum == clnum
  assert child.returncode == 0
  meta = TraceMeta.load(tmp_path / ("%d.meta.json" % child.run_id))
  assert meta.parent_id == parent.run_id and meta.start_clnum == clnum


def test_closing_the_socket_ends_the_programs_input(tmp_path):
  async def main():
    manager = RunManager(_settings(tmp_path))
    async with SocatServer(manager, INTERACT, port=0) as srv:
      out = await _session(srv.port, b"dave\n")  # closes before answering "number?"
      (run,) = manager.runs()
      run = await manager.wait(run.run_id)
    await manager.shutdown()
    return out, run

  out, run = _run(main())
  assert out == b"name? hello, dave\nnumber? bye\n"
  assert run.state == RunState.EXITED and run.returncode == 0
  assert _read_bytes(tmp_path, run.run_id) == b"dave\n"


def test_run_manager_pipes_and_listeners(tmp_path):
  async def main():
    manager = RunManager(_settings(tmp_path, max_runs=1))
    run = await manager.start(INTERACT)
    with pytest.raises(RunLimitError):
      await manager.start(INTERACT)
    async with manager.subscribe(run.run_id) as a, manager.subscribe(run.run_id) as b:
      await manager.write(run.run_id, b"erin\n42\n")
      await manager.close_stdin(run.run_id)
      out_a = b"".join([c async for c in a])
      out_b = b"".join([c async for c in b])
    info = manager.get(run.run_id)
    late = b"".join([c async for c in manager.subscribe(run.run_id)])  # the backlog
    await manager.shutdown()
    return out_a, out_b, late, info

  out_a, out_b, late, info = _run(main())
  assert out_a == out_b == late == b"name? hello, erin\nnumber? secret: qira-42\nname? bye\n"
  assert info.state == RunState.EXITED and info.returncode == 0


def test_kill_keeps_what_was_traced(tmp_path):
  async def main():
    manager = RunManager(_settings(tmp_path))
    run = await manager.start(INTERACT)
    async with manager.subscribe(run.run_id) as out:
      async for chunk in out:
        if b"name? " in chunk:
          break
    info = await manager.kill(run.run_id)
    await manager.shutdown()
    return info

  info = _run(main())
  # SIGTERM reaches the program, which dies of it before the plugin's exit handler writes the
  # header; the backend rebuilds it from the records and meta.json
  assert info.state == RunState.KILLED and info.returncode == -15
  assert (tmp_path / ("%d.meta.json" % info.run_id)).exists()
  with open(tmp_path / str(info.run_id), "rb") as f:
    header = log.read_header(f)
    records = log.read_log(f)
  assert records and header.max_clnum == max(r[2] for r in records)
  assert header.change_count == len(records) + 1 and header.parent_id == -1
