"""Unit tests for qira.core.log (the change-log reader/writer port)."""

import io
import struct

import pytest
from hypothesis import given
from hypothesis import strategies as st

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


# a valid record: any address/data/clnum, flags with IS_VALID set (read_log stops at the first
# record without it)
_records = st.lists(
  st.tuples(
    st.integers(0, 2**64 - 1),
    st.integers(0, 2**64 - 1),
    st.integers(0, 2**32 - 1),
    st.integers(0, 2**32 - 1).map(lambda f: f | log.IS_VALID),
  ),
  max_size=50,
)


@given(_records)
def test_write_read_round_trip_property(tmp_path_factory, changes):
  path = tmp_path_factory.mktemp("log") / "0"
  log.write_log(str(path), changes)
  data = path.read_bytes()
  assert len(data) == log.RECORD_SIZE * (len(changes) + 1)
  f = io.BytesIO(data)
  assert log.get_log_length(f) == len(changes) + 1  # the header counts itself
  assert log.read_log(f) == changes
  assert all(log.flag_to_type(c[3]) in "IsSLWR" for c in changes)


# ---- Task 15: header and _replay readers ---------------------------------------------------


def _header(count, max_clnum, first, parent, pid):
  return struct.pack("IIIIii", count, max_clnum, 0, first, parent, pid)


def test_read_header_fork_lineage():
  f = io.BytesIO(_header(10, 149, 50, 3, 1234) + b"\x00" * 24)
  h = log.read_header(f)
  assert h == log.LogHeader(10, 149, 0, 50, 3, 1234)
  assert h.parent_id == 3 and h.first_clnum == 50


def test_read_header_root_trace_has_no_parent():
  assert log.read_header(io.BytesIO(_header(1, 0, 0, -1, 7))).parent_id == -1


def test_read_header_rejects_short_file():
  with pytest.raises(ValueError):
    log.read_header(io.BytesIO(b"\x01\x00"))


def _replay_file(tmp_path, records):
  fn = str(tmp_path / "0_replay")
  log.write_log(fn, records)
  return fn


def test_read_replay_groups_kernel_writes_under_their_syscall(tmp_path):
  fn = _replay_file(
    tmp_path,
    [
      (0, 5, 3, V | SYS),  # read() = 5
      (0x1000, int.from_bytes(b"hello\x00\x00\x00", "little"), 3, V | W | M | 40),
      (1, 2, 4, V | SYS),  # write() = 2, nothing written by the kernel
    ],
  )
  out = log.read_replay(fn)
  assert [(s.clnum, s.nr, s.ret) for s in out] == [(3, 0, 5), (4, 1, 2)]
  assert out[0].writes == [(0x1000, b"hello")]
  assert out[1].writes == []


def test_read_replay_negative_return_values(tmp_path):
  fn = _replay_file(tmp_path, [(2, (-2) & ((1 << 64) - 1), 0, V | SYS)])  # open() = -ENOENT
  assert log.read_replay(fn)[0].ret == -2


@given(
  st.lists(
    st.tuples(
      st.integers(0, 500),
      st.integers(-4095, 1 << 40),
      st.lists(st.binary(min_size=1, max_size=8), max_size=4),
    ),
    max_size=20,
  )
)
def test_read_replay_round_trip(tmp_path_factory, syscalls):
  records = []
  for clnum, (nr, ret, chunks) in enumerate(syscalls):
    records.append((nr, ret & ((1 << 64) - 1), clnum, V | SYS))
    addr = 0x5000
    for chunk in chunks:
      records.append((addr, int.from_bytes(chunk, "little"), clnum, V | W | M | 8 * len(chunk)))
      addr += len(chunk)
  fn = _replay_file(tmp_path_factory.mktemp("r"), records)
  out = log.read_replay(fn)
  assert [(s.nr, s.ret) for s in out] == [(nr, ret) for _, (nr, ret, _) in enumerate(syscalls)]
  assert [b"".join(c for _, c in s.writes) for s in out] == [b"".join(ch) for _, _, ch in syscalls]


# ---- finish_header (Task 22): a program that died of a signal -------------------------
def _unfinished_log(path, changes, *, tail=b""):
  """A log as the plugin leaves it when the program dies of a signal: a running count only."""
  log.write_log(str(path), changes)
  with open(path, "r+b") as f:
    f.seek(4)
    f.write(b"\x00" * 0x14)  # max_clnum, is_filtered, first_clnum, parent_id, pid all 0
    f.seek(0, 2)
    f.write(tail)


def test_finish_header_rebuilds_an_unfinished_header(tmp_path):
  p = tmp_path / "0"
  changes = [
    (0x1000, 4, 0, log.IS_VALID | log.IS_START),
    (0x1004, 4, 5, log.IS_VALID | log.IS_START),
  ]
  _unfinished_log(p, changes, tail=b"\x01" * 10)  # half a record at the end
  with open(p, "rb") as f:
    assert not log.header_is_final(log.read_header(f))
  fixed = log.finish_header(str(p), first_clnum=0, parent_id=-1)
  assert fixed == log.LogHeader(3, 5, 0, 0, -1, 0)
  with open(p, "rb") as f:
    assert log.read_header(f) == fixed
    assert log.read_log(f) == changes
  assert p.stat().st_size == 3 * log.RECORD_SIZE
  assert log.finish_header(str(p), first_clnum=0, parent_id=-1) == fixed  # pid 0: idempotent


def test_finish_header_leaves_a_final_header_alone(tmp_path):
  p = tmp_path / "0"
  log.write_log(str(p), [(0x1000, 4, 0, log.IS_VALID | log.IS_START)])
  with open(p, "r+b") as f:
    f.seek(0x14)
    f.write(struct.pack("i", 1234))  # the plugin always writes the pid
  assert log.finish_header(str(p), first_clnum=0, parent_id=-1) is None


def test_finish_replay_header(tmp_path):
  p = tmp_path / "0_replay"
  log.write_log(str(p), [(0, 1, 3, log.IS_VALID | log.IS_SYSCALL)])
  with open(p, "r+b") as f:
    f.write(b"\x00" * 8)
  log.finish_replay_header(str(p))
  with open(p, "rb") as f:
    assert log.read_header(f).change_count == 2
  assert [s.clnum for s in log.read_replay(str(p))] == [3]


def test_replace_file_is_atomic_for_open_readers(tmp_path):
  """A reader that has the log open keeps the old file (no truncation under a mapping)."""
  import mmap

  p = tmp_path / "0"
  log.write_log(str(p), [(0x1000, 4, 0, log.IS_VALID | log.IS_START)])
  old_ino = p.stat().st_ino
  with open(p, "rb") as f:
    mapped = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    log.replace_file(str(p), b"new contents")
    assert mapped[:4] == struct.pack("I", 2)  # still the old bytes, readable
    mapped.close()
  assert p.read_bytes() == b"new contents" and p.stat().st_ino != old_ino
  assert [x.name for x in tmp_path.iterdir()] == ["0"]  # no temporary file left
  assert oct(p.stat().st_mode & 0o777) == "0o644"
