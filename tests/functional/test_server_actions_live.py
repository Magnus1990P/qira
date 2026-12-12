"""Functional tests for the REST actions (Task 27) with the real tracer.

* ``POST /runs`` on ``loop`` creates a trace that ``GET /traces`` lists;
* ``POST /traces/0/fork`` on ``forktest`` with a legacy ``pending`` register edit at the
  ``exit_group`` clnum gives the child test_fork_replay.py expects (exit status 42), and
  ``DELETE`` removes it;
* the Graphviz layout runs ``dot`` in a temporary directory (a stand-in ``dot`` on PATH, since
  Graphviz is not installed on the host; see the Task 27 report).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import time

import pytest
from conftest import FIXTURES
from fastapi.testclient import TestClient

from qira.config import Settings
from qira.core import arch as _arch
from qira.server import create_app

API = "/api/v1"
LOOP = os.path.join(FIXTURES, "bin", "x86_64", "loop")
FORKTEST = os.path.join(FIXTURES, "bin", "x86_64", "forktest")
_plugin = Settings(_env_file=None).plugin

pytestmark = pytest.mark.functional
needs_tracer = pytest.mark.skipif(
  not os.path.exists(_plugin) or shutil.which("qemu-x86_64") is None or not shutil.which("setarch"),
  reason="needs libqira.so, qemu-x86_64 and setarch (devenv shell)",
)


def _settings(tmp_path, **kw):
  return Settings(
    _env_file=None,
    trace_dir=tmp_path / "t",
    asm_file=tmp_path / "asm",
    cache_dir=tmp_path / "c",
    **kw,
  )


def _wait_exited(client, run_id, timeout=60):
  end = time.time() + timeout
  while True:
    run = client.get(API + "/runs/%d" % run_id).json()
    if run["state"] != "running":
      return run
    assert time.time() < end, "run %d did not finish" % run_id
    time.sleep(0.05)


@needs_tracer
def test_post_runs_creates_a_listed_trace(tmp_path):
  (tmp_path / "t").mkdir()
  with TestClient(create_app(_settings(tmp_path), binary=LOOP)) as c:
    assert c.get(API + "/traces").json() == []
    run = c.post(API + "/runs", json={"stdin": "empty"}).json()
    done = _wait_exited(c, run["run_id"])
    assert done["state"] == "exited" and done["returncode"] == 0
    (t,) = c.get(API + "/traces").json()
    assert t["fork"] == run["run_id"] and t["finished"] and t["maxclnum"] > 100


@needs_tracer
def test_fork_over_rest_with_a_pending_register_edit(tmp_path):
  (tmp_path / "t").mkdir()
  rdi = _arch.by_name("x86_64").register_index("RDI") * 8
  with TestClient(create_app(_settings(tmp_path), binary=FORKTEST)) as c:
    parent = c.post(API + "/runs", json={"stdin": "empty"}).json()
    done = _wait_exited(c, parent["run_id"])
    assert done["forks"] == [1]  # the guest fork() child
    exit_sc = next(s for s in c.get(API + "/traces/0/strace").json() if s["name"] == "exit_group")
    last = exit_sc["clnum"]

    body = {"clnum": last, "pending": [{"daddr": hex(rdi), "ddata": "000000000000002a"}]}
    r = c.post(API + "/traces/0/fork", json=body)
    assert r.status_code == 201, r.text
    child = _wait_exited(c, r.json()["run_id"])
    assert child["kind"] == "fork" and child["parent_id"] == 0 and child["returncode"] == 42
    cid = child["run_id"]
    forks = {t["fork"]: t for t in c.get(API + "/traces").json()}
    assert forks[cid]["parent"] == 0 and forks[cid]["start_clnum"] == last
    with open(tmp_path / "t" / ("%d_syscalls.jsonl" % cid)) as f:
      calls = [json.loads(line) for line in f if line.strip()]
    assert next(s for s in calls if s["name"] == "exit_group")["args"][0] == 42

    assert c.delete(API + "/traces/%d" % cid).status_code == 204
    assert cid not in {t["fork"] for t in c.get(API + "/traces").json()}
    assert not list((tmp_path / "t").glob("%d*" % cid))


def test_graph_layout_runs_dot(tmp_path, monkeypatch):
  bindir = tmp_path / "bin"
  bindir.mkdir()
  fake = bindir / "dot"  # echoes its input, tagged with the -T format it was given
  fake.write_text('#!/bin/sh\necho "format $1"\ncat "$2"\n')
  fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
  monkeypatch.setenv("PATH", "%s:%s" % (bindir, os.environ["PATH"]))
  (tmp_path / "t").mkdir()
  with TestClient(create_app(_settings(tmp_path, with_static=True), binary=LOOP)) as c:
    entry = c.app.state.qira.program.static["entry"]
    r = c.get(API + "/static/graph/%s" % hex(entry), params={"format": "svg"})
    assert r.status_code == 200, r.text
    assert r.text.startswith("format -Tsvg\ndigraph G {")
    r = c.post(
      API + "/static/dot", content="digraph { a -> b }", headers={"content-type": "text/plain"}
    )
    assert r.status_code == 200 and "a -> b" in r.text
