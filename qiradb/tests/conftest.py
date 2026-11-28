"""Shared fixtures of the qiradb conformance suite.

The suite is the contract for every qiradb backend. ``QIRA_DB_BACKEND`` picks the backend under
test: ``cpp`` (default, the ``qiradb`` package: C++ + Cython) or, from Stage 4, ``rust``. A
backend is any module exposing ``PyTrace(filename, trace_index, register_size, register_count,
is_big_endian)`` with the query methods the tests call.
"""

from __future__ import annotations

import importlib
import os

import pytest

from qira.core import log as qlog

from .qiradb_conformance import BACKENDS, wait_ingested


@pytest.fixture(scope="session")
def backend():
  """The qiradb backend module under test (``QIRA_DB_BACKEND``, default ``cpp``)."""
  name = os.environ.get("QIRA_DB_BACKEND", "cpp")
  if name not in BACKENDS:
    raise pytest.UsageError(
      "QIRA_DB_BACKEND=%r is not one of %s" % (name, ", ".join(sorted(BACKENDS)))
    )
  try:
    return importlib.import_module(BACKENDS[name])
  except ImportError as e:  # a selected backend that is not built is an error, not a skip
    raise pytest.UsageError(
      "QIRA_DB_BACKEND=%s: cannot import %s: %s" % (name, BACKENDS[name], e)
    ) from e


@pytest.fixture
def make_trace(backend, tmp_path):
  """Write ``changes`` as a log with ``qira.core.log`` and open it (waits for the ingest)."""
  counter = iter(range(1_000_000))

  def _make(changes, register_size=8, register_count=17, big_endian=False, wait=True):
    path = tmp_path / str(next(counter))
    qlog.write_log(str(path), changes)
    t = backend.PyTrace(str(path), 0, register_size, register_count, big_endian)
    if wait and changes:
      wait_ingested(t)
    return t

  return _make
