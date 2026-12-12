"""Unit tests for the WebSocket (Task 20): envelopes, the hub, the trace watcher, the endpoint.

No tracer runs: the run manager drives the fake backend of ``tests/fake_runs.py``, and the
watcher looks at a copy of the golden ``loop`` trace.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil

import anyio
import pytest
from conftest import FIXTURES, LOOP
from fake_runs import FakeBackend
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qira.config import Settings
from qira.core.runs import RunManager
from qira.server import create_app, ws
from qira.server import schemas as s
from qira.server.state import ServerState
from qira.server.watcher import TraceWatcher

pytestmark = pytest.mark.unit

GOLDEN = os.path.join(FIXTURES, "golden", "loop")


# ---- envelopes ------------------------------------------------------------------------------
SERVER_MESSAGES = [
  ws.TraceAdded(
    payload=s.TraceSummary(
      fork=0, parent=None, start_clnum=0, minclnum=0, maxclnum=9, threads=1, finished=False
    )
  ),
  ws.TraceRemoved(payload=ws.ForkPayload(fork=3)),
  ws.TraceUpdated(payload=ws.TraceRange(fork=0, minclnum=0, maxclnum=10)),
  ws.TimelineUpdated(
    payload=s.TimelineOut(fork=0, minclnum=0, maxclnum=10, maxdepth=1, picture=None)
  ),
  ws.StraceAppend(
    payload=ws.StracePayload(
      fork=0,
      entries=[s.SyscallOut(clnum=1, pid=2, name="read", args=[0, 0x7FFF0000], ret=1, text="")],
    )
  ),
  ws.PmapsUpdated(payload=ws.PmapsPayload(pages=[s.PageOut(address=0x400000, kind="instruction")])),
  ws.ThreadSpawned(
    payload=ws.ThreadPayload(
      fork=0,
      thread=s.ThreadOut(
        tid=5,
        parent_tid=4,
        spawn_clnum=3,
        start_pc=0x401000,
        first_clnum=4,
        last_clnum=None,
        exit_clnum=None,
        instructions=0,
        switches=0,
        forked=False,
      ),
    )
  ),
  ws.AnalysisReady(payload=ws.ForkPayload(fork=0)),
  ws.RunStdout(payload=ws.RunStdoutPayload(run_id=1, data="hi\n", raw="aGkK")),
  ws.RunExited(payload=ws.RunExitedPayload(run_id=1, code=0, state="exited")),
  ws.ErrorMessage(payload=ws.ErrorPayload(message="bad")),
]


@pytest.mark.parametrize("message", SERVER_MESSAGES, ids=lambda m: m.type)
def test_server_messages_round_trip(message):
  text = message.model_dump_json()
  back = ws.server_message.validate_json(text)
  assert back == message and json.loads(text)["type"] == message.type
  assert set(json.loads(text)) == {"type", "payload"}


def test_addresses_are_hex_strings_on_the_wire():
  text = SERVER_MESSAGES[4].model_dump_json()
  assert json.loads(text)["payload"]["entries"][0]["args"] == ["0x0", "0x7fff0000"]


@pytest.mark.parametrize(
  "text,kind",
  [
    ('{"type": "subscribe", "payload": {"forks": [0, 1]}}', ws.Subscribe),
    ('{"type": "subscribe"}', ws.Subscribe),
    ('{"type": "unsubscribe", "payload": {"forks": null}}', ws.Unsubscribe),
    ('{"type": "run.stdin", "payload": {"run_id": 3, "data": "x\\n", "eof": true}}', ws.RunStdin),
  ],
)
def test_client_messages_parse(text, kind):
  assert isinstance(ws.client_message.validate_json(text), kind)


@pytest.mark.parametrize(
  "text",
  [
    '{"type": "launch.missiles", "payload": {}}',  # unknown type
    '{"payload": {}}',  # no type
    '{"type": "run.stdin"}',  # payload required
    '{"type": "run.stdin", "payload": {"run_id": 1, "data": "x", "extra": 1}}',
    '{"type": "subscribe", "payload": {"forks": "all"}}',
    '{"type": "trace.updated", "payload": {"fork": 0, "minclnum": 0, "maxclnum": 1}}',  # server-only
    "not json",
  ],
)
def test_bad_client_messages_are_rejected(text):
  with pytest.raises(ValidationError):
    ws.client_message.validate_json(text)


# ---- the hub --------------------------------------------------------------------------------
def test_fork_events_go_to_subscribers_and_the_rest_to_everyone():
  hub = ws.Hub()
  a, b, c = hub.connect(), hub.connect(), hub.connect()
  a.subscribe([0])
  b.subscribe(None)
  hub.publish(ws.TraceUpdated(payload=ws.TraceRange(fork=0, minclnum=0, maxclnum=1)))
  hub.publish(ws.TraceUpdated(payload=ws.TraceRange(fork=1, minclnum=0, maxclnum=1)))
  hub.publish(ws.TraceRemoved(payload=ws.ForkPayload(fork=1)))  # global
  got = {
    name: [json.loads(q.queue.get_nowait()) for _ in range(q.queue.qsize())]
    for name, q in (("a", a), ("b", b), ("c", c))
  }
  assert [(m["type"], m["payload"]["fork"]) for m in got["a"]] == [
    ("trace.updated", 0),
    ("trace.removed", 1),
  ]
  assert len(got["b"]) == 3 and [m["type"] for m in got["c"]] == ["trace.removed"]
  a.unsubscribe(None)
  b.unsubscribe([0])
  assert not a.follows(0) and b.follows(0)  # b still follows everything
  hub.disconnect(c)
  assert c not in hub.clients


def test_the_hub_follows_every_run():
  async def main():
    backend = FakeBackend()
    manager = RunManager(Settings(_env_file=None), backend)
    hub = ws.Hub(manager)
    client = hub.connect()
    await manager.start("/bin/fake")
    backend.handles[0].exit(0, b"hello\xff")
    await manager.wait(0)
    for _ in range(10):
      await asyncio.sleep(0)
    await hub.close()
    return [json.loads(client.queue.get_nowait()) for _ in range(client.queue.qsize())]

  msgs = asyncio.run(main())
  assert [m["type"] for m in msgs] == ["run.started", "run.stdout", "run.exited"]
  assert msgs[1]["payload"] == {"run_id": 0, "data": "hello�", "raw": "aGVsbG//"}
  assert msgs[2]["payload"] == {"run_id": 0, "code": 0, "state": "exited"}


# ---- the trace watcher ---------------------------------------------------------------------
@pytest.fixture
def trace_dir(tmp_path):
  d = tmp_path / "traces"
  shutil.copytree(GOLDEN, d)
  (d / "queries.json").unlink()
  return d


def _state(trace_dir, tmp_path):
  settings = Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "cache")
  return ServerState.load(settings, LOOP)


def test_watcher_reports_a_new_finished_trace_once(trace_dir, tmp_path):
  watcher = TraceWatcher(_state(trace_dir, tmp_path), ws.Hub())
  first = [m.type for m in watcher.poll()]
  assert first[0] == "trace.added"
  assert {
    "trace.updated",
    "strace.append",
    "thread.spawned",
    "timeline.updated",
    "analysis.ready",
    "pmaps.updated",
  } <= set(first)
  assert first.index("timeline.updated") < first.index("analysis.ready")
  assert watcher.poll() == []  # nothing changed


def test_watcher_reports_a_deleted_trace(trace_dir, tmp_path):
  state = _state(trace_dir, tmp_path)
  watcher = TraceWatcher(state, ws.Hub())
  watcher.poll()
  for f in trace_dir.iterdir():
    f.unlink()
  msgs = watcher.poll()
  assert [m.type for m in msgs] == ["trace.removed", "pmaps.updated"]
  assert msgs[0].payload.fork == 0 and msgs[1].payload.pages == []
  assert state.open_traces() == {}


def test_watcher_strace_entries_match_the_rest_api(trace_dir, tmp_path):
  state = _state(trace_dir, tmp_path)
  msgs = TraceWatcher(state, ws.Hub()).poll()
  (sc,) = [m for m in msgs if m.type == "strace.append"]
  from qira.server import services

  assert sc.payload.entries == services.strace(state, 0)


# ---- the endpoint -----------------------------------------------------------------------------
def recv(sock, timeout=5.0):
  """The next message, or fail after ``timeout`` (TestClient's receive has no timeout)."""

  async def get():
    with anyio.fail_after(timeout):
      return await sock._send_rx.receive()

  message = sock.portal.call(get)
  sock._raise_on_close(message)
  return json.loads(message["text"])


@pytest.fixture
def app_client(trace_dir, tmp_path):
  backend = FakeBackend()
  settings = Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "cache")
  app = create_app(settings, binary=LOOP, manager=RunManager(settings, backend), watch_interval=0)
  with TestClient(app) as c:
    yield c, backend


