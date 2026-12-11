"""qiradb conformance: multithreaded traces (Task 16).

A multithreaded trace has a ``<log>_tidmap`` (``(u32 start_clnum, u32 tid)`` pairs, one per thread
switch) and a log whose records are not all in clnum order: a thread's register writes and memory
accesses can be written after another thread's instruction. The backend indexes records by their
clnum, keeps a register history per thread, and filters queries by thread.
"""

from __future__ import annotations

import struct

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from qira.core.log import IS_MEM, IS_START, IS_VALID, IS_WRITE, write_log

from .qiradb_conformance import wait_ingested
from .refmodel import RefTrace

pytestmark = pytest.mark.unit

V, W, M, INS = IS_VALID, IS_WRITE, IS_MEM, IS_START
A, B = 101, 202  # two thread ids


def _open(backend, path, changes, tidmap, register_size=8, register_count=4, big_endian=False):
  """Write the log and its tidmap (before opening: the backend reads it on its ingest pass)."""
  write_log(str(path), changes)
  if tidmap is not None:
    with open(str(path) + "_tidmap", "wb") as f:
      f.write(b"".join(struct.pack("<II", start, tid) for start, tid in tidmap))
  t = backend.PyTrace(str(path), 0, register_size, register_count, big_endian)
  if changes:
    wait_ingested(t)
  return t


# Thread A runs clnums 1-2, B runs 3, A runs 4. A's register write of clnum 2 is written after B's
# instruction (where the tracer sees it: at A's next instruction), and B's store of clnum 3 after
# A's instruction 4.
TWO_THREADS = [
  (0x1000, 4, 1, V | INS),
  (0, 0xA1, 1, V | W | 64),  # A: r0 = 0xA1 at 1
  (0x1004, 4, 2, V | INS),
  (0x2000, 4, 3, V | INS),
  (0, 0xB3, 3, V | W | 64),  # B: r0 = 0xB3 at 3
  (8, 0xA2, 2, V | W | 64),  # A: r1 = 0xA2 at 2, written late
  (0x1008, 4, 4, V | INS),
  (0x8000, 0x55, 3, V | M | W | 8),  # B: store at 3, written late
  (0, 0xA4, 4, V | W | 64),  # A: r0 = 0xA4 at 4
]
TWO_THREADS_MAP = [(0, A), (3, B), (4, A)]


@pytest.fixture
def two(backend, tmp_path):
  return _open(backend, tmp_path / "0", TWO_THREADS, TWO_THREADS_MAP)


def test_fetch_tid(two):
  assert [two.fetch_tid(c) for c in range(6)] == [A, A, A, B, A, A]


def test_get_threads(two):
  assert two.get_threads() == [
    {"tid": A, "first_clnum": 0, "last_clnum": 4, "instructions": 3, "switches": 2},
    {"tid": B, "first_clnum": 3, "last_clnum": 3, "instructions": 1, "switches": 1},
  ]


def test_late_records_belong_to_their_clnum(two):
  c2 = two.fetch_changes_by_clnum(2, 0)
  assert [(c["type"], c["data"]) for c in c2] == [("I", 4), ("W", 0xA2)]
  c3 = two.fetch_changes_by_clnum(3, 0)
  assert [(c["type"], c["address"]) for c in c3] == [("I", 0x2000), ("W", 0), ("S", 0x8000)]
  assert len(two.fetch_changes_by_clnum(3, 2)) == 2  # the limit counts the late ones too
  assert two.fetch_memory(2, 0x8000, 1) == [0]
  assert two.fetch_memory(3, 0x8000, 1) == [0x155]


def test_registers_per_thread(two):
  # the process view: the last write by any thread
  assert two.fetch_registers(3)[:2] == [0xB3, 0xA2]
  # each thread's own registers
  assert two.fetch_registers(3, A)[:2] == [0xA1, 0xA2]
  assert two.fetch_registers(3, B)[:2] == [0xB3, 0]
  assert two.fetch_registers(-1, A)[:2] == [0xA4, 0xA2]
  assert two.fetch_registers(4, 999) == [0, 0, 0, 0]  # unknown thread


def test_tid_filters(two):
  assert two.fetch_changes_by_clnum(3, 0, A) == []
  assert len(two.fetch_changes_by_clnum(3, 0, B)) == 3
  assert two.fetch_clnums_by_address_and_type(0, "W", 0, 10, 0) == [1, 3, 4]
  assert two.fetch_clnums_by_address_and_type(0, "W", 0, 10, 0, A) == [1, 4]
  assert two.fetch_clnums_by_address_and_type(0, "W", 0, 10, 0, B) == [3]
  assert two.fetch_clnums_by_address_and_type(0, "W", 0, 10, 1, A) == [1]


