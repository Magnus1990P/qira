"""Functional test for the full core read path: Program + Trace over the golden `loop` trace.

This is the Task 14 "Done when": open a recorded trace through qira.core and get registers,
memory, instructions, syscalls and the analyses -- checked against the committed golden oracle
(tests/fixtures/golden/loop/queries.json). Needs only qiradb (runs in CI), not qemu.
"""

import json
import os

import pytest
from conftest import FIXTURES, LOOP

from qira.config import QiraConfig
from qira.core import analysis
from qira.core.program import Program

pytestmark = pytest.mark.functional

GOLDEN = os.path.join(FIXTURES, "golden", "loop")


@pytest.fixture
def program():
  config = QiraConfig.from_env().with_overrides(trace_file_base=GOLDEN + "/")
  return Program(LOOP, config=config)


@pytest.fixture
def oracle():
  with open(os.path.join(GOLDEN, "queries.json")) as f:
    return json.load(f)


def test_program_identifies_binary(program):
  assert program.binary.arch == "x86_64"
  assert program.arch.name == "x86_64"
  assert program.store.runs() == [0]


def test_open_trace_bounds(program, oracle):
  t = program.open_trace(0)
  assert t.minclnum() == oracle["minclnum"]
  assert t.maxclnum() == oracle["maxclnum"] == 149


def test_registers_match_golden(program, oracle):
  t = program.open_trace(0)
  for clnum_s, q in oracle["queries"].items():
    got = t.registers(int(clnum_s))
    for name, hexval in q["registers"].items():
      assert got[name] == int(hexval, 16), "reg %s @ clnum %s" % (name, clnum_s)


def test_memory_matches_golden(program, oracle):
  t = program.open_trace(0)
  for clnum_s, q in oracle["queries"].items():
    mem = q["memory"]
    address = int(mem["address"], 16)
    expected = [None if b is None else int(b, 16) for b in mem["bytes"]]
    # fill_static=False to match the raw-db oracle (None where never written in the trace)
    got = t.memory(int(clnum_s), address, len(expected), fill_static=False)
    assert got == expected, "memory @ clnum %s" % clnum_s


def test_instructions_disassemble(program):
  program.analyze()
  main = program.static.get_address_by_name("main")
  assert str(program.static[main]["instruction"]) == "push\trbp"


def test_syscalls_are_read(program):
  t = program.open_trace(0)
  scs = t.syscalls()
  assert scs, "no syscalls read"
  names = {s.name for s in scs}
  assert "brk" in names
  brk = next(s for s in scs if s.name == "brk")
  assert brk.ret == 6299648


def test_memory_base_fill_covers_libraries(program):
  """With static fill on, bytes outside the trace come from the mapped segments/libraries."""
  t = program.open_trace(0)
  main = program.static.get_address_by_name("main")
  # main's bytes were not stored in the trace as memory, but static has them from the ELF
  filled = t.memory(t.maxclnum(), main, 4, fill_static=True)
  assert filled == [0x55, 0x48, 0x89, 0xE5]


def test_analysis_runs(program):
  t = program.open_trace(0)
  a = t.analyse()
  assert len(a.flow) > 0
  assert len(a.dmap) == t.maxclnum() + 1  # one depth per clnum plus the trailing entry
  assert a.maxd == 2  # the loop nests two calls deep
  assert a.picture and a.picture.startswith("data:image/png;base64,")
  # the slice of a mid-trace clnum is a bounded list of earlier clnums
  sl = analysis.slice(t.db, 100)
  assert isinstance(sl, list)
  assert all(c < 100 for c in sl)
