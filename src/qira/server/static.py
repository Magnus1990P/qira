"""The static-analysis queries and edits (Task 27), ported from the legacy ``qira_webstatic``.

Names and tags (from the binary's symbols) need only a program; the views, functions, graphs and
edits need static analysis (``QIRA_WITH_STATIC``). Otherwise :func:`require_static` raises
:class:`StaticDisabledError` (a 404). Shared by the REST API and
the Socket.IO adapter. Graph layout uses Graphviz's ``dot`` in a temporary directory (the legacy
``/dot`` used fixed files in ``/tmp``); without Graphviz, :class:`GraphvizMissingError` (a 503).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path

from qira.core.static import ABITYPE
from qira.core.static.store import Static
from qira.server import schemas as s
from qira.server.state import ServerState

#: how long ``dot`` may take for one graph
DOT_TIMEOUT = 30


class StaticDisabledError(LookupError):
  """Static analysis is off (``QIRA_WITH_STATIC``) or there is no program."""


class GraphvizMissingError(RuntimeError):
  """Graphviz's ``dot`` is not installed."""


class StaticLookupError(LookupError):
  """No function or name at the requested place."""


def require_static(state: ServerState, *, analysis: bool = True) -> Static:
  """The program's static store (raises :class:`StaticDisabledError`).

  Names and tags come from the binary's symbols and work whenever there is a program
  (``analysis=False``), as in the legacy server; views, functions, graphs and edits of the
  analysis need ``QIRA_WITH_STATIC``.
  """
  if state.program is None:
    raise StaticDisabledError("no program: start the server with a binary or record a trace")
  if analysis and not state.settings.with_static:
    raise StaticDisabledError("static analysis is off (start the server with QIRA_WITH_STATIC=1)")
  return state.program.static


def names(state: ServerState, addresses: Iterable[int]) -> dict[str, str]:
  """The names of those addresses that have one, keyed by hex address (legacy ``getnames``)."""
  st = require_static(state, analysis=False)
  return {hex(a): t["name"] for a, t in st.get_tags(["name"], list(addresses)).items()}


def goto(state: ServerState, name: str) -> int:
  """The address named ``name`` (legacy ``gotoname``; raises :class:`StaticLookupError`)."""
  addr = require_static(state, analysis=False).get_address_by_name(name)
  if addr is None:
    raise StaticLookupError("no address is named %r" % name)
  return addr


def tags(state: ServerState, addresses: Iterable[int]) -> list[s.TagsOut]:
  """Name, comment and function start of each address (legacy ``gettagsa``)."""
  st = require_static(state, analysis=False)
  out = []
  for a in addresses:
    t = st[a]
    fn = t["function"]
    is_start = fn is not None and fn.start == a
    out.append(
      s.TagsOut(
        address=a,
        name=t["name"],
        comment=t["comment"],
        function=is_start,
        nargs=fn.nargs if is_start else None,
      )
    )
  return out


def all_tags(state: ServerState, addresses: Iterable[int]) -> list[dict[str, str]]:
  """Every tag of each address, as strings (legacy ``gettagss``)."""
  st = require_static(state, analysis=False)
  return [st[a].todict() for a in addresses]


#: tags a client may set (``instruction``, ``function``, ``crefs`` … are the analyser's)
SETTABLE_TAGS = frozenset({"name", "comment", "type", "len"})


def set_tags(state: ServerState, changes: Mapping[int, Mapping[str, object]]) -> None:
  """Set tags (legacy ``settags``): ``{address: {"name": "main", "comment": "…"}}``.

  Raises:
    ValueError: A tag that clients may not set.
  """
  st = require_static(state, analysis=False)
  for values in changes.values():
    bad = set(values) - SETTABLE_TAGS
    if bad:
      raise ValueError("tags %s cannot be set (allowed: %s)" % (sorted(bad), sorted(SETTABLE_TAGS)))
  for addr, values in changes.items():
    for tag, value in values.items():
      st[addr][tag] = value


def _row(st: Static, address: int, *, with_bytes: int = 0, dests: bool = False) -> s.StaticRow:
  """A static-view row for ``address`` (legacy ``copy_fields``)."""
  t = st[address]
  # a flat row shows an instruction only where one was decoded; a function row decodes it
  insn = t["instruction"] if dests or "instruction" in t else None
  row = s.StaticRow(
    address=address,
    type=t["type"],
    comment=t["comment"],
    instruction=str(insn) if insn is not None else None,
  )
  if with_bytes:
    row.bytes = list(st.memory(address, with_bytes))
  if dests and insn is not None:
    row.dests = [(d, kind) for d, kind in insn.dests()]
  return row


def _blocks(st: Static, fn) -> list[list[s.StaticRow]]:  # type: ignore[no-untyped-def]
  """A function's blocks in address order, each a list of rows with their dests."""
  return [
    [_row(st, a, dests=True) for a in sorted(b.addresses)]
    for b in sorted(fn.blocks, key=lambda b: b.start())
  ]


