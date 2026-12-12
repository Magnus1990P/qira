"""Unit tests for qira.core.models (pydantic models, meta.json round-trip)."""

import pytest
from pydantic import ValidationError

from qira.core.models import ArchInfo, ThreadInfo, TraceMeta

pytestmark = pytest.mark.unit


def _meta(**over):
  base = {
    "tracer": "qemu-plugin",
    "arch": "x86_64",
    "register_names": ["RAX", None, "RIP"],
    "register_size": 8,
    "big_endian": False,
    "binary_path": "/bin/loop",
    "binary_sha1": "abc123",
  }
  base.update(over)
  return TraceMeta(**base)


def test_meta_defaults_and_counts():
  m = _meta()
  assert m.format_version == 1
  assert m.parent_id == -1
  assert m.start_clnum == 0
  assert m.os == "linux"
  assert m.register_count == 3  # padding included


def test_meta_save_load_round_trip(tmp_path):
  m = _meta(qemu_version="11.1.2")
  p = tmp_path / "0.meta.json"
  m.save(p)
  loaded = TraceMeta.load(p)
  assert loaded == m


def test_meta_missing_required_field():
  with pytest.raises(ValidationError):
    TraceMeta(tracer="x", arch="x86_64")  # missing register_* / binary_*


def test_archinfo_register_count():
  ai = ArchInfo(name="i386", register_names=["EAX", "EIP"], register_size=4, big_endian=False)
  assert ai.register_count == 2


def test_meta_threads_flag_round_trip(tmp_path):
  # Task 16: a format 2 trace says it has thread sidecars; format 1 defaults to one thread
  assert _meta().threads is False
  m = _meta(format_version=2, threads=True)
  m.save(tmp_path / "0.meta.json")
  back = TraceMeta.load(tmp_path / "0.meta.json")
  assert (back.format_version, back.threads) == (2, True)


def test_thread_info_defaults():
  t = ThreadInfo(tid=5)
  assert (t.parent_tid, t.first_clnum, t.instructions, t.forked) == (None, None, 0, False)
