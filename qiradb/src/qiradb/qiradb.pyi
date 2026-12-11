# Type stub for the compiled qiradb extension (qiradb.pyx). The behaviour is specified by the
# conformance suite in qiradb/tests/; this file only gives the API its types.
from typing import TypedDict

class Change(TypedDict):
  address: int
  data: int
  clnum: int
  type: str  # I s S L W R ?
  size: int  # in bits

class ThreadSummary(TypedDict):
  tid: int
  first_clnum: int  # start of its first run
  last_clnum: int  # last clnum it ran
  instructions: int  # clnums it ran (clnum 0 not counted)
  switches: int  # runs

class PyTrace:
  def __init__(
    self,
    filename: str | bytes,
    trace_index: int,
    register_size: int,
    register_count: int,
    is_big_endian: bool,
  ) -> None: ...
  def get_maxclnum(self) -> int: ...
  def get_minclnum(self) -> int: ...
  def did_update(self) -> bool: ...
  def get_pmaps(self) -> dict[int, str]: ...
  def fetch_clnums_by_address_and_type(
    self,
    address: int,
    ttype: str | bytes,
    start_clnum: int,
    end_clnum: int,
    limit: int,
    tid: int | None = None,
  ) -> list[int]: ...
  def fetch_registers(self, clnum: int, tid: int | None = None) -> list[int]: ...
  def fetch_memory(self, clnum: int, address: int, llen: int) -> list[int]: ...
  def fetch_changes_by_clnum(
    self, clnum: int, limit: int, tid: int | None = None
  ) -> list[Change]: ...
  def fetch_tid(self, clnum: int) -> int | None: ...
  def get_threads(self) -> list[ThreadSummary]: ...
