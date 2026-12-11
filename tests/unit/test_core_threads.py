"""Unit tests for qira.core.threads: the ``_tidmap`` / ``_threads.jsonl`` readers and writers
(Hypothesis round-trips), the clnum -> tid map and the merged thread list (Task 16)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from qira.core import threads as th
from qira.core.models import ThreadInfo

pytestmark = pytest.mark.unit

U32 = st.integers(0, 2**32 - 1)


@given(runs=st.lists(st.tuples(U32, U32), max_size=50))
def test_tidmap_round_trip(tmp_path_factory, runs):
  p = str(tmp_path_factory.mktemp("tm") / "0_tidmap")
  th.write_tidmap(p, runs)
  assert th.read_tidmap(p) == runs


def test_tidmap_ignores_a_partial_pair(tmp_path):
  p = tmp_path / "0_tidmap"
  th.write_tidmap(str(p), [(0, 7), (5, 8)])
  with open(p, "ab") as f:
    f.write(b"\x09\x00\x00")  # a pair the tracer is still writing
  assert th.read_tidmap(str(p)) == [(0, 7), (5, 8)]


def test_tidmap_is_the_plugin_layout(tmp_path):
  p = tmp_path / "0_tidmap"
  th.write_tidmap(str(p), [(0, 0x11), (0x2774, 0x13)])
  assert p.read_bytes() == bytes.fromhex("00000000 11000000 74270000 13000000")


def test_tid_lookup():
  m = th.TidMap([(0, 11), (10, 13), (12, 11)])
  assert [m.tid(c) for c in (0, 9, 10, 11, 12, 99)] == [11, 11, 13, 13, 11, 11]
  assert th.TidMap([(5, 3)]).tid(1) == 3  # before the first run: the first thread
  assert th.TidMap([]).tid(1) is None
  assert not th.TidMap([])


def test_tidmap_load_missing_file(tmp_path):
  assert not th.TidMap.load(str(tmp_path / "nope"))


_events = st.lists(
  st.builds(
    th.ThreadEvent,
    event=st.sampled_from(["spawn", "fork", "exit"]),
    tid=U32,
    clnum=U32,
    parent_tid=st.none() | U32,
    pc=st.none() | st.integers(0, 2**64 - 1),
    first_clnum=st.none() | U32,
    extra=st.dictionaries(
      st.sampled_from(["code", "note"]), st.integers(0, 9) | st.text("abc", max_size=5)
    ),
  ),
  max_size=20,
)


@given(events=_events)
def test_thread_events_round_trip(tmp_path_factory, events):
  p = str(tmp_path_factory.mktemp("ev") / "0_threads.jsonl")
  th.write_thread_events(p, events)
  assert th.read_thread_events(p) == events


def test_reads_the_plugin_lines_and_skips_bad_ones(tmp_path):
  p = tmp_path / "0_threads.jsonl"
  p.write_text(
    '{"event":"spawn","tid":11,"clnum":0,"pc":16784368,"first_clnum":1}\n'
    "not json\n"
    '{"event":"exit"}\n'
    "\n"
    '{"event":"spawn","tid":13,"clnum":2734,"parent_tid":11,"pc":16789873,"first_clnum":2774}\n'
  )
  evs = th.read_thread_events(str(p))
  assert [(e.event, e.tid, e.parent_tid) for e in evs] == [("spawn", 11, None), ("spawn", 13, 11)]
  assert json.loads(evs[1].to_json())["first_clnum"] == 2774


def test_runs_by_thread():
  runs = th.runs_by_thread(th.TidMap([(0, 1), (3, 2), (4, 1)]), maxclnum=4)
  assert (runs[1].first, runs[1].last, runs[1].instructions, runs[1].switches) == (0, 4, 3, 2)
  assert (runs[2].first, runs[2].last, runs[2].instructions, runs[2].switches) == (3, 3, 1, 1)


def test_thread_list_merges_events_and_runs():
  events = [
    th.ThreadEvent("spawn", 11, 0, pc=0x1000, first_clnum=1),
    th.ThreadEvent("spawn", 13, 5, parent_tid=11, pc=0x2000, first_clnum=7),
    th.ThreadEvent("spawn", 14, 8, parent_tid=11),  # never ran a traced instruction
    th.ThreadEvent("exit", 13, 9),
    th.ThreadEvent("exit", 11, 12),
    th.ThreadEvent("exit", 14, 12),
  ]
  got = th.thread_list(events, th.TidMap([(0, 11), (7, 13), (10, 11)]), 0, 12)
  assert [t.tid for t in got] == [11, 13, 14]
  main, t13, t14 = got
  assert main == ThreadInfo(
    tid=11, spawn_clnum=0, start_pc=0x1000, first_clnum=0, last_clnum=12, exit_clnum=12,
    instructions=9, switches=2,
  )  # fmt: skip
  assert (t13.parent_tid, t13.spawn_clnum, t13.first_clnum, t13.last_clnum) == (11, 5, 7, 9)
  assert (t13.exit_clnum, t13.instructions) == (9, 3)
  assert (t14.first_clnum, t14.instructions, t14.start_pc) == (None, 0, None)


def test_thread_list_fork_child():
  events = [th.ThreadEvent("spawn", 11, 0), th.ThreadEvent("fork", 20, 30, parent_tid=11)]
  got = th.thread_list(events, th.TidMap([(0, 11), (31, 20)]), 0, 40)
  assert got[1].forked and got[1].parent_tid == 11 and got[1].first_clnum == 31
  assert not got[0].forked


def test_thread_list_one_thread_without_sidecars():
  assert th.thread_list([], th.TidMap([]), 0, 50, pid=42) == [
    ThreadInfo(tid=42, first_clnum=0, last_clnum=50, instructions=50)
  ]