def view(state: ServerState, address: int, flat: bool, before: int, after: int) -> s.StaticViewOut:
  """The static view at ``address`` (legacy ``getstaticview``).

  The blocks of the function ``address`` is in, unless ``flat`` or it is in none; then a flat
  listing of ``before`` items before and ``after`` from ``address`` on (an item is an
  instruction or data of its known length, else one byte).
  """
  st = require_static(state)
  fn = st[address]["function"]
  if fn is not None and not flat:
    return s.StaticViewOut(kind="function", blocks=_blocks(st, fn))

  back: list[tuple[int, int]] = []
  i = address
  while len(back) < before:
    for j in range(1, 256):
      if "len" in st[i - j] and st[i - j]["len"] == j:
        i -= j
        back.append((i, j))
        break
    else:
      i -= 1
      back.append((i, 1))
  items = back[::-1]
  i = address
  while len(items) < before + after:
    n = (st[i]["len"] or 1) if "len" in st[i] else 1
    items.append((i, n))
    i += n
  return s.StaticViewOut(kind="flat", rows=[_row(st, a, with_bytes=n) for a, n in items])


def function(state: ServerState, address: int) -> s.FunctionOut:
  """The function that contains ``address`` (raises :class:`StaticLookupError`)."""
  st = require_static(state)
  fn = st[address]["function"]
  if fn is None:
    raise StaticLookupError("no function at 0x%x" % address)
  return s.FunctionOut(
    start=fn.start, name=st[fn.start]["name"], abi=fn.abi, nargs=fn.nargs, blocks=_blocks(st, fn)
  )


def function_dot(state: ServerState, address: int) -> str:
  """The control-flow graph of the function at ``address`` as Graphviz source."""
  fn = function(state, address)
  lines = ["digraph G {", '  node [shape=box fontname="monospace"];']
  starts = {blk[0].address for blk in fn.blocks if blk}
  for blk in fn.blocks:
    if not blk:
      continue
    label = "\\l".join(
      ("%x  %s" % (r.address, r.instruction or "")).replace('"', '\\"') for r in blk
    )
    lines.append('  "%x" [label="%s\\l"];' % (blk[0].address, label))
    for dest, _kind in blk[-1].dests or []:
      if dest in starts:
        lines.append('  "%x" -> "%x";' % (blk[0].address, dest))
  lines.append("}")
  return "\n".join(lines) + "\n"


def layout(dot_source: str, fmt: str = "dot") -> str:
  """Lay out Graphviz source with ``dot -T<fmt>`` (the legacy ``/dot`` service).

  Raises:
    GraphvizMissingError: ``dot`` is not installed.
    ValueError: ``dot`` rejected the source.
  """
  exe = shutil.which("dot")
  if exe is None:
    raise GraphvizMissingError("Graphviz is not installed (sudo apt-get install graphviz)")
  with tempfile.TemporaryDirectory(prefix="qira-dot-") as tmp:
    src = Path(tmp) / "in.dot"
    src.write_text(dot_source)
    proc = subprocess.run(
      [exe, "-T" + fmt, str(src)], capture_output=True, text=True, timeout=DOT_TIMEOUT, check=False
    )
  if proc.returncode != 0:
    raise ValueError("dot failed: %s" % proc.stderr.strip())
  return proc.stdout


def make(state: ServerState, kind: str, address: int) -> None:
  """Change what is at ``address`` (legacy ``make``): function, code, data, string, undefined."""
  st = require_static(state)
  t = st[address]
  if kind == "function":
    st.analyzer.make_function_at(st, address)
  elif kind == "code":
    t["instruction"]  # noqa: B018 -- reading it disassembles and tags the address
  elif kind == "data":
    t["type"] = "data"
    t["len"] = {1: 2, 2: 4}.get(t["len"], 1)  # cycle byte -> word -> dword -> byte
  elif kind == "string":
    end = address
    while True:
      b = st.memory(end, 1)
      if not b or b[0] == 0:
        break
      end += 1
    if end == address:
      return
    text = st.memory(address, end - address).decode("latin-1")
    t["type"] = "string"
    t["len"] = end - address
    t["name"] = "a" + "".join(c for c in text if c.isascii() and c.isalnum())
  elif kind == "undefined":
    for tag in ("len", "type", "instruction"):
      del t[tag]
  else:
    raise ValueError("cannot make %r" % kind)


def set_function_args(state: ServerState, address: int, args: str) -> s.FunctionOut:
  """Set a function's argument count, optionally with its ABI (legacy ``setfunctionargswrap``).

  ``args`` is ``"3"`` or ``"X64_SYSV 3"`` (an :class:`~qira.core.static.ABITYPE` name).

  Raises:
    StaticLookupError: No function at ``address``.
    ValueError: ``args`` is not in either form.
  """
  st = require_static(state)
  fn = st[address]["function"]
  if fn is None:
    raise StaticLookupError("no function at 0x%x" % address)
  parts = args.split()
  try:
    if len(parts) == 1:
      fn.nargs = int(parts[0])
    elif len(parts) == 2:
      abi = parts[0].upper()
      if not hasattr(ABITYPE, abi) or abi.startswith("_"):
        raise ValueError("unknown ABI %r" % parts[0])
      fn.nargs = int(parts[1])
      fn.update_abi(abi)
    else:
      raise ValueError
  except ValueError as e:
    raise ValueError(str(e) or "want 'N' or 'ABI N', got %r" % args) from None
  return function(state, address)
