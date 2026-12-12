"""Fakes for the run manager tests (Task 22): a backend whose runs are not processes.

A :class:`FakeHandle`'s stdout is an asyncio StreamReader the test feeds, and its stdin records
what was written; :meth:`FakeHandle.exit` ends the "process".
"""

from __future__ import annotations

import asyncio

from qira.core.models import TraceMeta
from qira.core.tracers.base import TraceResult


class FakeStdin:
  def __init__(self):
    self.data = bytearray()
    self.closed = False
    self.broken = False

  def write(self, data):
    if self.broken:
      raise BrokenPipeError
    self.data += data

  async def drain(self):
    pass

  def close(self):
    self.closed = True

  async def wait_closed(self):
    pass


class FakeHandle:
  def __init__(self, run_id, fail=False):
    self.run_id = run_id
    self.stdin = FakeStdin()
    self.stdout = asyncio.StreamReader()
    self.returncode = None
    self.exited = asyncio.Event()
    self.signals = []
    self.fail = fail

  def exit(self, code=0, output=b""):
    if output:
      self.stdout.feed_data(output)
    self.stdout.feed_eof()
    self.returncode = code
    self.exited.set()

  async def wait(self):
    await self.exited.wait()
    if self.fail:
      raise OSError("disk full")
    meta = TraceMeta(
      tracer="fake",
      arch="x86_64",
      register_names=[],
      register_size=8,
      big_endian=False,
      binary_path="/bin/fake",
      binary_sha1="",
    )
    return TraceResult(
      trace_dir="/t", run_id=self.run_id, meta=meta, forks=(7,), returncode=self.returncode
    )

  def terminate(self):
    self.signals.append("TERM")
    self.exit(-15)

  def kill(self):
    self.signals.append("KILL")
    self.exit(-9)


class FakeBackend:
  def __init__(self):
    self.handles = []
    self.calls = []
    self.options = []

  async def start(self, binary, args=None, *, env_extra=None, **options):
    self.calls.append(("start", binary, args, env_extra))
    self.options.append(options)
    return self._new()

  async def start_fork(self, parent_id, clnum, *, registers=None, memory=None):
    self.calls.append(("fork", parent_id, clnum, registers, memory))
    return self._new()

  def _new(self):
    h = FakeHandle(len(self.handles))
    self.handles.append(h)
    return h
