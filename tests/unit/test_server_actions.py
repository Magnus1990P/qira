"""Unit tests for the REST action and static endpoints (Task 27), in-process.

The run manager drives the fake backend of ``tests/fake_runs.py`` (no tracer runs); the trace
endpoints use a copy of the golden ``loop`` trace, and the static ones ``tests/fixtures/bin/loop``
with static analysis on.
"""

from __future__ import annotations

import os
import shutil
import time

import pytest
from conftest import FIXTURES, LOOP
from fake_runs import FakeBackend
from fastapi.testclient import TestClient

from qira.config import Settings
from qira.core import analysis
from qira.core import arch as _arch
from qira.core.runs import RunManager
from qira.core.trace import Trace, TraceStore
from qira.server import create_app, static
from qira.server.actions import pending_edits
from qira.server.schemas import PendingEdit

pytestmark = pytest.mark.unit

GOLDEN = os.path.join(FIXTURES, "golden", "loop")
API = "/api/v1"


@pytest.fixture
def trace_dir(tmp_path):
  d = tmp_path / "traces"
  shutil.copytree(GOLDEN, d)
  (d / "queries.json").unlink()
  return d


def _settings(trace_dir, tmp_path, **kw):
  return Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "cache", **kw)


@pytest.fixture
def backend():
  return FakeBackend()


@pytest.fixture
def client(trace_dir, tmp_path, backend):
  settings = _settings(trace_dir, tmp_path, max_runs=2)
  manager = RunManager(settings, backend)
  with TestClient(create_app(settings, binary=LOOP, manager=manager)) as c:
    yield c


def _wait_for(predicate, timeout=5.0):
  end = time.time() + timeout
  while not predicate():
    assert time.time() < end, "timed out"
    time.sleep(0.01)


# ---- runs ----------------------------------------------------------------------------------
def test_post_runs_starts_the_program_and_lists_it(client, backend):
  r = client.post(API + "/runs", json={"args": ["-v"], "env": {"A": "1"}})
  assert r.status_code == 201, r.text
  run = r.json()
  assert run["kind"] == "trace" and run["state"] == "running" and run["binary"] == LOOP
  assert backend.calls == [("start", LOOP, ["-v"], {"A": "1"})]
  assert [x["run_id"] for x in client.get(API + "/runs").json()] == [run["run_id"]]

  client.portal.call(backend.handles[0].exit, 0, b"out")
  _wait_for(lambda: client.get(API + "/runs/%d" % run["run_id"]).json()["state"] == "exited")
  done = client.get(API + "/runs/%d" % run["run_id"]).json()
  assert done["returncode"] == 0 and done["forks"] == [7]


def test_post_runs_with_empty_stdin_closes_it(client, backend):
  assert client.post(API + "/runs", json={"stdin": "empty"}).status_code == 201
  assert backend.handles[0].stdin.closed


def test_post_runs_errors(client, backend):
  assert client.post(API + "/runs", json={"binary": "/no/such/file"}).status_code == 422
  assert client.post(API + "/runs", json={"bogus": 1}).status_code == 422
  assert client.get(API + "/runs/99").status_code == 404
  client.post(API + "/runs", json={})
  client.post(API + "/runs", json={})
  r = client.post(API + "/runs", json={})  # max_runs=2
  assert r.status_code == 429 and "QIRA_MAX_RUNS" in r.json()["detail"]


def test_kill_a_run(client, backend):
  run = client.post(API + "/runs", json={}).json()
  r = client.post(API + "/runs/%d/kill" % run["run_id"])
  assert r.status_code == 200 and r.json()["state"] == "killed"
  assert backend.handles[0].signals == ["TERM"]


# ---- forks -----------------------------------------------------------------------------------
X64 = _arch.by_name("x86_64")


def test_pending_edits_follow_the_legacy_rules():
  regs, mem = pending_edits(
    X64,
    [
      PendingEdit(daddr="0x38", ddata="000000000000002a"),  # slot 7 = RDI, register-sized
      PendingEdit(daddr="0x601040", ddata="41"),  # one byte
      PendingEdit(daddr="0x601048", ddata="0x1122334455667788"),  # a word, little-endian
    ],
  )
  assert regs == {"RDI": 42}
  assert mem == {0x601040: b"A", 0x601048: bytes.fromhex("8877665544332211")}
  with pytest.raises(ValueError, match="not a register"):
    pending_edits(X64, [PendingEdit(daddr="0x3", ddata="01")])
  with pytest.raises(ValueError, match="not hex"):
    pending_edits(X64, [PendingEdit(daddr="0x601040", ddata="zz")])
  big = _arch.by_name("ppc")
  edits = [
    PendingEdit(daddr="0x10000", ddata="0x01020304"),
    PendingEdit(daddr="0x10010", ddata="0x04"),
  ]
  assert pending_edits(big, edits)[1] == {
    0x10000: b"\x01\x02\x03\x04",  # register-sized (4 on ppc), big-endian
    0x10010: b"\x04",  # 4 characters or fewer: one byte, as the legacy UI meant it
  }


