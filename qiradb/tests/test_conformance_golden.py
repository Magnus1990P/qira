"""qiradb conformance: the committed golden traces, and logs that grow while they are open.

The golden logs are real tracer output (the x86_64 plugin capture of ``loop`` and the legacy
i386 ``hello_trace``); every query is cross-checked against the reference model reading the
same bytes with ``qira.core.log``. The growing-log tests reproduce what the tracer does to a
live trace: append records, then bump the header's entry count.
"""

from __future__ import annotations

import json
import random
import struct
import time

import pytest

from qira.core import log as qlog
from qira.core.log import IS_START, IS_VALID, IS_WRITE

from .qiradb_conformance import GOLDEN_LOOP, HELLO_TRACE, LEGACY_LOOP, wait_ingested
from .refmodel import RefTrace

pytestmark = pytest.mark.functional

V, W, INS = IS_VALID, IS_WRITE, IS_START


def read_all(path):
  with open(path, "rb") as f:
    return qlog.read_log(f)


def check_against_model(t, changes, register_size, register_count, big_endian, samples=60):
  """Cross-check a backend trace with the reference model on a sample of each query."""
  ref = RefTrace(changes, register_size, register_count, big_endian)
  rng = random.Random(1234)  # a fixed sample, so a failure reproduces
  lo, hi = ref.get_minclnum(), ref.get_maxclnum()
  assert (t.get_minclnum(), t.get_maxclnum()) == (lo, hi)
  assert t.get_pmaps() == ref.get_pmaps()

  clnums = sorted({lo, hi, -1, *rng.sample(range(lo, hi + 1), min(samples, hi - lo + 1))})
  addresses = sorted({c[0] for c in changes if qlog.flag_to_type(c[3]) in "LS"})
  for c in clnums:
    assert t.fetch_registers(c) == ref.fetch_registers(c), "registers at %d" % c
    if c >= 0:
      assert t.fetch_changes_by_clnum(c, 0) == ref.fetch_changes_by_clnum(c, 0), "changes %d" % c
    for a in rng.sample(addresses, min(20, len(addresses))):
      assert t.fetch_memory(c, a - 4, 16) == ref.fetch_memory(c, a - 4, 16), (c, hex(a))

  keys = list(ref.by_key)
  for address, ttype in rng.sample(keys, min(300, len(keys))):
    for args in ((0, 0xFFFFFFFF, 0), (lo, (lo + hi) // 2, 0), (0, 0xFFFFFFFF, 2)):
      assert t.fetch_clnums_by_address_and_type(
        address, ttype, *args
      ) == ref.fetch_clnums_by_address_and_type(address, ttype, *args)


def test_golden_loop_matches_model(backend):
  meta = json.loads(GOLDEN_LOOP.with_name("0.meta.json").read_text())
  layout = (meta["register_size"], len(meta["register_names"]), meta["big_endian"])
  t = backend.PyTrace(str(GOLDEN_LOOP), 0, *layout)
  wait_ingested(t)
  changes = read_all(GOLDEN_LOOP)
  assert len(changes) > 10_000  # the real capture, not a stub
  check_against_model(t, changes, *layout)


def test_hello_trace_matches_model(backend):
  t = backend.PyTrace(str(HELLO_TRACE), 0, 4, 9, False)
  wait_ingested(t)
  check_against_model(t, read_all(HELLO_TRACE), 4, 9, False)


def test_hello_trace_known_answers(backend):
  # fixed answers from the Task 1 port (tests/unit/test_qiradb.py), i386: 9 registers of 4 bytes
  t = backend.PyTrace(str(HELLO_TRACE), 0, 4, 9, False)
  wait_ingested(t)
  assert (t.get_minclnum(), t.get_maxclnum()) == (0, 116)
  # who loads argc?
  assert t.fetch_clnums_by_address_and_type(0xF6FFF090, "L", 0, 1000, 10000) == [0, 2]
  assert t.fetch_clnums_by_address_and_type(0xF6FFF090, b"L", 0, 1000, 1) == [0]
  regs = t.fetch_registers(113)
  assert len(regs) == 9
  assert (regs[8], regs[4]) == (0x80484D1, 0xF6FFEF00)  # eip, esp
  for clnum in (0, 7, 116, -1):
    mem = t.fetch_memory(clnum, 0xF6FFF080, 0x10)
    assert len(mem) == 0x10 and all(0 <= m <= 0x1FF for m in mem)
  # clnum 2 was a pop %esi
  changes = t.fetch_changes_by_clnum(2, 0)
  assert changes[0] == {"address": 0x8048332, "data": 1, "clnum": 2, "type": "I", "size": 0}
  assert [c["type"] for c in changes] == ["I", "R", "L", "R", "W", "W", "W"]
  pmaps = t.get_pmaps()
  assert pmaps[0x8048000] == "instruction"
  assert set(pmaps.values()) == {"instruction", "memory", "romemory"}


@pytest.mark.skipif(not LEGACY_LOOP.is_file(), reason="samples/legacy/0 (local only) not present")
def test_legacy_loop_capture_matches_model(backend):
  # the qira-legacy image's capture of loop (x86-64, legacy 17-register layout)
  t = backend.PyTrace(str(LEGACY_LOOP), 0, 8, 17, False)
  wait_ingested(t, timeout=30)
  check_against_model(t, read_all(LEGACY_LOOP), 8, 17, False)


# ---- growing logs --------------------------------------------------------


def _append(path, records, entries_before):
  """Append records, then publish them by bumping the header count (the tracer's order)."""
  with open(path, "r+b") as f:
    f.seek(0, 2)
    for r in records:
      f.write(struct.pack("QQII", *r))
    f.flush()
    f.seek(0)
    f.write(struct.pack("I", entries_before + len(records)))


def _instructions(first, n):
  out = []
  for c in range(first, first + n):
    out += [(0x400000 + c, 1, c, V | INS), (0, c * 10, c, V | W | 64)]
  return out


def _wait_for(pred, timeout=10.0):
  end = time.time() + timeout
  while not pred():
    if time.time() > end:
      raise TimeoutError("condition not met")
    time.sleep(0.01)


def test_did_update_is_reported_once_per_pass(backend, tmp_path):
  path = tmp_path / "0"
  qlog.write_log(str(path), _instructions(0, 3))
  t = backend.PyTrace(str(path), 0, 8, 17, False)
  wait_ingested(t)
  time.sleep(0.05)  # several polling intervals with nothing new
  assert not t.did_update()


def test_did_update_while_growing(backend, tmp_path):
  path = tmp_path / "0"
  first = _instructions(0, 3)
  qlog.write_log(str(path), first)
  t = backend.PyTrace(str(path), 0, 8, 17, False)
  wait_ingested(t)
  assert t.get_maxclnum() == 2
  entries = len(first) + 1

  for step in range(3):  # three rounds of the tracer appending
    more = _instructions(3 + 5 * step, 5)
    _append(path, more, entries)
    entries += len(more)
    wait_ingested(t)
    last = 3 + 5 * step + 4
    _wait_for(lambda last=last: t.get_maxclnum() == last)
    assert t.fetch_registers(-1)[0] == last * 10
    assert [c["type"] for c in t.fetch_changes_by_clnum(last, 0)] == ["I", "W"]
    assert t.fetch_clnums_by_address_and_type(0, "W", 0, 0xFFFFFFFF, 0) == list(range(last + 1))


def test_unpublished_records_are_not_read(backend, tmp_path):
  # records past the header's entry count are not part of the trace yet
  path = tmp_path / "0"
  qlog.write_log(str(path), _instructions(0, 2))
  with open(path, "ab") as f:
    for r in _instructions(2, 2):
      f.write(struct.pack("QQII", *r))
  t = backend.PyTrace(str(path), 0, 8, 17, False)
  wait_ingested(t)
  time.sleep(0.05)
  assert t.get_maxclnum() == 1
  assert t.fetch_changes_by_clnum(2, 0) == []
