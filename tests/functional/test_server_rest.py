"""Functional tests for the REST read API (Task 19) on traces made by the plugin.

``loop`` and ``threads`` (x86_64) are traced with the QEMU plugin into a temporary directory,
served in-process, and the answers compared with ``qira.core``'s at several clnums; the OpenAPI
document is checked with openapi-spec-validator. Skipped unless qemu and the plugin are present.
"""

from __future__ import annotations

import os
import shutil

import pytest
from conftest import FIXTURES
from fastapi.testclient import TestClient
from openapi_spec_validator import validate

from qira.config import Settings
from qira.core.program import Program
from qira.core.tracers.qemu_plugin import QemuPluginBackend
from qira.server import create_app

API = "/api/v1"
LOOP = os.path.join(FIXTURES, "bin", "x86_64", "loop")
THREADS = os.path.join(FIXTURES, "bin", "x86_64", "threads")
_plugin = Settings(_env_file=None).plugin

needs_tracer = [
  pytest.mark.skipif(not os.path.exists(_plugin), reason="libqira.so not built"),
  pytest.mark.skipif(shutil.which("qemu-x86_64") is None, reason="no qemu-x86_64 (devenv shell)"),
]
pytestmark = pytest.mark.functional


def _serve(tmp_path, binary):
  settings = Settings(
    _env_file=None, trace_dir=tmp_path / "t", asm_file=tmp_path / "asm", cache_dir=tmp_path / "c"
  )
  result = QemuPluginBackend(settings).trace(binary, [])
  program = Program(binary, settings)
  return settings, result, program.open_trace(result.run_id)


def _get(client, path, **params):
  r = client.get(API + path, params=params)
  assert r.status_code == 200, r.text
  return r.json()


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_tracer)])
def test_loop_answers_as_core_does(tmp_path, _):
  settings, result, trace = _serve(tmp_path, LOOP)
  mn, mx = trace.minclnum(), trace.maxclnum()
  with TestClient(create_app(settings, binary=LOOP)) as c:
    (summary,) = _get(c, "/traces")
    assert summary["maxclnum"] == mx and summary["finished"] and summary["parent"] is None
    sp = trace.arch.register_index("RSP")
    for clnum in sorted({mn + 1, (mn + mx) // 2, mx - 1, mx}):
      regs = {r["name"]: r["value"] for r in _get(c, "/traces/0/registers", clnum=clnum)}
      assert regs == {k: hex(v) for k, v in trace.registers(clnum).items()}
      rsp = trace.raw_registers(clnum)[sp]
      mem = _get(c, "/traces/0/memory", clnum=clnum, address=hex(rsp), length=64)
      assert mem["data"] == trace.memory(clnum, rsp, 64)
      rows = _get(c, "/traces/0/instructions", clnum=clnum, before=2, after=2)
      for r in rows:
        (i_rec,) = trace.db.changes(r["clnum"], 1)
        assert int(r["address"], 16) == i_rec["address"] and r["instruction"]
    assert "env" not in _get(c, "/traces/0")["meta"]


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_tracer)])
def test_threads_endpoint_and_tid_queries(tmp_path, _):
  settings, result, trace = _serve(tmp_path, THREADS)
  with TestClient(create_app(settings, binary=THREADS)) as c:
    threads = _get(c, "/traces/0/threads")
    assert len(threads) == len(trace.threads()) > 1
    assert _get(c, "/traces")[0]["threads"] == len(threads)
    worker = next(t for t in threads if t["parent_tid"] is not None and t["first_clnum"])
    tid, first = worker["tid"], worker["first_clnum"]
    regs = {r["name"]: r["value"] for r in _get(c, "/traces/0/registers", clnum=first, tid=tid)}
    assert regs == {k: hex(v) for k, v in trace.registers(first, tid).items()}
    rows = _get(c, "/traces/0/instructions", clnum=first, before=0, after=10, tid=tid)
    assert rows and all(trace.tid(r["clnum"]) == tid for r in rows)
    other = _get(c, "/traces/0/clnums", clnum=first, tid=threads[0]["tid"])
    assert trace.tid(first) == tid and other == []  # the main thread did not run that clnum


def test_openapi_document_validates(tmp_path):
  settings = Settings(_env_file=None, trace_dir=tmp_path, cache_dir=tmp_path / "c")
  with TestClient(create_app(settings)) as c:
    spec = c.get(API + "/openapi.json").json()
  validate(spec)
  assert spec["openapi"].startswith("3.")
