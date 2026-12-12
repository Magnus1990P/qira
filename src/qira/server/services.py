"""The queries behind the read endpoints, shared by the REST API and the Socket.IO adapter.

Each function takes the :class:`~qira.server.state.ServerState` and plain arguments and returns
the response models of :mod:`qira.server.schemas`. They port the legacy ``qira_webserver``
handlers (``getregisters``, ``getmemory``, ``getinstructions``, ``getclnum``, ``getchanges``, the
``strace``/``setpicture``/``pmaps`` pushes) onto :mod:`qira.core`, keeping what the UI relies on
(the register actions, the instruction depth and slice flags, the sampled change list).
"""

from __future__ import annotations

from collections.abc import Iterable
from importlib import metadata as _metadata

from qira.core import analysis as _analysis
from qira.core.static import model as _model
from qira.server import schemas as s
from qira.server.state import ServerState

#: the legacy UI asks for the first 50 records of the next clnum to colour the registers
REGISTER_ACTION_LIMIT = 50
#: the most bytes one memory request may ask for
MAX_MEMORY = 1 << 20
#: how many clnums of a change list are always sent around the focus clnum
_CHANGE_CONTEXT = 4


def health() -> s.Health:
  """The server is up."""
  try:
    version = _metadata.version("qira")
  except _metadata.PackageNotFoundError:
    version = "unknown"
  return s.Health(version=version)


def program(state: ServerState) -> s.ProgramOut:
  """The program's identity (raises ``NoProgramError``)."""
  prog = state.require_program()
  info = prog.binary
  functions = prog.static["functions"] or ()
  return s.ProgramOut(
    path=info.path,
    sha1=info.sha1,
    arch=info.arch,
    os=info.os,
    format=info.format,
    static=bool(functions),
  )


def arch(state: ServerState) -> s.ArchOut:
  """The program's register layout."""
  a = state.require_program().arch
  return s.ArchOut(
    name=a.name,
    register_names=list(a.register_names),
    register_size=a.register_size,
    big_endian=a.big_endian,
  )


# ---- traces ------------------------------------------------------------
def clnum_range(trace) -> tuple[int, int]:  # type: ignore[no-untyped-def]
  """``(minclnum, maxclnum)`` of a trace; ``(0, 0)`` while nothing is indexed.

  qiradb reports an empty trace's ``minclnum`` as ``2**32 - 1``.
  """
  mn, mx = trace.minclnum(), trace.maxclnum()
  return (mx, mx) if mn > mx else (mn, mx)


def resolve_tid(trace, tid: int | None) -> int | None:  # type: ignore[no-untyped-def]
  """The ``tid`` to pass to qiradb: ``None`` for "every thread".

  A trace without a ``_tidmap`` (format 1) is one thread; its own tid means the whole trace
  (qiradb would match nothing). A tid the trace does not have is rejected.

  Raises:
    ValueError: The trace has no thread ``tid``.
  """
  if tid is None:
    return None
  known = [t.tid for t in trace.threads()]
  if tid not in known:
    raise ValueError("trace %d has no thread %d (threads: %s)" % (trace.run_id, tid, known))
  if not trace.db.threads():  # no _tidmap: a one-thread trace
    return None
  return tid


def trace_summary(state: ServerState, fork: int) -> s.TraceSummary:
  """One trace's lineage and clnum range."""
  return s.TraceSummary(**_summary_fields(state, fork))


def _summary_fields(state: ServerState, fork: int) -> dict:
  """The :class:`~qira.server.schemas.TraceSummary` fields of trace ``fork``."""
  trace = state.trace(fork)
  try:
    header = state.store.header(fork)
    parent, start = header.parent_id, header.first_clnum
  except (OSError, ValueError):
    parent, start = -1, 0
  meta = state.meta(fork)
  if meta is not None:  # the header of a live trace is not final yet; meta.json is
    parent, start = meta.parent_id, meta.start_clnum
  threads = trace.db.threads()
  mn, mx = clnum_range(trace)
  return {
    "fork": fork,
    "parent": parent if parent >= 0 and parent != fork else None,
    "start_clnum": start,
    "minclnum": mn,
    "maxclnum": mx,
    "threads": max(1, len(threads)),
    "finished": meta is not None,
  }