def test_fork_converts_and_merges_the_edits(client, backend):
  body = {
    "clnum": 100,
    "pending": [{"daddr": "0x38", "ddata": "000000000000002a"}],
    "registers": {"RAX": "0x5"},
    "memory": {"0x601040": "4142"},
  }
  r = client.post(API + "/traces/0/fork", json=body)
  assert r.status_code == 201, r.text
  assert r.json()["kind"] == "fork" and r.json()["parent_id"] == 0
  assert backend.calls == [("fork", 0, 100, {"RDI": 42, "RAX": 5}, {0x601040: b"AB"})]
  assert backend.handles[0].stdin.closed  # stdin defaults to empty


def test_fork_errors(client, backend):
  assert client.post(API + "/traces/9/fork", json={"clnum": 1}).status_code == 404
  r = client.post(API + "/traces/0/fork", json={"clnum": 1, "stdin": "fork_port"})
  assert r.status_code == 409 and "--server" in r.json()["detail"]
  r = client.post(API + "/traces/0/fork", json={"clnum": 1, "memory": {"x": "41"}})
  assert r.status_code == 422

  async def refuse(*a, **k):
    from qira.core.tracers.qemu_plugin import ForkError

    raise ForkError("clnum 999 is outside trace 0")

  backend.start_fork = refuse
  r = client.post(API + "/traces/0/fork", json={"clnum": 999})
  assert r.status_code == 422 and "outside" in r.json()["detail"]


def test_fork_port_queues_on_the_socat_server(trace_dir, tmp_path, backend):
  settings = _settings(trace_dir, tmp_path)
  app = create_app(settings, binary=LOOP, manager=RunManager(settings, backend), socat=(LOOP, []))
  settings_ports = Settings(_env_file=None, socat_port=4010)
  assert settings_ports.fork_port == 4011
  with TestClient(app) as c:
    srv = c.app.state.socat
    r = c.post(
      API + "/traces/0/fork", json={"clnum": 5, "registers": {"RDI": 1}, "stdin": "fork_port"}
    )
    assert r.status_code == 202 and r.json() == {"queued": 1, "fork_port": srv.fork_port}
    assert srv.forks.pending()[0].registers == {"RDI": 1}
    assert backend.calls == []  # nothing runs until a client connects


def test_delete_trace(client, trace_dir, backend):
  (trace_dir / "0_mods").write_bytes(b"")
  client.post(API + "/runs", json={})  # the fake run's id is 0: a live trace
  r = client.delete(API + "/traces/0")
  assert r.status_code == 409 and "still being recorded" in r.json()["detail"]
  client.portal.call(backend.handles[0].exit, 0)
  _wait_for(lambda: client.get(API + "/runs/0").json()["state"] == "exited")
  assert client.get(API + "/traces/0").status_code == 200  # opened before the delete
  assert client.delete(API + "/traces/0").status_code == 204
  assert [p.name for p in trace_dir.iterdir()] == []
  assert client.get(API + "/traces/0").status_code == 404
  assert client.delete(API + "/traces/0").status_code == 404


# ---- navigate, slice, analysis ---------------------------------------------------------------
@pytest.fixture
def trace(client, trace_dir):
  program = client.app.state.qira.program
  return Trace.open(TraceStore(str(trace_dir)), 0, program.static, program.arch)


def test_navigate_finds_the_ends_of_the_call(client, trace):
  dmap = trace.analyse().dmap
  clnum = next(c for c in range(40, len(dmap)) if dmap[c] > 0)
  mine = dmap[clnum]
  back = client.get(API + "/traces/0/navigate", params={"clnum": clnum}).json()["clnum"]
  fwd = client.get(
    API + "/traces/0/navigate", params={"clnum": clnum, "direction": "forward"}
  ).json()["clnum"]
  assert back <= clnum <= fwd
  assert all(dmap[c] >= mine for c in range(back, fwd + 1))
  assert back == 0 or dmap[back - 1] == mine - 1
  assert client.get(API + "/traces/0/navigate", params={"clnum": 10**6}).status_code == 422
  assert (
    client.get(API + "/traces/0/navigate", params={"clnum": 1, "direction": "up"}).status_code
    == 422
  )


def test_slice_and_analysis(client, trace):
  sl = client.get(API + "/traces/0/slice", params={"clnum": 40}).json()
  assert sl == {"fork": 0, "clnum": 40, "clnums": sorted(analysis.slice(trace.db, 40))}
  tl = client.post(API + "/traces/0/analysis").json()
  assert tl["picture"] == trace.analyse().picture and tl["maxclnum"] == trace.maxclnum()
  tid = client.get(API + "/traces/0/threads").json()[0]["tid"]
  assert client.post(API + "/traces/0/analysis", json={"tid": tid}).status_code == 200


