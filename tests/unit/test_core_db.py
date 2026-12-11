"""Unit tests for qira.core.db: meta.json -> register layout, and waiting for a full ingest."""

import pytest

from qira.core import db
from qira.core.log import IS_START, IS_VALID, IS_WRITE, write_log
from qira.core.models import TraceMeta

pytestmark = pytest.mark.unit

V, W, INS = IS_VALID, IS_WRITE, IS_START

NAMES = ["A", None, "B"]  # a 3-slot layout with a padding slot


def _meta(**kw):
  base = {
    "tracer": "test",
    "arch": "toy",
    "register_names": NAMES,
    "register_size": 4,
    "big_endian": True,
    "binary_path": "/bin/toy",
    "binary_sha1": "0" * 40,
  }
  return TraceMeta(**{**base, **kw})


def _trace(tmp_path, changes, meta=None, run_id=0):
  write_log(str(tmp_path / str(run_id)), changes)
  if meta is not None:
    meta.save(tmp_path / ("%d.meta.json" % run_id))
  return str(tmp_path)


def test_layout_comes_from_meta_json(tmp_path):
  # big endian, 4-byte registers, 3 slots: none of it from an arch table
  d = _trace(
    tmp_path,
    [
      (0x10, 4, 0, V | INS),
      (8, 0x11223344, 0, V | W | 32),
      (0x2000, 0xAABB, 0, V | W | 0x20000000 | 16),
    ],
    _meta(),
  )
  t = db.open_trace(d, 0, arch="x86_64")  # the arch argument is ignored when meta.json exists
  assert t.arch.register_count == 3 and t.arch.big_endian
  assert t.registers(0) == {"A": 0, "B": 0x11223344}
  assert t.memory(0, 0x2000, 3) == [0xAA, 0xBB, None]  # big endian, third byte never written
  assert t.meta is not None and t.meta.arch == "toy"


def test_unsupported_format_version_is_rejected(tmp_path):
  d = _trace(tmp_path, [(0x10, 4, 0, V | INS)], _meta(format_version=99))
  with pytest.raises(ValueError, match="format_version 99"):
    db.open_trace(d, 0)


def test_invalid_layout_is_rejected(tmp_path):
  d = _trace(tmp_path, [(0x10, 4, 0, V | INS)], _meta(register_size=0))
  with pytest.raises(ValueError, match="invalid register layout"):
    db.open_trace(d, 0)


def test_empty_log_does_not_wait(tmp_path):
  # qiradb never reports an ingest pass for an empty log; open_trace must not time out on it
  d = _trace(tmp_path, [], _meta())
  t = db.open_trace(d, 0)
  assert t.maxclnum() == 0 and t.changes(0) == []


def test_log_tail(tmp_path):
  p = str(tmp_path / "0")
  write_log(
    p, [(0x10, 1, 0, V | INS), (0x14, 1, 1, V | INS), (0, 5, 1, V | W | 32), (4, 6, 1, V | W | 32)]
  )
  assert db._log_tail(p) == (1, 3)  # I + 2 W records of clnum 1


def test_log_tail_last_clnum_without_instruction(tmp_path):
  p = str(tmp_path / "0")
  write_log(p, [(0x10, 1, 0, V | INS), (0, 5, 1, V | W | 32)])
  assert db._log_tail(p) == (1, 0)


def test_log_tail_spans_chunks(tmp_path):
  # one clnum with more records than the 4096-record read chunk
  p = str(tmp_path / "0")
  write_log(
    p, [(0x10, 1, 0, V | INS), (0x14, 1, 1, V | INS)] + [(0, k, 1, V | W | 32) for k in range(9000)]
  )
  assert db._log_tail(p) == (1, 9001)


def test_log_tail_empty_and_invalid(tmp_path):
  p = str(tmp_path / "0")
  write_log(p, [])
  assert db._log_tail(p) is None
  write_log(p, [(0x10, 1, 0, V | INS), (0, 0, 0, 0)])  # an invalid record
  assert db._log_tail(p) == (0, 0)


def test_log_tail_skips_records_of_earlier_clnums(tmp_path):
  # Task 16: a thread's late register write (clnum 1) follows another thread's instruction (2)
  p = str(tmp_path / "0")
  write_log(
    p,
    [(0x10, 1, 1, V | INS), (0x14, 1, 2, V | INS), (0, 5, 2, V | W | 32), (4, 6, 1, V | W | 32)],
  )
  assert db._log_tail(p) == (2, 2)


def test_format_2_threads_through_traceDB(tmp_path):
  # Task 16: a format 2 trace opens, and TraceDB passes the tid filters through to qiradb
  from qira.core.threads import write_tidmap

  d = _trace(
    tmp_path,
    [
      (0x10, 4, 1, V | INS),
      (0, 0xA, 1, V | W | 32),
      (0x14, 4, 2, V | INS),
      (0, 0xB, 2, V | W | 32),
    ],
  )
  write_tidmap(str(tmp_path / "0_tidmap"), [(0, 7), (2, 8)])
  _meta(format_version=2, threads=True, big_endian=False).save(tmp_path / "0.meta.json")
  t = db.open_trace(d, 0)
  assert t.meta is not None and t.meta.threads
  assert [t.tid(c) for c in (1, 2)] == [7, 8]
  assert t.registers(2) == {"A": 0xB, "B": 0}
  assert t.registers(2, tid=7) == {"A": 0xA, "B": 0}
  assert t.raw_registers(2, tid=8)[0] == 0xB
  assert t.changes(2, tid=7) == [] and len(t.changes(2, tid=8)) == 2
  assert t.clnums_by_address(0, "W", 0, 10, 0, tid=8) == [2]
  assert [x["tid"] for x in t.threads()] == [7, 8]
