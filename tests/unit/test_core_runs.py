"""Unit tests for qira.core.runs (RunManager) and the fork queue of qira.core.tracers.socat (Task 22).

The backend is a fake: its "process" is an asyncio StreamReader the test feeds and a stdin that
records what was written, so no subprocess runs.
"""

from __future__ import annotations

import asyncio

import pytest
from fake_runs import FakeBackend

from qira.config import Settings
from qira.core.runs import (
  RunLimitError,
  RunManager,
  RunNotRunningError,
  RunState,
  UnknownRunError,
)
from qira.core.tracers.socat import ForkQueue, ForkRequest, SocatServer

pytestmark = pytest.mark.unit


def _manager(max_runs=4, backlog=64):
  backend = FakeBackend()
  settings = Settings(_env_file=None, max_runs=max_runs)
  return RunManager(settings, backend, backlog=backlog), backend


def run(coro):
  return asyncio.run(asyncio.wait_for(coro, 5))


def test_start_tracks_runs_and_finishes_them():
  async def main():
    m, b = _manager()
    info = await m.start("/bin/fake", ["-x"], env_extra={"A": "1"})
    assert info.state == RunState.RUNNING and info.kind == "trace" and info.argv == ["-x"]
    assert m.running() == [0]
    b.handles[0].exit(3)
    done = await m.wait(0)
    return m, b, done

  m, b, done = run(main())
  assert b.calls == [("start", "/bin/fake", ["-x"], {"A": "1"})]
  assert done.state == RunState.EXITED and done.returncode == 3 and done.forks == [7]
  assert done.ended is not None and m.running() == []
  assert [r.run_id for r in m.runs()] == [0]


def test_start_fork_records_lineage_and_fills_the_binary():
  async def main():
    m, b = _manager()
    info = await m.start_fork(2, 100, registers={"RDI": 42}, memory={0x10: b"A"})
    b.handles[0].exit(0)
    return info, await m.wait(info.run_id), b

  info, done, b = run(main())
  assert b.calls == [("fork", 2, 100, {"RDI": 42}, {0x10: b"A"})]
  assert info.kind == "fork" and info.parent_id == 2 and info.clnum == 100
  assert done.binary == "/bin/fake"  # from the finished trace's meta


def test_max_runs_is_enforced_and_freed_on_exit():
  async def main():
    m, b = _manager(max_runs=1)
    await m.start("/bin/fake")
    with pytest.raises(RunLimitError):
      await m.start("/bin/fake")
    b.handles[0].exit(0)
    await m.wait(0)
    await m.start("/bin/fake")  # a slot is free again
    return b

  assert len(run(main()).handles) == 2


def test_write_and_close_stdin():
  async def main():
    m, b = _manager()
    await m.start("/bin/fake")
    await m.write(0, b"hello\n")
    await m.close_stdin(0)
    await m.close_stdin(0)  # harmless twice
    with pytest.raises(RunNotRunningError):
      await m.write(0, b"more")
    return b.handles[0].stdin

  stdin = run(main())
  assert stdin.data == b"hello\n" and stdin.closed


def test_write_to_a_broken_pipe_or_ended_run():
  async def main():
    m, b = _manager()
    await m.start("/bin/fake")
    b.handles[0].stdin.broken = True
    with pytest.raises(RunNotRunningError):
      await m.write(0, b"x")
    await m.start("/bin/fake")
    b.handles[1].exit(0)
    await m.wait(1)
    with pytest.raises(RunNotRunningError):
      await m.write(1, b"x")

  run(main())


def test_unknown_run():
  m, _ = _manager()
  with pytest.raises(UnknownRunError):
    m.get(5)
  with pytest.raises(KeyError):  # UnknownRunError is a KeyError too
    m.subscribe(5)