# ---- static ------------------------------------------------------------------------------------
@pytest.fixture
def sclient(trace_dir, tmp_path):
  settings = _settings(trace_dir, tmp_path, with_static=True)
  with TestClient(create_app(settings, binary=LOOP)) as c:
    yield c


def test_static_analysis_is_404_when_off_but_names_work(client):
  r = client.get(API + "/static/view", params={"address": "0x400536"})
  assert r.status_code == 404 and "QIRA_WITH_STATIC" in r.json()["detail"]
  assert client.get(API + "/static/function/0x400536").status_code == 404
  # names and tags come from the ELF's symbols, as in the legacy UI
  entry = client.app.state.qira.program.static["entry"]
  assert client.get(API + "/static/tags", params={"addrs": hex(entry)}).status_code == 200
  assert client.get(API + "/static/names", params={"addrs": hex(entry)}).status_code == 200


def test_static_names_goto_and_tags(sclient):
  entry = sclient.app.state.qira.program.static["entry"]
  assert sclient.get(API + "/program").json()["static"] is True
  sclient.post(API + "/static/tags", json={hex(entry): {"name": "start_here", "comment": "hi"}})
  names = sclient.get(API + "/static/names", params={"addrs": "%s,0x1" % hex(entry)}).json()
  assert names == {hex(entry): "start_here"}
  assert sclient.get(API + "/static/goto", params={"name": "start_here"}).json() == {
    "address": hex(entry)
  }
  assert sclient.get(API + "/static/goto", params={"name": "nope"}).status_code == 404
  (t,) = sclient.get(API + "/static/tags", params={"addrs": hex(entry)}).json()
  assert t["name"] == "start_here" and t["comment"] == "hi" and t["function"] is True
  (full,) = sclient.get(API + "/static/tags", params={"addrs": hex(entry), "all": True}).json()
  assert full["name"] == "start_here"
  r = sclient.post(API + "/static/tags", json={hex(entry): {"function": "x"}})
  assert r.status_code == 422
  assert sclient.get(API + "/static/names", params={"addrs": "zz"}).status_code == 422


def test_static_function_view_and_args(sclient):
  entry = sclient.app.state.qira.program.static["entry"]
  fn = sclient.get(API + "/static/function/%s" % hex(entry)).json()
  assert fn["start"] == hex(entry) and fn["blocks"] and fn["blocks"][0][0]["address"] == hex(entry)
  assert fn["blocks"][0][0]["instruction"]
  v = sclient.get(API + "/static/view", params={"address": hex(entry)}).json()
  assert v["kind"] == "function" and v["blocks"] == fn["blocks"]
  flat = sclient.get(
    API + "/static/view", params={"address": hex(entry), "flat": True, "before": 2, "after": 3}
  ).json()
  assert flat["kind"] == "flat" and len(flat["rows"]) == 5
  assert flat["rows"][2]["address"] == hex(entry) and flat["rows"][2]["bytes"]
  r = sclient.put(API + "/static/function/%s/args" % hex(entry), json={"args": "X64_SYSV 3"})
  assert r.status_code == 200 and (r.json()["abi"], r.json()["nargs"]) == ("X64_SYSV", 3)
  assert (
    sclient.put(API + "/static/function/%s/args" % hex(entry), json={"args": "2"}).json()["nargs"]
    == 2
  )
  bad = sclient.put(API + "/static/function/%s/args" % hex(entry), json={"args": "NOPE 1"})
  assert bad.status_code == 422
  assert sclient.get(API + "/static/function/0x10").status_code == 404


def test_static_make(sclient):
  st = sclient.app.state.qira.program.static
  seg = next(a for a, n in st["segments"] if n > 16)
  assert (
    sclient.post(API + "/static/make", json={"type": "data", "address": hex(seg)}).status_code
    == 204
  )
  assert st[seg]["type"] == "data" and st[seg]["len"] == 1
  sclient.post(API + "/static/make", json={"type": "data", "address": hex(seg)})
  assert st[seg]["len"] == 2
  sclient.post(API + "/static/make", json={"type": "undefined", "address": hex(seg)})
  assert st[seg]["type"] is None
  assert (
    sclient.post(API + "/static/make", json={"type": "nonsense", "address": "0"}).status_code == 422
  )


def test_graph_without_graphviz_is_503(sclient, monkeypatch):
  monkeypatch.setattr(static.shutil, "which", lambda name: None)
  entry = sclient.app.state.qira.program.static["entry"]
  r = sclient.get(API + "/static/graph/%s" % hex(entry))
  assert r.status_code == 503 and "graphviz" in r.json()["detail"]


def test_function_dot_source(sclient):
  entry = sclient.app.state.qira.program.static["entry"]
  src = static.function_dot(sclient.app.state.qira, entry)
  assert src.startswith("digraph G {") and '"%x"' % entry in src
