"""Golden-fixture checks (Stage 0, Task 9).

Reloads the committed golden traces under ``tests/fixtures/golden/`` and asserts that
regenerating their ``queries.json`` from the committed trace bytes reproduces the
committed file.  This guards the qiradb reader and the log format against regressions
**without** needing the legacy tracer or the legacy podman image: the fixtures are plain
committed bytes, so these tests read qiradb only (no qemu) and run in CI.

See ``tests/fixtures/golden/README.md`` and ``docs/tasks/9-stage0-golden.md``.
"""

import json
import os

import compare_traces as ct
import pytest
from conftest import FIXTURES, HELLO_TRACE

pytestmark = pytest.mark.functional

GOLDEN = os.path.join(FIXTURES, "golden")


def _load_json(path):
  with open(path) as f:
    return json.load(f)


def _canon(obj):
  """Normalise a query dict (types + key order) for exact comparison."""
  return json.dumps(obj, sort_keys=True)


def test_loop_golden_queries_reproduce():
  """loop/queries.json is exactly what the reader produces from loop/0."""
  d = os.path.join(GOLDEN, "loop")
  committed = _load_json(os.path.join(d, "queries.json"))
  regenerated = ct.export_queries(
    os.path.join(d, "0"), 0, committed["arch"], clnums=committed["clnums"]
  )
  assert _canon(regenerated) == _canon(committed)


def test_loop_golden_instruction_sequence():
  """The loop fixture still has the Task 2 headline: 149 main-binary instructions."""
  t = ct.load_trace(os.path.join(GOLDEN, "loop"))
  assert t.type_counts()["I"] == 149
  seq, name = ct._main_insn_offsets(t)
  assert name == "loop"
  assert len(seq) == 149


def test_hello_trace_golden_queries_reproduce():
  """hello_trace/queries.json reproduces from the committed i386 log (not duplicated)."""
  committed = _load_json(os.path.join(GOLDEN, "hello_trace", "queries.json"))
  regenerated = ct.export_queries(HELLO_TRACE, 0, committed["arch"], clnums=committed["clnums"])
  assert _canon(regenerated) == _canon(committed)
