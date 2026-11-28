"""Unit tests for qira.core.log (the change-log reader/writer port)."""

import pytest

from qira.core import log

pytestmark = pytest.mark.unit

V, W, M, S, SYS = log.IS_VALID, log.IS_WRITE, log.IS_MEM, log.IS_START, log.IS_SYSCALL


def test_flag_to_type_all_types():
  assert log.flag_to_type(V | S) == "I"  # IS_START wins
  assert log.flag_to_type(V | SYS) == "s"  # syscall
  assert log.flag_to_type(V | W | M) == "S"  # store
  assert log.flag_to_type(V | M) == "L"  # load
  assert log.flag_to_type(V | W) == "W"  # register write
  assert log.flag_to_type(V) == "R"  # register read
  assert log.flag_to_type(0) == "?"  # not valid


def test_write_read_round_trip(tmp_path):
  changes = [
    (0x400536, 1, 0, V | S),
    (0x20, 0x7FFF0000, 0, V | W | 64),
    (0x1000, 0xDEAD, 1, V | W | M | 32),
  ]
  fn = str(tmp_path / "0")
  log.write_log(fn, changes)
  with open(fn, "rb") as f:
    assert log.get_log_length(f) == len(changes) + 1  # header counts itself
  with open(fn, "rb") as f:
    assert log.read_log(f) == changes


def test_read_stops_at_first_invalid(tmp_path):
  fn = str(tmp_path / "0")
  log.write_log(fn, [(1, 2, 0, V | S), (3, 4, 0, 0)])  # second is not IS_VALID
  with open(fn, "rb") as f:
    assert log.read_log(f) == [(1, 2, 0, V | S)]


def test_mods_round_trip(tmp_path):
  fn = str(tmp_path / "0_mods")
  changes = [(0x1000, 0x41, 5, V | W | M | 8)]
  log.write_mods(fn, changes)
  assert log.read_mods(fn) == changes


def test_get_log_length_unreadable(tmp_path):
  p = tmp_path / "empty"
  p.write_bytes(b"")
  with open(p, "rb") as f:
    assert log.get_log_length(f) is None
