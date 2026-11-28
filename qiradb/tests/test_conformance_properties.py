"""qiradb conformance: Hypothesis-generated logs against the reference model.

Every query the backend answers must equal what ``refmodel.RefTrace`` computes from the same
records. The generator stays inside well-formed logs (strictly increasing clnums, one ``I``
record first in each clnum) but mixes register sizes, endianness, clnum gaps, out-of-range
register writes, overlapping/unaligned memory of every size across a page boundary, and
syscall records.
"""

from __future__ import annotations

import itertools

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from qira.core.log import IS_MEM, IS_START, IS_SYSCALL, IS_VALID, IS_WRITE, write_log

from .qiradb_conformance import wait_ingested
from .refmodel import RefTrace

pytestmark = pytest.mark.unit

V, W, M, INS, SC = IS_VALID, IS_WRITE, IS_MEM, IS_START, IS_SYSCALL
PCS = [0x400000 + 4 * k for k in range(8)] + [0x401000]  # repeats, two code pages
MEM = range(0x7FF0, 0x8010)  # straddles the 0x8000 page boundary
U64 = st.integers(0, 2**64 - 1)


@st.composite
def logs(draw):
  register_size = draw(st.sampled_from([4, 8]))
  register_count = draw(st.integers(1, 20))
  big_endian = draw(st.booleans())

  def record(clnum):
    kind = draw(st.sampled_from("WWRSLs"))
    if kind in "WR":
      # a few slots past the register file too: those writes must be ignored
      address = draw(st.integers(0, (register_count + 2) * register_size - 1))
      return (address, draw(U64), clnum, V | (W if kind == "W" else 0) | register_size * 8)
    if kind in "SL":
      size = draw(st.sampled_from([8, 16, 32, 64]))
      return (
        draw(st.sampled_from(MEM)),
        draw(U64),
        clnum,
        V | M | (W if kind == "S" else 0) | size,
      )
    return (draw(st.integers(0, 400)), draw(U64), clnum, V | SC)

  changes = []
  clnum = draw(st.integers(0, 5))
  for n in range(draw(st.integers(1, 25))):
    if n:
      clnum += draw(st.integers(1, 3))  # gaps are allowed
    changes.append((draw(st.sampled_from(PCS)), draw(st.integers(1, 15)), clnum, V | INS))
    changes.extend(record(clnum) for _ in range(draw(st.integers(0, 6))))
  return changes, register_size, register_count, big_endian


@settings(deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(log=logs(), data=st.data())
def test_backend_matches_reference_model(backend, tmp_path_factory, log, data):
  changes, register_size, register_count, big_endian = log
  path = tmp_path_factory.mktemp("prop") / "0"
  write_log(str(path), changes)
  t = backend.PyTrace(str(path), 0, register_size, register_count, big_endian)
  wait_ingested(t)
  ref = RefTrace(changes, register_size, register_count, big_endian)

  lo, hi = ref.get_minclnum(), ref.get_maxclnum()
  assert (t.get_minclnum(), t.get_maxclnum()) == (lo, hi)
  assert t.get_pmaps() == ref.get_pmaps()

  clnums = [*range(max(0, lo - 1), hi + 2), -1]
  for c in clnums:
    assert t.fetch_registers(c) == ref.fetch_registers(c), "registers at %d" % c
    assert t.fetch_memory(c, MEM.start - 8, len(MEM) + 16) == ref.fetch_memory(
      c, MEM.start - 8, len(MEM) + 16
    ), "memory at %d" % c
    if c >= 0:
      for limit in (0, 1, 3):
        assert t.fetch_changes_by_clnum(c, limit) == ref.fetch_changes_by_clnum(c, limit)

  for (address, ttype), _ in itertools.islice(ref.by_key.items(), 40):
    start = data.draw(st.integers(0, hi + 1), label="start")
    end = data.draw(st.integers(start, hi + 2), label="end")
    limit = data.draw(st.integers(0, 4), label="limit")
    for args in ((0, 0xFFFFFFFF, 0), (start, end, limit)):
      assert t.fetch_clnums_by_address_and_type(
        address, ttype, *args
      ) == ref.fetch_clnums_by_address_and_type(address, ttype, *args), (address, ttype, args)
