"""What the UI can *do* (Task 27): start runs, fork, delete a fork, navigate, slice, analyse.

Like :mod:`qira.server.services`, these are shared by the REST API and the Socket.IO adapter.
Runs and forks go through the app's :class:`~qira.core.runs.RunManager`; a fork whose input
should come from the fork port is queued on the ``--server`` run's
:class:`~qira.core.tracers.socat.SocatServer`.
"""

from __future__ import annotations

import glob
import os
from collections.abc import Iterable
from typing import Literal

from qira.core import analysis as _analysis
from qira.core.arch import Arch
from qira.core.runs import RunInfo, RunManager
from qira.core.tracers.socat import SocatServer
from qira.server import schemas as s
from qira.server.services import resolve_tid
from qira.server.state import ServerState, TraceNotFoundError


class ConflictError(RuntimeError):
  """The request clashes with the server's state (a live trace, no ``--server`` run, …)."""


def run_out(info: RunInfo) -> s.RunOut:
  """The API view of a run."""
  return s.RunOut(**info.model_dump())


# ---- runs --------------------------------------------------------------
async def start_run(state: ServerState, manager: RunManager, req: s.RunRequest) -> s.RunOut:
  """Start tracing ``req.binary`` (default: the program).

  Raises:
    ValueError: The binary does not exist or cannot be traced.
    qira.core.runs.RunLimitError: ``max_runs`` runs are running.
  """
  binary = req.binary or state.require_program().path
  if not os.path.isfile(binary):
    raise ValueError("no such binary: %s" % binary)
  try:
    info = await manager.start(binary, req.args, env_extra=req.env)
  except NotImplementedError as e:  # an arch the plugin has no layout for
    raise ValueError(str(e)) from e
  if req.stdin == "empty":
    await manager.close_stdin(info.run_id)
  return run_out(info)


# ---- forks -------------------------------------------------------------
def pending_edits(
  arch: Arch, pending: Iterable[s.PendingEdit]
) -> tuple[dict[str, int], dict[int, bytes]]:
  """Convert legacy ``forkat`` edits (``{daddr, ddata}``) to register and memory edits.

  As the legacy server read them: ``daddr`` below 0x1000 is the register at offset ``daddr``
  (``index * register_size``), anything else a memory address; a ``ddata`` longer than 4
  characters is a register-sized value, otherwise one byte. Memory values are written in the
  arch's byte order.

  Raises:
    ValueError: ``ddata`` is not hex, or ``daddr`` is not a register offset.
  """
  size = arch.register_size
  registers: dict[str, int] = {}
  memory: dict[int, bytes] = {}
  for p in pending:
    try:
      value = int(p.ddata, 16)
    except ValueError:
      raise ValueError("ddata %r is not hex" % p.ddata) from None
    width = size if len(p.ddata) > 4 else 1
    if p.daddr < 0x1000:
      idx, rem = divmod(p.daddr, size)
      name = arch.register_names[idx] if idx < len(arch.register_names) and not rem else None
      if name is None:
        raise ValueError("0x%x is not a register of %s" % (p.daddr, arch.name))
      registers[name] = value
    else:
      order: Literal["big", "little"] = "big" if arch.big_endian else "little"
      memory[p.daddr] = (value & ((1 << (8 * width)) - 1)).to_bytes(width, order)
  return registers, memory


def fork_edits(
  state: ServerState, fork: int, req: s.ForkRequest
) -> tuple[dict[str, int], dict[int, bytes]]:
  """All edits of a fork request: ``pending`` plus ``registers`` and ``memory``.

  Raises:
    ValueError: An edit is malformed.
  """
  registers, memory = pending_edits(state.arch(fork), req.pending)
  registers.update(req.registers)
  for addr, data in req.memory.items():
    try:
      memory[int(addr, 0)] = bytes.fromhex(data)
    except ValueError:
      raise ValueError("memory edit %r=%r: want 0xADDR=hexbytes" % (addr, data)) from None
  return registers, memory


