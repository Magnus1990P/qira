"""Functional test for the Socket.IO adapter (Task 21) over a real socket.

``qira-core serve``'s app runs under uvicorn in a thread of this process (an ephemeral port,
rule 9); a python-socketio client walks the events ``tests/smoke_socketio.py`` checks, on a
plugin trace of ``loop``: the pushes on connect, then registers, memory and instructions at
several clnums, compared with ``qira.core``.
"""

from __future__ import annotations

import os
import queue
import shutil
import socket
import threading
import time

import pytest
import socketio
import uvicorn
from conftest import FIXTURES

from qira.config import Settings
from qira.core.program import Program
from qira.core.tracers.qemu_plugin import QemuPluginBackend
from qira.server import create_asgi_app

LOOP = os.path.join(FIXTURES, "bin", "x86_64", "loop")
_plugin = Settings(_env_file=None).plugin

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(
    not os.path.exists(_plugin) or shutil.which("qemu-x86_64") is None,
    reason="needs libqira.so and qemu-x86_64 (devenv shell)",
  ),
]


def _free_port():
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


@pytest.fixture
def served(tmp_path):
  """A plugin trace of loop, served by the full ASGI app on a free port."""
  settings = Settings(
    _env_file=None, trace_dir=tmp_path / "t", asm_file=tmp_path / "asm", cache_dir=tmp_path / "c"
  )
  QemuPluginBackend(settings).trace(LOOP, [])
  port = _free_port()
  server = uvicorn.Server(
    uvicorn.Config(
      create_asgi_app(settings, binary=LOOP), host="127.0.0.1", port=port, log_level="warning"
    )
  )
  thread = threading.Thread(target=server.run, daemon=True)
  thread.start()
  end = time.time() + 20
  while not server.started:
    assert thread.is_alive() and time.time() < end, "server did not start"
    time.sleep(0.05)
  try:
    yield "http://127.0.0.1:%d" % port, Program(LOOP, settings).open_trace(0)
  finally:
    server.should_exit = True
    thread.join(10)


def test_a_socketio_client_walks_the_legacy_events(served):
  url, trace = served
  events: queue.Queue = queue.Queue()
  sio = socketio.Client()
  names = (
    "maxclnum",
    "arch",
    "pmaps",
    "strace",
    "setpicture",
    "registers",
    "memory",
    "instructions",
  )
  for name in names:
    sio.on(name, (lambda n: lambda *a: events.put((n, a)))(name), namespace="/qira")

  def wait_for(name):
    end = time.time() + 20
    while time.time() < end:
      try:
        n, a = events.get(timeout=max(0.01, end - time.time()))
      except queue.Empty:
        break
      if n == name:
        return a[0]
    raise AssertionError("no %r" % name)

  sio.connect(url, namespaces=["/qira"], transports=["websocket"], wait_timeout=20)
  try:
    assert sio.transport() == "websocket"
    maxclnum = wait_for("maxclnum")
    assert maxclnum == {"0": [trace.minclnum(), trace.maxclnum()]}
    arch = wait_for("arch")
    assert arch[1] == 8 and "RIP" in arch[0]
    mn, mx = trace.minclnum(), trace.maxclnum()
    for clnum in sorted({mn + 1, (mn + mx) // 2, mx - 1}):
      sio.emit("getregisters", (0, clnum), namespace="/qira")
      regs = {r["name"]: r["value"] for r in wait_for("registers")}
      assert regs == {k: hex(v) for k, v in trace.registers(clnum).items()}
      rsp = trace.registers(clnum)["RSP"]
      sio.emit("getmemory", (0, clnum, hex(rsp), 32), namespace="/qira")
      mem = wait_for("memory")
      want = {str(i): b for i, b in enumerate(trace.memory(clnum, rsp, 32)) if b is not None}
      assert mem["address"] == hex(rsp) and mem["dat"] == want
      sio.emit("getinstructions", (0, clnum, clnum - 2, clnum + 3), namespace="/qira")
      rows = wait_for("instructions")
      assert rows and all(r["instruction"] for r in rows)
      assert clnum in [r["clnum"] for r in rows]
  finally:
    sio.disconnect()
