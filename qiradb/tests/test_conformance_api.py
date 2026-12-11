"""qiradb conformance: the PyTrace API on small hand-written logs.

Each test pins one rule of the contract (see ``refmodel.py`` for the full list) on a log written
with ``qira.core.log``. Ported and extended from the Task 1 ``tests/unit/test_qiradb.py``.
"""

from __future__ import annotations

import pytest

from qira.core.log import IS_MEM, IS_START, IS_SYSCALL, IS_VALID, IS_WRITE, write_log

from .qiradb_conformance import wait_ingested

pytestmark = pytest.mark.unit

V, W, M, INS, SC = IS_VALID, IS_WRITE, IS_MEM, IS_START, IS_SYSCALL
REG = 8  # x86_64 register size: register i lives at change address i * 8
RSP, RBP, RIP = 4 * REG, 5 * REG, 16 * REG
STACK = 0x7FFFFFF0

# the first instructions of main() in tests/fixtures/bin/loop:
#   0x400536 push rbp / 0x400537 mov rbp, rsp / 0x40053a sub rsp, 0x10 /
#   0x40053e mov dword ptr [rbp - 4], 0
LOOP = [
  (0x400536, 1, 0, V | INS),
  (RSP, STACK, 0, V | 64),
  (RSP, STACK - 8, 0, V | W | 64),
  (STACK - 8, 0x1122334455667788, 0, V | W | M | 64),
  (RIP, 0x400537, 0, V | W | 64),
  (0x400537, 3, 1, V | INS),
  (RSP, STACK - 8, 1, V | 64),
  (RBP, STACK - 8, 1, V | W | 64),
  (RIP, 0x40053A, 1, V | W | 64),
  (0x40053A, 4, 2, V | INS),
  (RSP, STACK - 0x18, 2, V | W | 64),
  (RIP, 0x40053E, 2, V | W | 64),
  (0x40053E, 7, 3, V | INS),
  (RBP, STACK - 8, 3, V | 64),
  (STACK - 12, 0, 3, V | W | M | 32),
  (RIP, 0x400545, 3, V | W | 64),
]


def test_min_max_clnum(make_trace):
  t = make_trace(LOOP)
  assert (t.get_minclnum(), t.get_maxclnum()) == (0, 3)


def test_min_max_clnum_with_offset_start(make_trace):
  # a forked child's log starts at its start_clnum, not 0
  t = make_trace([(0x1000, 1, 500, V | INS), (0x1001, 1, 501, V | INS)])
  assert (t.get_minclnum(), t.get_maxclnum()) == (500, 501)


