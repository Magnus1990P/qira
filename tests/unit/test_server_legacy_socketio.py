"""Unit tests for the Socket.IO adapter (Task 21): each handler, its arguments and its reply.

The handlers are called directly on a :class:`LegacyNamespace` whose ``emit`` is captured; the
services behind them answer from a copy of the golden ``loop`` trace (no socket, no tracer).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from types import SimpleNamespace

import pytest
from conftest import FIXTURES, LOOP
from fake_runs import FakeBackend
from fastapi.testclient import TestClient

from qira.config import Settings
from qira.core.runs import RunManager
from qira.server import create_app, create_asgi_app, legacy_socketio, ws
from qira.server import schemas as s
from qira.server.state import ServerState

pytestmark = pytest.mark.unit

GOLDEN = os.path.join(FIXTURES, "golden", "loop")


@pytest.fixture
def trace_dir(tmp_path):
  d = tmp_path / "traces"
  shutil.copytree(GOLDEN, d)
  (d / "queries.json").unlink()
  return d


@pytest.fixture
def ns(trace_dir, tmp_path):
  settings = Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "c")
  backend = FakeBackend()
  app = SimpleNamespace(
    state=SimpleNamespace(
      qira=ServerState.load(settings, LOOP),
      runs=RunManager(settings, backend),
      socat=None,
    )
  )
  namespace = legacy_socketio.LegacyNamespace(app)
  namespace.sent = []

  async def emit(event, data=None, to=None, **kw):
    namespace.sent.append((event, data, to))

  namespace.emit = emit
  namespace.backend = backend
  return namespace


def call(ns, handler, *args):
  ns.sent.clear()

  async def main():
    await getattr(ns, handler)("sid1", *args)

  asyncio.run(main())
  return ns.sent


def test_connect_pushes_the_initial_state(ns):
  sent = call(ns, "on_connect", {})
  events = [e for e, _, _ in sent]
  assert events == ["pmaps", "maxclnum", "arch", "setpicture", "strace"]
  by = {e: d for e, d, _ in sent}
  assert by["maxclnum"] == {0: [0, 149]}
  assert by["arch"][1:] == [8, False, "x86_64"] and by["arch"][0][16] == "RIP"
  assert by["setpicture"]["forknum"] == 0 and by["setpicture"]["data"].startswith("data:image/png")
  assert by["strace"]["forknum"] == 0 and {"clnum", "pid", "sc"} == set(by["strace"]["dat"][0])
  assert all(to == "sid1" for _, _, to in sent)
  assert all(k.startswith("0x") for k in by["pmaps"])


def test_getregisters_and_getmemory(ns):
  ((event, regs, _),) = call(ns, "on_getregisters", 0, 37)
  assert event == "registers" and regs[16]["name"] == "RIP" and regs[16]["value"].startswith("0x")
  assert set(regs[0]) == {"name", "num", "address", "value", "size", "regactions"}
  ((event, mem, _),) = call(ns, "on_getmemory", 0, 37, "0x400536", 8)
  assert event == "memory" and mem["address"] == "0x400536" and mem["len"] == 8
  assert mem["dat"] == {0: 0x55, 1: 0x48, 2: 0x89, 3: 0xE5, 4: 0x48, 5: 0x83, 6: 0xEC, 7: 0x10}
  assert mem["ptrsize"] == 8 and mem["is_big_endian"] is False
  # the stack slot never written: the offsets are left out, as the legacy server did
  ((_, mem, _),) = call(ns, "on_getmemory", 0, 0, "0x10", 4)
  assert mem["dat"] == {}


def test_getinstructions_counts_like_the_legacy_server(ns):
  ((event, rows, _),) = call(ns, "on_getinstructions", 0, 40, 37, 43)
  assert event == "instructions"
  assert [r["clnum"] for r in rows] == [37, 38, 39, 40, 41, 42]
  assert "comment" not in rows[0] and {"address", "instruction", "depth", "slice"} <= set(rows[0])


def test_getclnum_and_getchanges(ns):
  ((event, changes, _),) = call(ns, "on_getclnum", 0, 37, ["W"], 1)
  assert event == "clnum" and len(changes) == 1 and changes[0]["type"] == "W"
  assert changes[0]["address"].startswith("0x") and changes[0]["data"].startswith("0x")
  ((event, msg, _),) = call(ns, "on_getchanges", -1, "0x4003f5", "I", [0, 150], 1, 37)
  assert event == "changes" and msg["type"] == "I" and 37 in msg["clnums"][0]
  ((_, one, _),) = call(ns, "on_getchanges", 0, "0x4003f5", "I", [38, 150], 1, 37)
  assert 37 not in one["clnums"][0]


def test_navigate_slice_analysis(ns):
  ((event, msg, _),) = call(ns, "on_navigatefunction", 0, 60, True)
  assert event == "setclnum" and msg["forknum"] == 0 and msg["clnum"] <= 60
  ((event, data, _),) = call(ns, "on_doslice", 0, 40)
  assert event == "slice" and data[0] == 0 and isinstance(data[1], list)
  ((event, pic, _),) = call(ns, "on_doanalysis", 0)
  assert event == "setpicture" and pic["maxclnum"] == 149


def test_names_goto_tags(ns):
  ((event, names, _),) = call(ns, "on_getnames", ["0x400536", "0x1"])
  assert event == "names" and names == {"0x400536": "main"}
  ((event, addr, _),) = call(ns, "on_gotoname", "main")
  assert (event, addr) == ("setiaddr", "0x400536")
  assert call(ns, "on_settags", {"0x400536": {"comment": "entry of main"}}) == []
  assert ns.app.state.qira.program.static[0x400536]["comment"] == "entry of main"
  assert call(ns, "on_gotoname", "no_such_name") == []  # logged, no reply


def test_static_view_needs_static(ns):
  assert call(ns, "on_getstaticview", "0x400536", False, [-5, 10]) == []  # QIRA_WITH_STATIC off
  assert call(ns, "on_make", "function", "0x400536") == []


def test_static_view_with_static(trace_dir, tmp_path, ns):
  settings = Settings(
    _env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "c", with_static=True
  )
  ns.app.state.qira = ServerState.load(settings, LOOP)
  ((event, fn, _),) = call(ns, "on_getstaticview", "0x400536", False, [-5, 10])
  assert event == "function" and fn["blocks"][0][0]["address"] == "0x400536"
  assert "dests" in fn["blocks"][0][0] and "type" in fn["blocks"][0][0]
  ((event, flat, _),) = call(ns, "on_getstaticview", "0x400536", True, [-5, 10])
  assert event == "flat" and len(flat) == 15 and "bytes" in flat[0]
  call(ns, "on_setfunctionargswrap", "0x400536", "X64_SYSV 2")
  assert ns.app.state.qira.program.static[0x400536]["function"].nargs == 2


def test_none_arguments_mean_not_ready(ns):
  assert call(ns, "on_getregisters", 0, None) == []
  assert call(ns, "on_getmemory", None, 1, "0x0", 4) == []
  assert call(ns, "on_navigateiaddr", "0x400536") == []  # ignored, as the legacy server did


def test_unknown_fork_is_logged_not_raised(ns):
  assert call(ns, "on_getregisters", 9, 1) == []


def test_forkat_and_deletefork(ns):
  call(ns, "on_forkat", 0, 100, [{"daddr": "0x38", "ddata": "000000000000002a"}])
  assert ns.backend.calls == [("fork", 0, 100, {"RDI": 42}, {})]
  sent = call(ns, "on_deletefork", 0)
  assert sent == [("maxclnum", {}, None)]  # pushed to everyone
  assert not (ns.app.state.qira.store.exists(0))


def test_strace_text_for_structured_syscalls():
  out = legacy_socketio._strace_dat(
    [s.SyscallOut(clnum=3, pid=7, name="write", args=[1, 0x601000, 6], ret=6, text="")]
  )
  assert out == [{"clnum": 3, "pid": 7, "sc": "write(0x1,0x601000,0x6) = 0x6"}]


def test_pusher_translates_hub_messages(trace_dir, tmp_path):
  sent = []

  class FakeSio:
    async def emit(self, event, data, namespace=None):
      sent.append((event, data, namespace))

  settings = Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "c")
  app = SimpleNamespace(state=SimpleNamespace(qira=ServerState.load(settings, LOOP)))
  pusher = legacy_socketio.Pusher(FakeSio(), app)

  async def main():
    pusher(ws.TraceUpdated(payload=ws.TraceRange(fork=0, minclnum=0, maxclnum=149)))
    pusher(
      ws.PmapsUpdated(payload=ws.PmapsPayload(pages=[s.PageOut(address=0x1000, kind="memory")]))
    )
    pusher(
      ws.TimelineUpdated(
        payload=s.TimelineOut(fork=0, minclnum=0, maxclnum=1, maxdepth=1, picture="data:x")
      )
    )
    pusher(ws.AnalysisReady(payload=ws.ForkPayload(fork=0)))  # no legacy counterpart
    await asyncio.sleep(0)
    await pusher.close()

  asyncio.run(main())
  got = {e: d for e, d, _ in sent}
  assert got["maxclnum"] == {0: [0, 149]} and got["pmaps"] == {"0x1000": "memory"}
  assert got["setpicture"] == {"forknum": 0, "data": "data:x", "minclnum": 0, "maxclnum": 1}
  assert all(n == "/qira" for _, _, n in sent) and len(sent) == 3


def test_http_routes_and_web_files(trace_dir, tmp_path):
  settings = Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "c")
  with TestClient(create_asgi_app(settings, binary=LOOP, watch_interval=0)) as c:
    assert c.get("/hasstatic").text == "False"
    tags = c.post("/gettagsa", content=b'["0x400536"]').json()
    assert tags == [
      {"address": "0x400536", "name": "main", "comment": None, "function": False, "nargs": None}
    ]
    assert c.post("/gettagss", content=b'["0x400536"]').json()[0]["name"] == "main"
    index = c.get("/")
    assert index.status_code == 200 and "socket.io.min.js" in index.text
    own = c.get("/client/strace.js")
    assert own.text.startswith("(function(){") and own.text.endswith("})();")
    lib = c.get("/client/compatibility/early.js")
    assert not lib.text.startswith("(function(){") and "io.connect" in lib.text
    assert c.get("/api/v1/health").status_code == 200  # the API is still there
    assert c.get("/no/such/file").status_code == 404


def test_create_app_without_the_adapter_serves_no_ui(trace_dir, tmp_path):
  settings = Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "c")
  with TestClient(create_app(settings, binary=LOOP, watch_interval=0)) as c:
    assert c.get("/hasstatic").status_code == 404 and c.get("/").status_code == 404