def test_tid_out_of_range(two):
  with pytest.raises(ValueError):
    two.fetch_registers(1, -5)
  with pytest.raises(ValueError):
    two.fetch_changes_by_clnum(1, 0, 2**32)


def test_without_tidmap_there_are_no_threads(backend, tmp_path):
  t = _open(backend, tmp_path / "0", TWO_THREADS, None)
  assert t.get_threads() == []
  assert t.fetch_tid(1) is None
  assert t.fetch_changes_by_clnum(1, 0, A) == []
  assert t.fetch_registers(4, A) == [0, 0, 0, 0]
  assert t.fetch_registers(4)[:2] == [0xA4, 0xA2]  # unfiltered queries are unchanged
  assert len(t.fetch_changes_by_clnum(3, 0)) == 3


def test_reference_model_agrees(tmp_path, backend):
  ref = RefTrace(TWO_THREADS, 8, 4, False, TWO_THREADS_MAP)
  t = _open(backend, tmp_path / "0", TWO_THREADS, TWO_THREADS_MAP)
  assert t.get_threads() == ref.get_threads()
  for c in range(6):
    assert t.fetch_changes_by_clnum(c, 0) == ref.fetch_changes_by_clnum(c, 0)


# ---- property test against the reference model ----------------------------------------------


@st.composite
def threaded_logs(draw):
  """An interleaving of 1-3 threads as the tracer writes it: a thread's pending records (its
  register writes, memory accesses) may land after other threads' instructions."""
  register_size = 8
  register_count = draw(st.integers(1, 6))
  big_endian = draw(st.booleans())
  tids = draw(st.lists(st.integers(0, 2**32 - 1), min_size=1, max_size=3, unique=True))

  changes: list = []
  tidmap: list[tuple[int, int]] = []
  cur: dict[int, int] = {}  # tid -> clnum of its current instruction
  clnum = 0
  last = None

  def pending():  # a record of some thread's current instruction
    tid = draw(st.sampled_from(sorted(cur)))
    if draw(st.booleans()):
      reg = draw(st.integers(0, register_count))  # one slot past the file: ignored
      return (reg * register_size, draw(st.integers(0, 2**64 - 1)), cur[tid], V | W | 64)
    size = draw(st.sampled_from([8, 16, 32, 64]))
    addr = draw(st.integers(0x7FF8, 0x8008))
    kind = draw(st.sampled_from([M, M | W]))
    return (addr, draw(st.integers(0, 2**64 - 1)), cur[tid], V | kind | size)

  for _ in range(draw(st.integers(1, 20))):
    tid = draw(st.sampled_from(tids))
    if cur:
      changes.extend(pending() for _ in range(draw(st.integers(0, 3))))
    clnum += draw(st.integers(1, 2))
    if tid != last:
      tidmap.append((0 if not tidmap and draw(st.booleans()) else clnum, tid))
      last = tid
    changes.append((0x400000 + 4 * draw(st.integers(0, 7)), 4, clnum, V | INS))
    cur[tid] = clnum
    changes.extend(pending() for _ in range(draw(st.integers(0, 3))))
  return changes, tidmap, register_size, register_count, big_endian


@settings(deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(log=threaded_logs())
def test_threaded_backend_matches_reference_model(backend, tmp_path_factory, log):
  changes, tidmap, register_size, register_count, big_endian = log
  path = tmp_path_factory.mktemp("threads") / "0"
  t = _open(backend, path, changes, tidmap, register_size, register_count, big_endian)
  ref = RefTrace(changes, register_size, register_count, big_endian, tidmap)

  hi = ref.get_maxclnum()
  assert t.get_threads() == ref.get_threads()
  for c in [*range(0, hi + 2), -1]:
    for tid in [None, *{tid for _, tid in tidmap}, 12345]:
      assert t.fetch_registers(c, tid) == ref.fetch_registers(c, tid), (c, tid)
      if c >= 0:
        for limit in (0, 2):
          got = t.fetch_changes_by_clnum(c, limit, tid)
          assert got == ref.fetch_changes_by_clnum(c, limit, tid), (c, limit, tid)
    if c >= 0:
      assert t.fetch_tid(c) == ref.fetch_tid(c)
      assert t.fetch_memory(c, 0x7FF8, 24) == ref.fetch_memory(c, 0x7FF8, 24)
  for (address, ttype), _ in list(ref.by_key.items())[:20]:
    for tid in [None, *{tid for _, tid in tidmap}]:
      assert t.fetch_clnums_by_address_and_type(
        address, ttype, 0, hi + 1, 0, tid
      ) == ref.fetch_clnums_by_address_and_type(address, ttype, 0, hi + 1, 0, tid)
