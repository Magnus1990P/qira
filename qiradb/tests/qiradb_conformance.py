"""Constants and helpers shared by the qiradb conformance tests (imported by name).

Not in ``conftest``: test modules import these by name, and ``tests/conftest.py`` is the one
that ``from conftest import`` must find.
"""

from __future__ import annotations

import time
from pathlib import Path

# QIRA_DB_BACKEND value -> importable module that provides PyTrace
BACKENDS = {"cpp": "qiradb", "rust": "qiradb_rs"}

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "fixtures" / "golden"
GOLDEN_LOOP = GOLDEN / "loop" / "0"  # x86_64 plugin capture, layout in 0.meta.json
HELLO_TRACE = REPO / "tests" / "fixtures" / "bin" / "hello_trace"  # i386 log, 4 x 9 registers
LEGACY_LOOP = REPO / "samples" / "legacy" / "0"  # local only (UPGRADE.md "Legacy reference")

MAXCLNUM_LATEST = -1  # the "latest" clnum argument of fetch_registers / fetch_memory


def wait_ingested(trace, timeout: float = 10.0) -> None:
  """Wait for the ingest pass that ``did_update()`` reports (True once per pass)."""
  end = time.time() + timeout
  while not trace.did_update():
    if time.time() > end:
      raise TimeoutError("qiradb did not report an ingest pass")
    time.sleep(0.005)
