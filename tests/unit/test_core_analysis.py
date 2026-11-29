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
