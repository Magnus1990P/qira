"""open_trace waits for the whole log, not just qiradb's first ingest pass.

qiradb indexes at most 1M records per pass and reports ``did_update()`` after each pass, so a
trace of more than 1M records used to come back from ``open_trace`` half indexed.
"""

import struct

import pytest

from qira.core import db
from qira.core.log import IS_START, IS_VALID, IS_WRITE, RECORD_SIZE
from qira.core.models import TraceMeta

pytestmark = pytest.mark.functional

INSNS, WRITES = 1100, 1000  # 1100 * 1001 = 1.1M records: two qiradb passes


def test_open_trace_waits_past_the_first_pass(tmp_path):
  rec = struct.Struct("QQII")
  buf = bytearray(RECORD_SIZE * (INSNS * (WRITES + 1) + 1))
  struct.pack_into("I", buf, 0, INSNS * (WRITES + 1) + 1)
  off = RECORD_SIZE
  for c in range(INSNS):
    rec.pack_into(buf, off, 0x400000 + c, 1, c, IS_VALID | IS_START)
    off += RECORD_SIZE
    for k in range(WRITES):
      rec.pack_into(buf, off, 8 * (k % 4), c * WRITES + k, c, IS_VALID | IS_WRITE | 64)
      off += RECORD_SIZE
  (tmp_path / "0").write_bytes(buf)
  TraceMeta(
    tracer="test",
    arch="toy",
    register_names=["A", "B", "C", "D"],
    register_size=8,
    big_endian=False,
    binary_path="/bin/toy",
    binary_sha1="0" * 40,
  ).save(tmp_path / "0.meta.json")

  t = db.open_trace(str(tmp_path), 0, wait=True)
  # all of it is indexed the moment open_trace returns
  last = INSNS - 1
  assert t.maxclnum() == last
  assert len(t.changes(last)) == WRITES + 1
  assert t.registers(-1)["D"] == last * WRITES + WRITES - 1
