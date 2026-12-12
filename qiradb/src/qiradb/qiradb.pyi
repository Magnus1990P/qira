# Type stub for the compiled qiradb extension (qiradb.pyx). The behaviour is specified by the
# conformance suite in qiradb/tests/; this file only gives the API its types.
from typing import TypedDict

class Change(TypedDict):
  """One change-log record, as the ``fetch_changes_by_clnum`` queries return it."""

  address: int
  data: int
  clnum: int
  type: str  # I s S L W R ?
  size: int  # in bits

class ThreadSummary(TypedDict):
  """One thread's runs in the trace's ``<log>_tidmap``."""

  tid: int
  first_clnum: int  # start of its first run
  last_clnum: int  # last clnum it ran
  instructions: int  # clnums it ran (clnum 0 not counted)
  switches: int  # runs

class PyTrace:
  """An open QIRA change log, indexed on a background thread that follows the file as it grows.

  Queries see only the records indexed so far. ``tid`` arguments restrict a query to one
  thread (from ``<log>_tidmap``); ``None`` means every thread.

  Args:
    filename: The change log.
    trace_index: The trace's number.
    register_size: Bytes per register slot.
    register_count: Register slots (padding included).
    is_big_endian: The guest's byte order.

  Raises:
    IOError: The log cannot be opened.
  """

  def __init__(
    self,
    filename: str | bytes,
    trace_index: int,
    register_size: int,
    register_count: int,
    is_big_endian: bool,
  ) -> None: ...
  def get_maxclnum(self) -> int:
    """The highest clnum indexed so far."""
  def get_minclnum(self) -> int:
    """The lowest clnum indexed so far."""
  def did_update(self) -> bool:
    """Whether an indexing pass finished since the last call (each pass, not only the last)."""
  def get_pmaps(self) -> dict[int, str]:
    """The pages the trace touched: page address -> ``instruction``/``memory``/``romemory``."""
  def fetch_clnums_by_address_and_type(
    self,
    address: int,
    ttype: str | bytes,
    start_clnum: int,
    end_clnum: int,
    limit: int,
    tid: int | None = None,
  ) -> list[int]:
    """The clnums in ``[start_clnum, end_clnum)`` with a ``ttype`` record at ``address``.

    Ascending, at most ``limit`` of them (0: no limit).
    """
  def fetch_registers(self, clnum: int, tid: int | None = None) -> list[int]:
    """The register vector at ``clnum`` (-1: latest): each slot's last write at or before it.

    With ``tid``, that thread's own writes only.
    """
  def fetch_memory(self, clnum: int, address: int, llen: int) -> list[int]:
    """``llen`` bytes at ``address`` as of ``clnum`` (-1: latest).

    Each item is the byte value with bit ``0x100`` set, or 0 where the trace has no value for
    that byte at or before ``clnum``.
    """
  def fetch_changes_by_clnum(
    self, clnum: int, limit: int, tid: int | None = None
  ) -> list[Change]:
    """The records of ``clnum``, from its ``I`` record on, at most ``limit`` (0 or -1: all).

    A clnum without an ``I`` record, or (with ``tid``) one another thread ran, has none.
    """
  def fetch_tid(self, clnum: int) -> int | None:
    """The thread that ran ``clnum``, or ``None`` for a trace without a ``<log>_tidmap``."""
  def get_threads(self) -> list[ThreadSummary]:
    """The trace's threads in the order they first ran (empty without a ``<log>_tidmap``)."""
