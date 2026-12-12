"""Functional test for the WebSocket (Task 20) with the real tracer.

Two clients connect to ``/api/v1/ws`` and subscribe to every trace. ``interact`` is started with
``POST /runs``; the first client types into it with ``run.stdin``. Both receive the program's
``run.stdout`` (including the secret branch), ``trace.updated`` with a growing max clnum,
``run.exited`` with code 0 and, once the trace is finished, ``analysis.ready``.
"""

from __future__ import annotations

import json
import os
import shutil

import anyio
import pytest
from conftest import FIXTURES
from fastapi.testclient import TestClient

from qira.config import Settings
from qira.server import create_app

INTERACT = os.path.join(FIXTURES, "bin", "x86_64", "interact")
_plugin = Settings(_env_file=None).plugin

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(
    not os.path.exists(_plugin)
    or shutil.which("qemu-x86_64") is None
    or not shutil.which("setarch"),
    reason="needs libqira.so, qemu-x86_64 and setarch (devenv shell)",
  ),
]


def recv(sock, timeout=30.0):
  """The next message, or fail after ``timeout`` (TestClient's receive has no timeout)."""

  async def get():
    with anyio.fail_after(timeout):
      return await sock._send_rx.receive()

  message = sock.portal.call(get)
  sock._raise_on_close(message)
  return json.loads(message["text"])


def collect(sock, run_id, fork):
  """Messages until the run exited and its trace's last growth has been analysed.

  ``analysis.ready`` may come before ``run.exited``: the watcher can see the finished trace
  before the hub publishes the exit.
  """
  msgs, exited, analysed = [], False, False
  while not (exited and analysed):
    m = recv(sock)
    msgs.append(m)
    p = m["payload"]
    if m["type"] == "run.exited" and p["run_id"] == run_id:
      exited = True
    elif m["type"] == "trace.updated" and p["fork"] == fork:
      analysed = False
    elif m["type"] == "analysis.ready" and p["fork"] == fork:
      analysed = True
  return msgs


def test_type_into_a_run_and_watch_its_trace_grow(tmp_path):
  (tmp_path / "t").mkdir()
  settings = Settings(
    _env_file=None, trace_dir=tmp_path / "t", asm_file=tmp_path / "asm", cache_dir=tmp_path / "c"
  )
  with TestClient(create_app(settings, binary=INTERACT, watch_interval=0.05)) as c:
    with c.websocket_connect("/api/v1/ws") as a, c.websocket_connect("/api/v1/ws") as b:
      for sock in (a, b):
        sock.send_json({"type": "subscribe", "payload": {"forks": None}})
      run = c.post("/api/v1/runs", json={}).json()
      rid = run["run_id"]
      a.send_json(
        {"type": "run.stdin", "payload": {"run_id": rid, "data": "bob\n42\nquit\n", "eof": True}}
      )
      got_a = collect(a, rid, rid)
      got_b = collect(b, rid, rid)

  for msgs in (got_a, got_b):
    out = "".join(m["payload"]["data"] for m in msgs if m["type"] == "run.stdout")
    assert out == "name? hello, bob\nnumber? secret: qira-42\nname? bye\n"
    (exited,) = [m for m in msgs if m["type"] == "run.exited"]
    assert exited["payload"] == {"run_id": rid, "code": 0, "state": "exited"}
    maxes = [
      m["payload"]["maxclnum"]
      for m in msgs
      if m["type"] == "trace.updated" and m["payload"]["fork"] == rid
    ]
    assert maxes and maxes == sorted(maxes) and maxes[-1] > 1000
    types = [m["type"] for m in msgs]
    assert "run.started" in types and "strace.append" in types and "timeline.updated" in types
    assert types.index("run.started") < types.index("run.exited")
  # the second subscriber saw the same run events as the first
  same = ("run.started", "run.stdout", "run.exited")
  assert [m for m in got_a if m["type"] in same] == [m for m in got_b if m["type"] in same]