def traces(state: ServerState) -> list[s.TraceSummary]:
  """Every trace in the trace directory that can be opened."""
  out = []
  for fork in state.forks():
    try:
      out.append(trace_summary(state, fork))
    except LookupError:
      continue  # e.g. a reserved, still empty trace without meta.json and no program
  return out


def trace_detail(state: ServerState, fork: int) -> s.TraceDetail:
  """A trace's summary plus its recording metadata, without the environment (A10)."""
  meta = state.meta(fork)
  meta_out = None
  if meta is not None:
    meta_out = s.TraceMetaOut(**meta.model_dump(include=set(s.TraceMetaOut.model_fields)))
  return s.TraceDetail(**_summary_fields(state, fork), meta=meta_out)


def registers(
  state: ServerState, fork: int, clnum: int, tid: int | None = None
) -> list[s.RegisterOut]:
  """The registers at ``clnum`` and what the next instruction does with each."""
  trace = state.trace(fork)
  tid = resolve_tid(trace, tid)
  a = trace.arch
  values = trace.raw_registers(clnum, tid)
  actions: dict[int, set[str]] = {}
  for c in trace.db.changes(clnum + 1, REGISTER_ACTION_LIMIT, tid):
    if c["type"] in ("R", "W"):
      actions.setdefault(c["address"], set()).add(c["type"])
  out = []
  for i, name in enumerate(a.register_names):
    if name is None:
      continue
    address = i * a.register_size
    act = actions.get(address, set())
    regaction = {
      frozenset(): "",
      frozenset("R"): "regread",
      frozenset("W"): "regwrite",
      frozenset("RW"): "regreadwrite",
    }[frozenset(act)]
    out.append(
      s.RegisterOut(
        name=name,
        num=i,
        address=address,
        value=values[i] if i < len(values) else 0,
        size=a.register_size,
        regactions=regaction,  # type: ignore[arg-type]
      )
    )
  return out


def memory(state: ServerState, fork: int, clnum: int, address: int, length: int) -> s.MemoryOut:
  """``length`` bytes at ``address`` as of ``clnum``, static memory filling the gaps."""
  if not 0 < length <= MAX_MEMORY:
    raise ValueError("length must be 1..%d" % MAX_MEMORY)
  trace = state.trace(fork)
  return s.MemoryOut(
    clnum=clnum,
    address=address,
    length=length,
    data=trace.memory(clnum, address, length),
    big_endian=trace.arch.big_endian,
    ptrsize=trace.arch.register_size,
  )


def instructions(
  state: ServerState,
  fork: int,
  clnum: int,
  before: int = 5,
  after: int = 20,
  tid: int | None = None,
) -> list[s.InstructionOut]:
  """Up to ``before`` instructions before ``clnum`` and ``after`` from it on.

  With ``tid``, only that thread's instructions (the others are skipped, not counted).
  """
  trace = state.trace(fork)
  tid = resolve_tid(trace, tid)
  dmap = state.analysis(fork).dmap
  in_slice = set(_analysis.slice(trace.db, clnum))
  mn, mx = trace.minclnum(), trace.maxclnum()

  def row(i: int) -> s.InstructionOut | None:
    """The instruction of clnum ``i``, or ``None`` if it has none (or another thread ran it)."""
    recs = trace.db.changes(i, 1, tid)
    if not recs or recs[0]["type"] != "I":
      return None
    address, size = recs[0]["address"], recs[0]["data"]
    text, name, comment = _disassemble(state, trace, i, address, size)
    d = i - mn
    return s.InstructionOut(
      clnum=i,
      address=address,
      size=size,
      instruction=text,
      name=name,
      comment=comment,
      depth=dmap[d] if 0 <= d < len(dmap) else 0,
      slice=i in in_slice,
    )

  top: list[s.InstructionOut] = []
  i = clnum - 1
  while len(top) < before and i >= mn:
    r = row(i)
    if r is not None:
      top.append(r)
    i -= 1
  rest: list[s.InstructionOut] = []
  i = clnum
  while len(rest) < after and i <= mx:
    r = row(i)
    if r is not None:
      rest.append(r)
    i += 1
  return top[::-1] + rest


def _disassemble(state: ServerState, trace, clnum: int, address: int, size: int):  # type: ignore[no-untyped-def]
  """The instruction text at ``address`` (static view, else the trace's bytes), name, comment."""
  name = comment = None
  text = ""
  static = trace.static
  if static is not None:
    tags = static[address]
    insn = tags["instruction"]
    try:
      text = insn.render(trace.registers(clnum))
    except Exception:  # an operand the resolver cannot evaluate: plain text
      text = str(insn)
    name = tags["name"] or None
    comment = tags["comment"] or None
  if not text:
    raw = bytes(b or 0 for b in trace.memory(clnum, address, max(size, 1), fill_static=False))
    text = str(_model.Instruction(raw, address, trace.arch))
  return text, name, comment


