"""Unit tests for qira.core.analysis pure helpers (no trace / qiradb needed).

The analyses over a live trace (instruction_flow, depth map, slice on the golden `loop`) are
exercised in tests/functional/test_core_program.py.
"""

import pytest

from qira.core import analysis
from qira.core.arch import X86_64

pytestmark = pytest.mark.unit


def test_guess_calling_conv_x64_sysv():
  rdi = X86_64.register_index("RDI")
  rsi = X86_64.register_index("RSI")
  abi, nargs = analysis.guess_calling_conv(X86_64, {rdi, rsi}, 0)
  assert abi == "X64_SYSV"
  assert nargs == 2


def test_guess_calling_conv_no_information_is_unknown():
  assert analysis.guess_calling_conv(X86_64, set(), 0) == ("UNKNOWN", 0)


def test_rindex_finds_last_occurrence():
  assert analysis._rindex([1, 2, 3, 2, 1], 2) == 3


def test_get_last_instr_walks_to_return():
  # a call at clnum 1 (caller depth 0); the callee runs at depth 1 over clnums 2-3 and
  # returns to depth 0 at clnum 4, so the callee's last instruction is clnum 3.
  dmap = [0, 0, 1, 1, 0, 0]
  assert analysis._get_last_instr(dmap, 1) == 3


def test_vtimeline_picture_is_png_data_url():
  dmap = [0, 1, 2, 1, 0, 1, 2, 1, 0]
  url = analysis.vtimeline_picture(dmap, 0, len(dmap))
  assert url is not None
  assert url.startswith("data:image/png;base64,")


def test_vtimeline_picture_flat_trace_is_none():
  assert analysis.vtimeline_picture([0, 0, 0, 0], 0, 4) is None


def test_unpack_pointer_endianness():
  data = bytes.fromhex("8877665544332211")
  assert analysis.unpack_pointer(data, X86_64) == 0x1122334455667788


class _ThreadedDB:
  """Answers ``changes`` like TraceDB over a two-thread trace (clnums 1-4: A A B A)."""

  TIDS = {1: 7, 2: 7, 3: 8, 4: 7}

  def changes(self, clnum, limit=0, tid=None):
    if clnum not in self.TIDS or (tid is not None and self.TIDS[clnum] != tid):
      return []
    return [{"address": 0x1000 + clnum, "data": 1, "clnum": clnum, "type": "I", "size": 0}]


class _Static(dict):
  def __missing__(self, addr):
    return {"instruction": "insn_%x" % addr}


def test_instruction_flow_of_one_thread():
  # Task 16: with a tid, the flow has only that thread's instructions
  db, static = _ThreadedDB(), _Static()
  assert [c for _a, _d, c, _i in analysis.instruction_flow(db, static, 0, 6)] == [1, 2, 3, 4]
  assert [c for _a, _d, c, _i in analysis.instruction_flow(db, static, 0, 6, tid=7)] == [1, 2, 4]
  assert [c for _a, _d, c, _i in analysis.instruction_flow(db, static, 0, 6, tid=8)] == [3]


def test_depth_map_of_a_flow_that_starts_late():
  # Task 16: one thread's flow can start at any clnum; dmap stays indexed by clnum
  flow = [(0x1000, 1, 5, "x"), (0x1001, 1, 7, "x")]
  insn = type("Insn", (), {"is_call": lambda self: False, "size": lambda self: 1})()
  st = {0x1000: {"instruction": insn}, 0x1001: {"instruction": insn}}
  dmap = analysis.hacked_depth_map(flow, st, X86_64)
  assert dmap[5] == 0 and dmap[7] == 0
  assert dmap[1:5] == [-1, -1, -1, -1] and dmap[6] == -1
