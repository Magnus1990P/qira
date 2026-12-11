"""Unit tests for qira.core.static (the Python 3 port of static2).

Mirrors the legacy tests/unit/test_static2.py expectations on the same `loop` binary, but through
the modern Static (arch descriptor, no constructor thread, JSON name cache).
"""

import pytest
from conftest import LOOP

from qira.core.static import DESTTYPE, Static

pytestmark = pytest.mark.unit


def test_static_loads_loop():
  static = Static(LOOP, debug=0)
  assert static.arch.name == "x86_64"
  assert static["arch"] == "x86_64"
  assert static["entry"] == 0x400440
  assert static.get_address_by_name("main") == 0x400536


def test_static_disassembly_and_dests():
  static = Static(LOOP, debug=0)
  main = static.get_address_by_name("main")

  ins = static[main]["instruction"]
  assert str(ins) == "push\trbp"
  assert ins.size() == 1

  jmp = static[0x400545]["instruction"]
  assert jmp.is_jump() and not jmp.is_call()
  assert (0x40055F, DESTTYPE.jump) in jmp.dests()


def test_static_memory_from_segments():
  static = Static(LOOP, debug=0)
  main = static.get_address_by_name("main")
  assert static.memory(main, 4) == bytes.fromhex("554889e5")
  assert static.memory(0x10, 4) == b""  # unmapped


def test_static_process_finds_functions():
  static = Static(LOOP, debug=0)
  static.process()
  starts = sorted(f.start for f in static["functions"])
  assert static["entry"] in starts
  assert static.get_address_by_name("main") in starts


def test_name_dedup_adds_underscore():
  static = Static(LOOP, debug=0)
  assert static.set_name(0x1000, "dup") == "dup"
  # same name at a different address gets an underscore suffix
  assert static.set_name(0x2000, "dup") == "dup_"


def test_json_name_cache_round_trip(tmp_path):
  cache = str(tmp_path)
  first = Static(LOOP, debug=0, cache_dir=cache)
  assert first._cache_loaded is False  # cold cache
  first.process()
  # a derived name exists after analysis (recursive descent names loc_/sub_ targets)
  derived = {n for n in first.rnames if n.startswith(("sub_", "loc_"))}
  assert derived

  second = Static(LOOP, debug=0, cache_dir=cache)
  assert second._cache_loaded is True  # warm cache
  # the derived names were restored without re-running process()
  assert derived <= set(second.rnames)