def test_registers_follow_writes(make_trace):
  t = make_trace(LOOP)
  regs = t.fetch_registers(0)
  assert len(regs) == 17
  assert regs[RSP // REG] == STACK - 8
  assert t.fetch_registers(2)[RSP // REG] == STACK - 0x18
  assert t.fetch_registers(3)[RBP // REG] == STACK - 8
  assert t.fetch_registers(0)[RBP // REG] == 0  # not written yet: 0
  assert t.fetch_registers(-1)[RIP // REG] == 0x400545  # -1 = latest
  assert t.fetch_registers(10_000)[RIP // REG] == 0x400545  # past the end = latest


def test_register_reads_do_not_change_registers(make_trace):
  t = make_trace([(0, 1, 0, V | INS), (RSP, 0x1234, 0, V | 64)])  # an R record only
  assert t.fetch_registers(0)[RSP // REG] == 0


def test_register_last_write_in_a_clnum_wins(make_trace):
  t = make_trace([(0, 1, 0, V | INS), (RSP, 1, 0, V | W | 64), (RSP, 2, 0, V | W | 64)])
  assert t.fetch_registers(0)[RSP // REG] == 2


def test_register_writes_outside_the_register_file_are_ignored(make_trace):
  # address 17 * 8 is past a 17-register file: not a register, and not memory either
  t = make_trace([(0, 1, 0, V | INS), (17 * REG, 0xAA, 0, V | W | 64)])
  assert t.fetch_registers(-1) == [0] * 17
  assert t.fetch_memory(-1, 17 * REG, 8) == [0] * 8


def test_register_index_is_address_div_size(make_trace):
  # 4-byte registers (i386): address 9 is inside register 2
  t = make_trace([(0, 1, 0, V | INS), (9, 0x55, 0, V | W | 32)], register_size=4, register_count=9)
  assert t.fetch_registers(0) == [0, 0, 0x55, 0, 0, 0, 0, 0, 0]


def test_register_values_are_64_bit(make_trace):
  t = make_trace([(0, 1, 0, V | INS), (0, 0xFFFFFFFFFFFFFFFF, 0, V | W | 64)])
  assert t.fetch_registers(0)[0] == 0xFFFFFFFFFFFFFFFF


def test_memory_little_endian_and_valid_mask(make_trace):
  t = make_trace(LOOP)
  # 64-bit store at clnum 0, then a 32-bit store of 0 over its lower half at clnum 3
  assert t.fetch_memory(0, STACK - 8, 8) == [0x100 | b for b in bytes.fromhex("8877665544332211")]
  assert t.fetch_memory(3, STACK - 12, 8) == [0x100] * 4 + [
    0x100 | b for b in bytes.fromhex("88776655")
  ]
  assert t.fetch_memory(0, STACK - 12, 4) == [0, 0, 0, 0]  # not written yet: no valid bit
  assert t.fetch_memory(-1, STACK - 12, 4) == [0x100] * 4  # -1 = latest


def test_memory_big_endian(make_trace):
  t = make_trace([(0, 1, 0, V | INS), (0x2000, 0x11223344, 0, V | W | M | 32)], big_endian=True)
  assert t.fetch_memory(0, 0x2000, 4) == [0x111, 0x122, 0x133, 0x144]


def test_memory_loads_also_commit(make_trace):
  # a load tells qiradb what the memory held, so it is recorded like a store
  t = make_trace([(0, 1, 0, V | INS), (0x3000, 0xBEEF, 0, V | M | 16)])
  assert t.fetch_memory(0, 0x3000, 3) == [0x1EF, 0x1BE, 0]


def test_memory_size_is_bits(make_trace):
  t = make_trace([(0, 1, 0, V | INS), (0x3000, 0xFFFF, 0, V | W | M | 8)])
  assert t.fetch_memory(0, 0x3000, 2) == [0x1FF, 0]


def test_memory_history_per_clnum(make_trace):
  t = make_trace(
    [
      (0, 1, 0, V | INS),
      (0x4000, 1, 0, V | W | M | 8),
      (0, 1, 1, V | INS),
      (0, 1, 2, V | INS),
      (0x4000, 2, 2, V | W | M | 8),
    ]
  )
  assert [t.fetch_memory(c, 0x4000, 1)[0] for c in (0, 1, 2, -1)] == [0x101, 0x101, 0x102, 0x102]


def test_fetch_memory_length(make_trace):
  t = make_trace(LOOP)
  assert t.fetch_memory(0, 0x10, 0) == []
  assert len(t.fetch_memory(0, 0x10, 0x1000)) == 0x1000


def test_changes_by_clnum(make_trace):
  t = make_trace(LOOP)
  changes = t.fetch_changes_by_clnum(0, 0)
  assert changes[0] == {"address": 0x400536, "data": 1, "clnum": 0, "type": "I", "size": 0}
  assert [c["type"] for c in changes] == ["I", "R", "W", "S", "W"]
  assert changes[3] == {
    "address": STACK - 8,
    "data": 0x1122334455667788,
    "clnum": 0,
    "type": "S",
    "size": 64,
  }
  assert [c["clnum"] for c in t.fetch_changes_by_clnum(3, 0)] == [3, 3, 3, 3]


def test_changes_by_clnum_limit(make_trace):
  t = make_trace(LOOP)
  everything = t.fetch_changes_by_clnum(0, 0)
  assert t.fetch_changes_by_clnum(0, 1) == everything[:1]
  assert t.fetch_changes_by_clnum(0, 3) == everything[:3]
  assert t.fetch_changes_by_clnum(0, 100) == everything
  assert t.fetch_changes_by_clnum(0, -1) == everything  # -1 = no limit, like 0


def test_changes_by_clnum_unknown(make_trace):
  t = make_trace(LOOP)
  assert t.fetch_changes_by_clnum(4, 0) == []
  assert t.fetch_changes_by_clnum(1_000_000, 0) == []


def test_changes_by_clnum_holes(make_trace):
  # clnums 1 and 2 are missing: they have no changes, the clnums after them are still found
  t = make_trace([(0x10, 1, 0, V | INS), (0x20, 1, 3, V | INS), (RSP, 5, 3, V | W | 64)])
  assert t.fetch_changes_by_clnum(1, 0) == []
  assert t.fetch_changes_by_clnum(2, 0) == []
  assert [c["type"] for c in t.fetch_changes_by_clnum(3, 0)] == ["I", "W"]


def test_change_types(make_trace):
  t = make_trace(
    [
      (0x10, 1, 0, V | INS),
      (60, 0, 0, V | SC),  # syscall record
      (0, 1, 0, V | 64),
      (0, 1, 0, V | W | 64),
      (0x20, 1, 0, V | M | 8),
      (0x20, 1, 0, V | W | M | 8),
    ]
  )
  assert [c["type"] for c in t.fetch_changes_by_clnum(0, 0)] == ["I", "s", "R", "W", "L", "S"]


def test_clnums_by_address_and_type(make_trace):
  t = make_trace(LOOP)
  assert t.fetch_clnums_by_address_and_type(RSP, "W", 0, 10, 0) == [0, 2]
  assert t.fetch_clnums_by_address_and_type(RSP, "R", 0, 10, 0) == [0, 1]
  assert t.fetch_clnums_by_address_and_type(0x400537, "I", 0, 10, 0) == [1]
  assert t.fetch_clnums_by_address_and_type(STACK - 8, "S", 0, 10, 0) == [0]
  assert t.fetch_clnums_by_address_and_type(STACK - 4, "S", 0, 10, 0) == []  # not a record address
  assert t.fetch_clnums_by_address_and_type(RSP, "S", 0, 10, 0) == []  # wrong type


def test_clnums_by_address_and_type_ranges_and_limits(make_trace):
  t = make_trace(LOOP)
  rip = lambda start, end, limit: t.fetch_clnums_by_address_and_type(RIP, "W", start, end, limit)  # noqa: E731
  assert rip(0, 10, 0) == [0, 1, 2, 3]
  assert rip(1, 3, 0) == [1, 2]  # start inclusive, end exclusive
  assert rip(2, 2, 0) == []
  assert rip(0, 10, 1) == [0]
  assert rip(1, 10, 2) == [1, 2]
  assert rip(0, 0xFFFFFFFF, 0) == [0, 1, 2, 3]


def test_clnums_type_accepts_str_and_bytes(make_trace):
  t = make_trace(LOOP)
  assert t.fetch_clnums_by_address_and_type(RSP, b"W", 0, 10, 0) == [0, 2]


def test_clnums_dedup_within_a_clnum(make_trace):
  t = make_trace([(0, 1, 0, V | INS), (RSP, 1, 0, V | W | 64), (RSP, 2, 0, V | W | 64)])
  assert t.fetch_clnums_by_address_and_type(RSP, "W", 0, 10, 0) == [0]


def test_pmaps(make_trace):
  t = make_trace(LOOP)
  assert t.get_pmaps() == {0x400000: "instruction", (STACK - 0x10) & ~0xFFF: "memory"}


def test_pmaps_priority(make_trace):
  t = make_trace(
    [
      (0x1000, 1, 0, V | INS),
      (0x1008, 1, 0, V | W | M | 8),  # a store into a code page: still "instruction"
      (0x2000, 1, 0, V | M | 8),
      (0x2008, 1, 0, V | W | M | 8),  # read and written: "memory"
      (0x3000, 1, 0, V | M | 8),  # only read: "romemory"
      (0x4000, 1, 0, V | W | 64),  # register records do not make pages
    ]
  )
  assert t.get_pmaps() == {0x1000: "instruction", 0x2000: "memory", 0x3000: "romemory"}


def test_empty_log(backend, tmp_path):
  path = tmp_path / "0"
  write_log(str(path), [])
  t = backend.PyTrace(str(path), 0, 8, 17, False)
  assert t.get_maxclnum() == 0
  assert t.fetch_registers(-1) == [0] * 17
  assert t.fetch_memory(-1, 0, 4) == [0] * 4
  assert t.fetch_changes_by_clnum(0, 0) == []
  assert t.fetch_clnums_by_address_and_type(0, "I", 0, 10, 0) == []
  assert t.get_pmaps() == {}


def test_missing_file_raises(backend, tmp_path):
  with pytest.raises(OSError):
    backend.PyTrace(str(tmp_path / "nope"), 0, 8, 17, False)


def test_path_may_be_str_or_bytes(backend, tmp_path):
  path = tmp_path / "0"
  write_log(str(path), LOOP)
  for p in (str(path), str(path).encode()):
    t = backend.PyTrace(p, 0, 8, 17, False)
    wait_ingested(t)
    assert t.get_maxclnum() == 3