async def fork(
  state: ServerState,
  manager: RunManager,
  socat: SocatServer | None,
  fork: int,
  req: s.ForkRequest,
) -> s.RunOut | s.ForkQueued:
  """Fork trace ``fork`` at ``req.clnum`` with the edits, or queue it for the fork port.

  Raises:
    TraceNotFoundError: No such trace.
    ValueError: A bad edit, or the trace cannot be forked there (``ForkError``).
    ConflictError: ``stdin: fork_port`` without a ``--server`` run.
  """
  if not state.store.exists(fork):
    raise TraceNotFoundError("no trace %d" % fork)
  registers, memory = fork_edits(state, fork, req)
  if req.stdin == "fork_port":
    if socat is None:
      raise ConflictError("no fork port: the server was not started with --server")
    queued = socat.queue_fork(fork, req.clnum, registers=registers, memory=memory)
    return s.ForkQueued(queued=queued, fork_port=socat.fork_port)
  info = await manager.start_fork(fork, req.clnum, registers=registers, memory=memory)
  if req.stdin == "empty":
    await manager.close_stdin(info.run_id)
  return run_out(info)


def delete_trace(state: ServerState, manager: RunManager, fork: int) -> None:
  """Delete trace ``fork`` and its sidecars (legacy ``deletefork``).

  Raises:
    TraceNotFoundError: No such trace.
    ConflictError: A run is still writing it.
  """
  if not state.store.exists(fork):
    raise TraceNotFoundError("no trace %d" % fork)
  if fork in manager.running():
    raise ConflictError("trace %d is still being recorded (kill run %d first)" % (fork, fork))
  state.forget(fork)
  base = state.store.path(fork)
  for path in [base, base + ".meta.json", *glob.glob(glob.escape(base) + "_*")]:
    try:
      os.unlink(path)
    except FileNotFoundError:
      pass


# ---- navigation and analyses -------------------------------------------
def navigate(state: ServerState, fork: int, clnum: int, direction: str) -> s.ClnumOut:
  """The start (``back``) or end (``forward``) of the function call ``clnum`` is in.

  Walks the call-depth map from ``clnum`` until the depth drops below it (the legacy
  ``navigatefunction``), stopping at the trace's ends.
  """
  trace = state.trace(fork)
  dmap = state.analysis(fork).dmap
  mn, mx = trace.minclnum(), trace.maxclnum()
  if not mn <= clnum <= mx:
    raise ValueError("clnum %d is outside trace %d (%d..%d)" % (clnum, fork, mn, mx))
  step = -1 if direction == "back" else 1

  def depth(c: int) -> int:
    """The call depth at clnum ``c`` (-1 outside the map)."""
    i = c - mn
    return dmap[i] if 0 <= i < len(dmap) else -1

  mine = depth(clnum)
  ret = c = clnum
  while True:
    if depth(c) == mine - 1:
      break
    ret = c
    c += step
    if c <= mn or c >= mx:
      ret = max(mn, min(mx, c))
      break
  return s.ClnumOut(fork=fork, clnum=ret)


def slice_at(state: ServerState, fork: int, clnum: int) -> s.SliceOut:
  """The backward data slice of ``clnum`` (legacy ``doslice``)."""
  trace = state.trace(fork)
  return s.SliceOut(fork=fork, clnum=clnum, clnums=sorted(_analysis.slice(trace.db, clnum)))


def analyse(state: ServerState, fork: int, tid: int | None = None) -> s.TimelineOut:
  """Recompute the trace's analysis (one thread with ``tid``) and return its timeline."""
  trace = state.trace(fork)
  if tid is None:
    a = state.analysis(fork, force=True)
  else:
    a = trace.analyse(force=True, tid=resolve_tid(trace, tid))
  return s.TimelineOut(
    fork=fork,
    minclnum=trace.minclnum(),
    maxclnum=trace.maxclnum(),
    maxdepth=a.maxd,
    picture=a.picture,
  )