def test_subscribe_answers_with_a_snapshot(app_client):
  c, _ = app_client
  with c.websocket_connect("/api/v1/ws") as sock:
    sock.send_json({"type": "subscribe", "payload": {"forks": [0, 7]}})  # 7 does not exist
    m = recv(sock)
    assert m == {"type": "trace.updated", "payload": {"fork": 0, "minclnum": 0, "maxclnum": 149}}
    sock.send_json({"type": "nonsense"})
    err = recv(sock)
    assert err["type"] == "error" and "bad message" in err["payload"]["message"]


def test_run_stdin_reaches_the_run_and_output_comes_back(app_client):
  c, backend = app_client
  with c.websocket_connect("/api/v1/ws") as sock:
    run = c.post("/api/v1/runs", json={}).json()
    started = recv(sock)
    assert started["type"] == "run.started" and started["payload"]["run_id"] == run["run_id"]
    sock.send_json(
      {"type": "run.stdin", "payload": {"run_id": run["run_id"], "data": "bob\n", "eof": True}}
    )
    h = backend.handles[0]
    for _ in range(200):
      if h.stdin.closed:
        break
      c.portal.call(anyio.sleep, 0.01)
    assert h.stdin.data == b"bob\n" and h.stdin.closed
    c.portal.call(h.exit, 0, b"hello, bob\n")
    out = recv(sock)
    assert out["type"] == "run.stdout" and out["payload"]["data"] == "hello, bob\n"
    assert recv(sock) == {
      "type": "run.exited",
      "payload": {"run_id": run["run_id"], "code": 0, "state": "exited"},
    }
    sock.send_json({"type": "run.stdin", "payload": {"run_id": run["run_id"], "data": "late"}})
    err = recv(sock)
    assert err["type"] == "error" and "no more input" in err["payload"]["message"]
    sock.send_json({"type": "run.stdin", "payload": {"run_id": 99, "data": "x"}})
    assert "no run 99" in recv(sock)["payload"]["message"]
