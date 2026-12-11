"""Reader and writer for QIRA change logs (the ``<id>`` trace files) and ``<id>_mods``.

A change log is an array of 24-byte records ``struct change { u64 address; u64 data;
u32 clnum; u32 flags; }``. Record 0 is a header whose first 4 bytes hold the entry count
(the header included), so the reader starts at record 1. This is a straight Python 3 port of
``middleware/qira_log.py`` (``qira.legacy.qira_log``); the binary format is unchanged so the
legacy reader and the C++ qiradb keep working.

The flag/type mapping is reconciled with the C++ side (``Trace.cpp`` ``get_type_from_flags``):
it adds the ``s`` (syscall) and ``?`` (invalid) types the legacy Python ``flag_to_type`` was
missing. ``IS_SYSCALL`` is the ``0x08000000`` bit the legacy module called ``IS_BIGE`` and
marked "not supported".
"""

from __future__ import annotations

import struct
from typing import BinaryIO, NamedTuple

# flag bits in the 24-byte change record
IS_VALID = 0x80000000
IS_WRITE = 0x40000000
IS_MEM = 0x20000000
IS_START = 0x10000000
IS_SYSCALL = 0x08000000  # the C++ reader's IS_SYSCALL; legacy qira_log called this IS_BIGE
SIZE_MASK = 0xFF  # size in bits, in the low byte of flags

_RECORD = struct.Struct("QQII")  # address, data, clnum, flags
RECORD_SIZE = _RECORD.size  # 0x18

# a single change tuple, as read from / written to the log
Change = tuple[int, int, int, int]  # (address, data, clnum, flags)


def flag_to_type(flags: int) -> str:
  """Map a record's ``flags`` to its one-character type.

  Returns one of ``I`` (instruction start), ``s`` (syscall), ``S`` (memory store),
  ``L`` (memory load), ``W`` (register write), ``R`` (register read) or ``?`` (invalid).
  Mirrors the C++ ``get_type_from_flags`` so both readers agree.
  """
  if not flags & IS_VALID:
    return "?"
  if flags & IS_START:
    return "I"
  if flags & IS_SYSCALL:
    return "s"
  mem = flags & IS_MEM
  write = flags & IS_WRITE
  if mem and write:
    return "S"
  if mem:
    return "L"
  if write:
    return "W"
  return "R"


def get_log_length(f: BinaryIO) -> int | None:
  """Read the entry count from a log's header (record 0), or ``None`` if unreadable."""
  try:
    f.seek(0)
    return struct.unpack("I", f.read(4))[0]
  except (OSError, struct.error):
    return None


def read_log(f: BinaryIO, seek: int = 1, cnt: int = 0) -> list[Change]:
  """Read change records from ``f``, starting at record ``seek`` (default 1, past the header).

  Reads ``cnt`` records, or all of them when ``cnt == 0``, stopping at the first record that
  is not ``IS_VALID``. Returns a list of ``(address, data, clnum, flags)`` tuples.
  """
  f.seek(seek * RECORD_SIZE)
  data = f.read() if cnt == 0 else f.read(cnt * RECORD_SIZE)

  out: list[Change] = []
  for i in range(0, len(data) - RECORD_SIZE + 1, RECORD_SIZE):
    address, payload, clnum, flags = _RECORD.unpack_from(data, i)
    if not flags & IS_VALID:
      break
    out.append((address, payload, clnum, flags))
  return out


def write_log(path: str, changes: list[Change]) -> None:
  """Write ``changes`` to ``path`` with the header record the reader expects.

  The header's count includes the header itself (``len(changes) + 1``), matching the tracer
  (``qemu_mods/tci.c``) and the legacy ``write_log``.
  """
  parts = [struct.pack("I", len(changes) + 1) + b"\x00" * 0x14]
  for address, data, clnum, flags in changes:
    parts.append(_RECORD.pack(address, data, clnum, flags))
  with open(path, "wb") as f:
    f.write(b"".join(parts))


class LogHeader(NamedTuple):
  """Record 0 of a change log (the tracer's ``struct logstate``).

  ``parent_id`` is ``-1`` for a trace that was not forked; for a fork (a guest ``fork()`` or a
  fork-at-clnum replay) it is the trace it was forked from, and ``first_clnum`` is the clnum the
  fork started at.
  """

  change_count: int  # records in the log, the header included
  max_clnum: int  # the tracer's last clnum
  is_filtered: int
  first_clnum: int
  parent_id: int
  pid: int


_HEADER = struct.Struct("IIIIii")


def read_header(f: BinaryIO) -> LogHeader:
  """Read a log's header record. Raises :class:`ValueError` if the file is too short."""
  f.seek(0)
  raw = f.read(_HEADER.size)
  if len(raw) < _HEADER.size:
    raise ValueError("not a QIRA change log: header is %d bytes" % len(raw))
  return LogHeader(*_HEADER.unpack(raw))


class ReplayedSyscall(NamedTuple):
  """One syscall from a ``<id>_replay`` file: its result and the bytes the kernel wrote."""

  clnum: int
  nr: int
  ret: int
  writes: list[tuple[int, bytes]]  # (guest address, bytes), in the order the tracer read them


def read_replay(path: str) -> list[ReplayedSyscall]:
  """Read a ``<id>_replay`` file (Task 15).

  The plugin writes one ``IS_SYSCALL`` record per syscall (``address`` = number, ``data`` =
  return value as an unsigned 64-bit value) followed by ``IS_MEM|IS_WRITE`` records holding up
  to 8 kernel-written bytes each, least significant byte first. A fork child replays these until
  its fork point.
  """
  with open(path, "rb") as f:
    records = read_log(f)
  out: list[ReplayedSyscall] = []
  for address, data, clnum, flags in records:
    if flags & IS_SYSCALL:
      ret = data - (1 << 64) if data >= 1 << 63 else data
      out.append(ReplayedSyscall(clnum=clnum, nr=address, ret=ret, writes=[]))
    elif out and flags & IS_MEM:
      n = (flags & SIZE_MASK) // 8
      out[-1].writes.append((address, data.to_bytes(8, "little")[:n]))
  return out


def read_mods(path: str) -> list[Change]:
  """Read a ``<id>_mods`` file (the user's injected memory/register edits for a fork)."""
  with open(path, "rb") as f:
    return read_log(f)


def write_mods(path: str, changes: list[Change]) -> None:
  """Write a ``<id>_mods`` file (same 24-byte format as a change log)."""
  write_log(path, changes)
