"""The socat server's sessions over real loopback sockets, with a fake backend (Task 22).

No tracer runs (see ``tests/fake_runs.py``); the QEMU-backed tests are in test_socat_server.py.
"""

from __future__ import annotations

import asyncio

import pytest
from fake_runs import FakeBackend

from qira.config import Settings
from qira.core.runs import RunManager
from qira.core.tracers.socat import SocatServer

pytestmark = pytest.mark.functional


def _manager():
  backend = FakeBackend()
  return RunManager(Settings(_env_file=None), backend), backend


def run(coro):
  return asyncio.run(asyncio.wait_for(coro, 5))


def test_socat_sessions_bridge_a_fake_run():
  """A client on the socat port talks to the run; a fork-port client without a fork is refused."""

  async def main():
    m, b = _manager()
    async with SocatServer(m, "/bin/fake", ["a"], port=0, host="127.0.0.1") as srv:
      r, w = await asyncio.open_connection("127.0.0.1", srv.port)
      w.write(b"input")
      w.write_eof()
      while not b.handles or not b.handles[0].stdin.closed:
        await asyncio.sleep(0.01)
      b.handles[0].exit(0, b"output")
      out = await r.read()
      r2, _ = await asyncio.open_connection("127.0.0.1", srv.fork_port)
      refused = await r2.read()
    return out, refused, b

  out, refused, b = run(main())
  assert out == b"output" and b.handles[0].stdin.data == b"input"
  assert b.calls[0][:3] == ("start", "/bin/fake", ["a"])
  assert refused == b"qira: no fork queued\n"
