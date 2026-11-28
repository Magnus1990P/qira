"""qiradb benchmarks (pytest-benchmark): ingest speed, query latency, peak RSS.

These are the numbers a later backend must match or beat (UPGRADE.md §6, Stage 4). The C++
baseline is saved under ``qiradb/benchmarks/``; compare a run against it with::

  uv run pytest qiradb/tests/test_benchmarks.py --benchmark-only \\
    --benchmark-storage=file://qiradb/benchmarks --benchmark-compare

A plain ``uv run pytest`` runs each benchmark too, so they also act as smoke tests.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import time

import pytest

from qira.core.log import IS_MEM, IS_START, IS_VALID, IS_WRITE, write_log

pytestmark = pytest.mark.functional

V, W, M, INS = IS_VALID, IS_WRITE, IS_MEM, IS_START
INSTRUCTIONS = 20_000  # synthetic workload: 8 records per instruction -> 160k records
RECORDS_PER_INSN = 8


def synthetic(n=INSTRUCTIONS):
  """An x86_64-shaped log: I, 2 R, 3 W (rsp, rax, rip), a load and a store per instruction."""
  out = []
  for c in range(n):
    sp = 0x7FFF0000 - 8 * (c % 512)
    out += [
      (0x400000 + 4 * (c % 4096), 4, c, V | INS),
      (4 * 8, sp, c, V | 64),
      (0, c, c, V | 64),
      (4 * 8, sp - 8, c, V | W | 64),
      (0, c + 1, c, V | W | 64),
      (16 * 8, 0x400004 + 4 * (c % 4096), c, V | W | 64),
      (0x601000 + 8 * (c % 256), c, c, V | M | 64),
      (sp - 8, c * 3, c, V | W | M | 64),
    ]
  return out


@pytest.fixture(scope="session")
def synthetic_log(tmp_path_factory):
  path = tmp_path_factory.mktemp("bench") / "0"
  write_log(str(path), synthetic())
  return path


@pytest.fixture(scope="module")
def trace(backend, synthetic_log):
  """The synthetic log, opened and indexed once for the query benchmarks."""
  return _ingest(backend, synthetic_log)


def _ingest(backend, path):
  t = backend.PyTrace(str(path), 0, 8, 30, False)
  end = time.time() + 60
  while t.get_maxclnum() != INSTRUCTIONS - 1 or not t.did_update():
    if time.time() > end:
      raise TimeoutError("ingest did not finish")
    time.sleep(0.001)
  return t


def test_bench_ingest(benchmark, backend, synthetic_log):
  """Open a 160k-record log and wait until it is indexed (includes the backend's poll delay)."""
  t = benchmark.pedantic(_ingest, args=(backend, synthetic_log), rounds=5, iterations=1)
  benchmark.extra_info["records"] = INSTRUCTIONS * RECORDS_PER_INSN
  assert t.get_maxclnum() == INSTRUCTIONS - 1


def test_bench_fetch_registers(benchmark, trace):
  mid = trace.get_maxclnum() // 2
  assert len(benchmark(trace.fetch_registers, mid)) == 30


def test_bench_fetch_memory_page(benchmark, trace):
  sp = trace.fetch_registers(-1)[4] & ~0xFFF  # the stack page at the end of the trace
  assert len(benchmark(trace.fetch_memory, -1, sp, 0x1000)) == 0x1000


def test_bench_fetch_changes_by_clnum(benchmark, trace):
  mid = trace.get_maxclnum() // 2
  assert benchmark(trace.fetch_changes_by_clnum, mid, 0)


def test_bench_fetch_clnums_by_address_and_type(benchmark, trace):
  # every instruction writes RIP (register 16): the longest posting list in the trace
  out = benchmark(trace.fetch_clnums_by_address_and_type, 16 * 8, "W", 0, 0xFFFFFFFF, 0)
  assert len(out) == INSTRUCTIONS


def test_bench_get_pmaps(benchmark, trace):
  assert "instruction" in benchmark(trace.get_pmaps).values()


PEAK_RSS = textwrap.dedent(
  """
  import importlib, sys, time
  # VmHWM (peak RSS of this address space, KiB) rather than ru_maxrss, which Linux carries
  # over from the parent (pytest) across fork + exec
  def hwm():
    with open("/proc/self/status") as f:
      return int(next(l for l in f if l.startswith("VmHWM:")).split()[1])
  backend = importlib.import_module(sys.argv[1])
  before = hwm()
  t = backend.PyTrace(sys.argv[2], 0, 8, 30, False)
  while t.get_maxclnum() != int(sys.argv[3]) or not t.did_update():
    time.sleep(0.001)
  after = hwm()
  print(before, after, file=sys.stderr)  # qiradb's own progress goes to stdout
  """
)


def test_bench_peak_rss(benchmark, backend, synthetic_log):
  """Peak RSS of a fresh interpreter that ingests the synthetic log (KiB, recorded in extra_info)."""

  def run():
    out = subprocess.run(
      [sys.executable, "-c", PEAK_RSS, backend.__name__, str(synthetic_log), str(INSTRUCTIONS - 1)],
      check=True,
      capture_output=True,
      text=True,
      timeout=120,
    )
    return [int(x) for x in out.stderr.split()]

  before, after = benchmark.pedantic(run, rounds=1, iterations=1)
  benchmark.extra_info.update(
    records=INSTRUCTIONS * RECORDS_PER_INSN,
    rss_before_kib=before,
    peak_rss_kib=after,
    ingest_rss_kib=after - before,
  )
  assert after > before  # indexing 160k records must allocate: else the measurement is broken
