"""Unit tests for the REST read API (Task 19), in-process with Starlette's TestClient.

The app serves a copy of the golden ``loop`` trace (``tests/fixtures/golden/loop``) for
``tests/fixtures/bin/loop``; each endpoint's answer is compared with what ``qira.core`` returns
for the same query and with ``golden/loop/queries.json``.
"""

from __future__ import annotations

import json
import os
import shutil

import pytest
from conftest import FIXTURES, LOOP
from fastapi.testclient import TestClient

from qira.config import Settings
from qira.core.models import TraceMeta
from qira.core.trace import Trace, TraceStore
from qira.server import create_app
from qira.server.services import sample_clnums

pytestmark = pytest.mark.unit

GOLDEN = os.path.join(FIXTURES, "golden", "loop")
QUERIES = json.load(open(os.path.join(GOLDEN, "queries.json")))
API = "/api/v1"


@pytest.fixture
def trace_dir(tmp_path):
  d = tmp_path / "traces"
  shutil.copytree(GOLDEN, d)
  (d / "queries.json").unlink()
  # give the trace an environment, which the API must never serve (A10)
  meta = TraceMeta.load(d / "0.meta.json")
  meta.model_copy(update={"env": {"SECRET_TOKEN": "hunter2-do-not-leak"}}).save(d / "0.meta.json")
  return d


@pytest.fixture
def settings(trace_dir, tmp_path):
  return Settings(_env_file=None, trace_dir=trace_dir, cache_dir=tmp_path / "cache")


@pytest.fixture
def client(settings):
  with TestClient(create_app(settings, binary=LOOP)) as c:
    yield c


@pytest.fixture
def trace(client, trace_dir):
  """The same trace opened through qira.core, as the server's program sees it."""
  program = client.app.state.qira.program
  return Trace.open(TraceStore(str(trace_dir)), 0, program.static, program.arch)


def get(client, path, **params):
  r = client.get(API + path, params=params)
  assert r.status_code == 200, r.text
  return r.json()


def test_health_program_arch(client):
  assert get(client, "/health")["status"] == "ok"
  prog = get(client, "/program")
  assert prog["arch"] == "x86_64" and prog["format"] == "elf" and prog["path"] == LOOP
  arch = get(client, "/arch")
  assert arch["register_size"] == 8 and arch["register_names"][16] == "RIP"


def test_traces_list_and_detail(client):
  (t,) = get(client, "/traces")
  assert t == {
    "fork": 0,
    "parent": None,
    "start_clnum": 0,
    "minclnum": QUERIES["minclnum"],
    "maxclnum": QUERIES["maxclnum"],
    "threads": 1,
    "finished": True,
  }
  d = get(client, "/traces/0")
  assert d["meta"]["tracer"] == "qemu-plugin" and d["meta"]["argv"] == []


@pytest.mark.parametrize("clnum", QUERIES["clnums"])
def test_registers_match_core_and_golden(client, trace, clnum):
  regs = get(client, "/traces/0/registers", clnum=clnum)
  by_name = {r["name"]: r["value"] for r in regs}
  assert by_name == {k: hex(v) for k, v in trace.registers(clnum).items()}
  assert by_name == QUERIES["queries"][str(clnum)]["registers"]
  assert {r["regactions"] for r in regs} <= {"", "regread", "regwrite", "regreadwrite"}