def changes_at(
  state: ServerState,
  fork: int,
  clnum: int,
  types: Iterable[str] = "ILSRWs",
  limit: int = 100,
  tid: int | None = None,
) -> list[s.ChangeOut]:
  """The records of ``clnum`` whose type is in ``types``, at most ``limit`` (legacy ``getclnum``)."""
  wanted = set(types)
  trace = state.trace(fork)
  out = []
  for c in trace.db.changes(clnum, 0, resolve_tid(trace, tid)):
    if c["type"] not in wanted:
      continue
    out.append(
      s.ChangeOut(
        clnum=c["clnum"], type=c["type"], address=c["address"], data=c["data"], size=c["size"]
      )
    )
    if len(out) >= limit:
      break
  return out


def changes(
  state: ServerState,
  fork: int,
  address: int,
  ctype: str,
  start: int = 0,
  end: int | None = None,
  cscale: int = 0,
  clnum: int | None = None,
  tid: int | None = None,
) -> s.ChangesOut:
  """The clnums in ``[start, end)`` with a ``ctype`` record at ``address`` (legacy ``getchanges``).

  More than 50 are thinned out as the legacy server did: one per ``cscale`` clnums, plus the
  ones nearest ``clnum`` on each side.
  """
  trace = state.trace(fork)
  stop = trace.maxclnum() + 1 if end is None else end
  found = trace.db.clnums_by_address(address, ctype, start, stop, 0, resolve_tid(trace, tid))
  return s.ChangesOut(
    fork=fork,
    address=address,
    type=ctype,  # type: ignore[arg-type]
    clnums=sample_clnums(found, cscale, clnum if clnum is not None else start),
  )


def sample_clnums(found: list[int], cscale: int, focus: int) -> list[int]:
  """Thin an ascending clnum list for display (the legacy ``getchanges`` rule).

  Up to 50 are returned as they are. Otherwise one clnum per ``cscale`` (a clnum is dropped when
  it is within ``cscale`` of the last one kept), plus the four before and after ``focus``.
  """
  if len(found) <= 50:
    return list(found)
  send: set[int] = set()
  bisect = 0
  last: int | None = None
  for n, cl in enumerate(found):
    if cl <= focus:
      bisect = n
    if last is not None and cl - last < cscale:
      continue
    send.add(cl)
    last = cl
  send.update(found[max(0, bisect - _CHANGE_CONTEXT) : bisect + _CHANGE_CONTEXT + 1])
  return sorted(send)


def strace(state: ServerState, fork: int) -> list[s.SyscallOut]:
  """The trace's syscalls."""
  return [
    s.SyscallOut(clnum=c.clnum, pid=c.pid, name=c.name, args=c.args, ret=c.ret, text=c.text)
    for c in state.trace(fork).syscalls()
  ]


def timeline(state: ServerState, fork: int) -> s.TimelineOut:
  """The call-depth timeline picture of the trace."""
  trace = state.trace(fork)
  a = state.analysis(fork)
  return s.TimelineOut(
    fork=fork,
    minclnum=trace.minclnum(),
    maxclnum=trace.maxclnum(),
    maxdepth=a.maxd,
    picture=a.picture,
  )


def threads(state: ServerState, fork: int) -> list[s.ThreadOut]:
  """The trace's threads."""
  return [s.ThreadOut(**t.model_dump()) for t in state.trace(fork).threads()]


def pmaps(state: ServerState) -> list[s.PageOut]:
  """The pages any trace touched; ``memory`` gives way to a more specific kind (as legacy)."""
  rank = {"instruction": 3, "romemory": 2, "memory": 1}
  merged: dict[int, str] = {}
  for fork in state.forks():
    try:
      pages = state.trace(fork).db.pmaps()
    except LookupError:
      continue
    for page, kind in pages.items():
      if rank.get(kind, 0) > rank.get(merged.get(page, ""), 0):
        merged[page] = kind
  return [s.PageOut(address=a, kind=k) for a, k in sorted(merged.items())]  # type: ignore[arg-type]