def test_listeners_get_all_output_and_late_ones_the_backlog():
  async def main():
    m, b = _manager(backlog=8)
    await m.start("/bin/fake")
    h = b.handles[0]
    early = m.subscribe(0)
    h.stdout.feed_data(b"0123456789")
    await asyncio.sleep(0.01)  # let the pump read it
    mid = m.subscribe(0)  # gets the last 8 bytes, then the rest
    h.exit(0, b"AB")
    out_early = b"".join([c async for c in early])
    out_mid = b"".join([c async for c in mid])
    out_late = b"".join([c async for c in m.subscribe(0)])
    out_none = b"".join([c async for c in m.subscribe(0, backlog=False)])
    return out_early, out_mid, out_late, out_none

  early, mid, late, none = run(main())
  assert early == b"0123456789AB"
  assert mid == b"23456789AB"
  assert late == b"456789AB"  # the backlog is bounded
  assert none == b""


def test_a_closed_subscription_stops_receiving():
  async def main():
    m, b = _manager()
    await m.start("/bin/fake")
    async with m.subscribe(0) as sub:
      pass
    b.handles[0].exit(0, b"late")
    await m.wait(0)
    return sub._queue.qsize()

  assert run(main()) == 0


def test_kill_terminates_and_marks_killed():
  async def main():
    m, b = _manager()
    await m.start("/bin/fake")
    info = await m.kill(0)
    again = await m.kill(0)  # already ended: no second signal
    return info, again, b.handles[0].signals

  info, again, signals = run(main())
  assert info.state == RunState.KILLED and info.returncode == -15
  assert again.state == RunState.KILLED and signals == ["TERM"]


def test_shutdown_escalates_to_sigkill():
  async def main():
    m, b = _manager()
    await m.start("/bin/fake")
    h = b.handles[0]
    h.terminate = lambda: h.signals.append("TERM")  # ignores SIGTERM
    await m.shutdown(timeout=0.05)
    return m.get(0), h.signals

  info, signals = run(main())
  assert signals == ["TERM", "KILL"] and info.state == RunState.KILLED


def test_a_failure_while_finishing_marks_the_run_failed():
  async def main():
    m, b = _manager()
    await m.start("/bin/fake")
    b.handles[0].fail = True
    b.handles[0].exit(1)
    return await m.wait(0)

  info = run(main())
  assert info.state == RunState.FAILED and "disk full" in info.error and info.returncode == 1


def test_fork_queue_is_fifo():
  q = ForkQueue()
  assert q.pop() is None and len(q) == 0
  assert q.put(ForkRequest(0, 10)) == 1
  assert q.put(ForkRequest(1, 20, {"RAX": 1})) == 2
  assert [r.parent_id for r in q.pending()] == [0, 1] and len(q) == 2
  assert q.pop() == ForkRequest(0, 10)
  assert q.pop().registers == {"RAX": 1}
  assert q.pop() is None


def test_socat_server_takes_its_ports_from_the_settings():
  m = RunManager(Settings(_env_file=None, socat_port=4010, host="localhost"), FakeBackend())
  srv = SocatServer(m, "/bin/fake")
  assert (srv.host, srv.port, srv.fork_port) == ("localhost", 4010, 4011)
  assert SocatServer(m, "/bin/fake", port=5000).fork_port == 5001
  assert SocatServer(m, "/bin/fake", port=0).fork_port == 0  # both ephemeral
  assert srv.queue_fork(3, 50, registers={"RDI": 42}) == 1
  assert srv.forks.pop() == ForkRequest(3, 50, {"RDI": 42}, {})


def test_fork_errors_reach_the_caller_and_take_no_slot():
  class Refusing(FakeBackend):
    async def start_fork(self, *a, **k):
      raise ValueError("clnum 9 is outside trace 0")

  async def main():
    m = RunManager(Settings(_env_file=None, max_runs=1), Refusing())
    with pytest.raises(ValueError):
      await m.start_fork(0, 9)
    await m.start("/bin/fake")  # the failed fork took no slot

  run(main())


def test_listeners_hear_of_each_new_run_before_any_output():
  async def main():
    m, b = _manager()
    seen = []

    def on_start(info):
      seen.append((info.run_id, info.kind))
      seen.append(m.subscribe(info.run_id))  # subscribing here misses nothing

    def broken(info):
      raise RuntimeError("listener bug")

    m.add_listener(broken)
    m.add_listener(on_start)
    await m.start("/bin/fake")
    b.handles[0].exit(0, b"first bytes")
    out = b"".join([c async for c in seen[1]])
    return seen[0], out

  first, out = run(main())
  assert first == (0, "trace") and out == b"first bytes"