def test_register_actions_describe_the_next_instruction(client, trace):
  clnum = 37
  regs = {r["name"]: r for r in get(client, "/traces/0/registers", clnum=clnum)}
  nxt = trace.db.changes(clnum + 1, 50)
  names = trace.arch.register_names
  for c in nxt:
    if c["type"] == "W":
      assert regs[names[c["address"] // 8]]["regactions"] in ("regwrite", "regreadwrite")
    if c["type"] == "R":
      assert regs[names[c["address"] // 8]]["regactions"] in ("regread", "regreadwrite")


@pytest.mark.parametrize("clnum", QUERIES["clnums"])
def test_memory_matches_core_and_golden(client, trace, clnum):
  q = QUERIES["queries"][str(clnum)]["memory"]
  n = len(q["bytes"])
  mem = get(client, "/traces/0/memory", clnum=clnum, address=q["address"], length=n)
  assert mem["address"] == q["address"] and mem["length"] == n and mem["ptrsize"] == 8
  assert mem["data"] == trace.memory(clnum, int(q["address"], 16), n)
  assert mem["data"] == [None if b is None else int(b, 16) for b in q["bytes"]]


def test_memory_fills_from_the_static_image(client, trace):
  mem = get(client, "/traces/0/memory", clnum=0, address="0x400536", length=4)
  assert mem["data"] == [0x55, 0x48, 0x89, 0xE5]  # push rbp; mov rbp, rsp


def test_instructions_match_core(client, trace):
  rows = get(client, "/traces/0/instructions", clnum=37, before=3, after=4)
  assert [r["clnum"] for r in rows] == [34, 35, 36, 37, 38, 39, 40]
  dmap = trace.analyse().dmap
  in_slice = set()
  from qira.core import analysis

  in_slice = set(analysis.slice(trace.db, 37))
  for r in rows:
    (i_rec,) = trace.db.changes(r["clnum"], 1)
    assert r["address"] == hex(i_rec["address"]) and r["size"] == i_rec["data"]
    insn = trace.static[i_rec["address"]]["instruction"]
    assert r["instruction"] == insn.render(trace.registers(r["clnum"]))
    assert r["depth"] == dmap[r["clnum"] - trace.minclnum()]
    assert r["slice"] == (r["clnum"] in in_slice)


def test_instructions_stop_at_the_ends(client):
  rows = get(client, "/traces/0/instructions", clnum=1, before=10, after=2)
  assert [r["clnum"] for r in rows] == [1, 2]  # clnum 0 is the initial state, no instruction
  rows = get(client, "/traces/0/instructions", clnum=QUERIES["maxclnum"], before=0, after=10)
  assert [r["clnum"] for r in rows] == [QUERIES["maxclnum"]]


def test_clnums_filters_types_and_limit(client, trace):
  every = get(client, "/traces/0/clnums", clnum=37)
  assert [(c["type"], int(c["address"], 16)) for c in every] == [
    (c["type"], c["address"]) for c in trace.db.changes(37, 0)
  ]
  writes = get(client, "/traces/0/clnums", clnum=37, types="W", limit=1)
  assert len(writes) == 1 and writes[0]["type"] == "W"


def test_changes_lists_the_clnums_of_an_address(client, trace):
  addr = trace.db.changes(37, 1)[0]["address"]
  ch = get(client, "/traces/0/changes", address=hex(addr), type="I")
  assert ch["clnums"] == trace.db.clnums_by_address(addr, "I", 0, trace.maxclnum() + 1, 0)
  assert 37 in ch["clnums"] and ch["address"] == hex(addr)
  ranged = get(client, "/traces/0/changes", address=str(addr), type="I", start=38, end=38)
  assert ranged["clnums"] == []


def test_sample_clnums_thins_long_lists():
  assert sample_clnums([1, 2, 3], 10, 2) == [1, 2, 3]
  found = list(range(0, 1000, 2))  # 500 clnums
  out = sample_clnums(found, 100, 500)
  assert out == sorted(out) and set(out) <= set(found)
  assert {492, 494, 496, 498, 500, 502, 504, 506, 508} <= set(out)  # around the focus
  assert len(out) < 30
  assert all(b - a >= 2 for a, b in zip(out, out[1:], strict=False))


def test_strace_timeline_threads_pmaps_match_core(client, trace):
  sc = get(client, "/traces/0/strace")
  assert [(s["clnum"], s["name"]) for s in sc] == [(s.clnum, s.name) for s in trace.syscalls()]
  assert sc[0]["args"] == [hex(a) for a in trace.syscalls()[0].args]
  tl = get(client, "/traces/0/timeline")
  a = trace.analyse()
  assert tl["picture"] == a.picture and tl["maxdepth"] == a.maxd
  assert tl["picture"].startswith("data:image/png;base64,")
  (thread,) = get(client, "/traces/0/threads")
  assert thread["first_clnum"] == 0 and thread["last_clnum"] == QUERIES["maxclnum"]
  pages = get(client, "/pmaps")
  assert {p["address"]: p["kind"] for p in pages} == {
    hex(k): v for k, v in trace.db.pmaps().items()
  }


def test_tid_parameter_reaches_the_query(client, trace):
  tid = get(client, "/traces/0/threads")[0]["tid"]
  # a format 1 trace has no _tidmap: its only thread is the whole trace
  for path in ("registers", "instructions", "clnums"):
    assert get(client, "/traces/0/" + path, clnum=37, tid=tid) == get(
      client, "/traces/0/" + path, clnum=37
    )
  r = client.get(API + "/traces/0/registers", params={"clnum": 37, "tid": tid + 1})
  assert r.status_code == 422 and "no thread" in r.json()["detail"]


def test_env_is_never_served(client):
  paths = [
    "/health",
    "/program",
    "/arch",
    "/pmaps",
    "/traces",
    "/traces/0",
    "/traces/0/strace",
    "/traces/0/timeline",
    "/traces/0/threads",
  ]
  for p in paths:
    r = client.get(API + p)
    assert r.status_code == 200
    assert "hunter2" not in r.text and "SECRET_TOKEN" not in r.text
    assert "env" not in _keys(r.json()), p
  assert (
    "env"
    not in client.get(API + "/openapi.json").json()["components"]["schemas"]["TraceMetaOut"][
      "properties"
    ]
  )


def _keys(value):
  if isinstance(value, dict):
    return set(value) | set().union(*(_keys(v) for v in value.values()))
  if isinstance(value, list):
    return set().union(*(_keys(v) for v in value)) if value else set()
  return set()


@pytest.mark.parametrize(
  "path",
  [
    "/traces/9",
    "/traces/9/registers?clnum=1",
    "/traces/9/memory?clnum=1&address=0",
    "/traces/9/instructions?clnum=1",
    "/traces/9/timeline",
  ],
)
def test_unknown_trace_is_404(client, path):
  r = client.get(API + path)
  assert r.status_code == 404 and "no trace 9" in r.json()["detail"]


@pytest.mark.parametrize(
  "path",
  [
    "/traces/0/registers",  # clnum missing
    "/traces/0/registers?clnum=-1",
    "/traces/0/memory?clnum=1&address=zz",
    "/traces/0/memory?clnum=1&address=0&length=0",
    "/traces/0/memory?clnum=1&address=0&length=99999999",
    "/traces/0/clnums?clnum=1&types=X",
    "/traces/0/changes?address=0x10&type=Q",
    "/traces/x/registers?clnum=1",
  ],
)
def test_bad_parameters_are_422(client, path):
  assert client.get(API + path).status_code == 422


def test_without_a_program(tmp_path):
  settings = Settings(_env_file=None, trace_dir=tmp_path, cache_dir=tmp_path / "cache")
  with TestClient(create_app(settings)) as c:
    assert c.get(API + "/health").status_code == 200
    assert c.get(API + "/program").status_code == 404
    assert c.get(API + "/traces").json() == []


def test_the_program_comes_from_the_traces(settings, trace_dir):
  # no binary given: the lowest trace's meta.json names it
  meta = TraceMeta.load(trace_dir / "0.meta.json")
  meta.model_copy(update={"binary_path": os.path.realpath(LOOP)}).save(trace_dir / "0.meta.json")
  with TestClient(create_app(settings)) as c:
    assert c.get(API + "/program").json()["path"] == os.path.realpath(LOOP)


def test_openapi_document(client):
  spec = client.get(API + "/openapi.json").json()
  assert spec["info"]["title"] == "QIRA"
  for p in (
    "/traces",
    "/traces/{fork}/registers",
    "/traces/{fork}/memory",
    "/traces/{fork}/threads",
  ):
    assert API + p in spec["paths"]


def test_a_replaced_log_is_opened_again(client, trace_dir):
  """The backend rewrites a finished log atomically (R records); the server reopens it."""
  from qira.core import log

  state = client.app.state.qira
  before = state.trace(0)
  assert state.trace(0) is before  # cached while the file is the same
  path = str(trace_dir / "0")
  with open(path, "rb") as f:
    data = f.read()
  log.replace_file(path, data)
  after = state.trace(0)
  assert after is not before and after.maxclnum() == before.maxclnum()
