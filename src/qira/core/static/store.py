"""The ``Static`` tag store: the managed key-value model of one binary's static view.

A Python 3 port of ``static2/static2.Static``. Addresses map to :class:`Tags`; names are
deduplicated and reverse-indexed; requesting an address's ``instruction`` tag triggers
disassembly against the binary's :class:`~qira.core.arch.Arch`. The legacy global
``/tmp/qira_binary`` symlink and the constructor-started analysis thread are gone -- analysis is
driven explicitly by the caller (see :meth:`Static.process`).

The legacy pickle cache (disabled dead code) is replaced by an opt-in JSON cache, keyed by the
binary's SHA-1, under a caller-supplied directory: it persists address names (symbol- and
analysis-derived) so re-opening a binary is cheap, without executing pickled state.
"""

from __future__ import annotations

import json
import os
import re

from qira.core.arch import Arch
from qira.core.static import analyzer, loader
from qira.core.static.model import Tags

CACHE_VERSION = 1


class Static:
  """All static knowledge about one binary, as a managed tag store.

  ``static[address]`` is that address's :class:`~qira.core.static.model.Tags`;
  ``static["name"]`` is a global tag (``entry``, ``arch``, ``functions``, ``blocks``,
  ``segments``). The constructor loads the ELF and, with ``cache_dir``, the cached names.

  Args:
    path: The binary.
    debug: Print progress at 1 and above.
    cache_dir: Directory of the JSON name cache, or ``None`` for no cache.
  """

  def __init__(self, path: str, debug: int = 1, cache_dir: str | None = None):
    self.tags: dict[int, Tags] = {}
    self.path = path
    self.debug = debug
    self.cache_dir = cache_dir
    self.arch: Arch | None = None

    self.rnames: dict[str, int] = {}

    self.global_tags = Tags(self)
    self.global_tags["functions"] = set()
    self.global_tags["blocks"] = set()
    self.global_tags["segments"] = []

    self.base_memory: dict[tuple[int, int], bytes] = {}
    self.analyzer = analyzer

    loader.load_binary(self)
    if self.debug >= 1:
      print("*** elf loaded")

    self._cache_loaded = self.load_cache()

  # ---- names ---------------------------------------------------------
  def set_name(self, address: int, name: str) -> str:
    """Register ``name`` for ``address``, appending ``_`` until it is unique; return it."""
    if name not in self.rnames:
      self.rnames[name] = address
    elif address != self.rnames[name]:
      return self.set_name(address, name + "_")
    return name

  def _auto_update_name(self, address: int, name: str) -> None:
    """Set a name from an analysis, unless a user/symbol name already won the address."""
    if not self[address]["name"]:
      self[address]["name"] = name

  def get_address_by_name(self, name: str) -> int | None:
    """The address named ``name``, or ``None``."""
    return self.rnames.get(name)

  def _insert_names(self, st: object) -> str:
    """Replace ``0x…`` literals in a string with the name of that address, when one exists."""
    text = str(st)
    for val in (int(x, 16) for x in re.findall(r"(?<=0x)[0-9a-f]+", text)):
      name = self[val]["name"]
      if name:
        text = text.replace(hex(val), name)
    return text

  # ---- tags ----------------------------------------------------------
  def get_tags(self, filt: list[str], addresses: list[int] | None = None) -> dict[int, dict]:
    """The ``filt`` tags that are set, per address (all known addresses by default).

    Addresses with none of them set are left out.
    """
    ret: dict[int, dict] = {}
    for a in self.tags.keys() if addresses is None else addresses:
      rret = {f: self[a][f] for f in filt if self[a][f] is not None}
      if rret:
        ret[a] = rret
    return ret

  def __setitem__(self, address: object, dat: object) -> None:
    if isinstance(address, str):
      self.global_tags[address] = dat

  def __getitem__(self, address: object):  # type: ignore[no-untyped-def]
    if isinstance(address, str):
      return self.global_tags[address] if address in self.global_tags else None
    assert isinstance(address, int)
    if address not in self.tags:
      self.tags[address] = Tags(self, address)
    return self.tags[address]

  # ---- memory --------------------------------------------------------
  def memory(self, address: int, ln: int) -> bytes:
    """``ln`` bytes of static memory at ``address`` (as much as is mapped, from the left)."""
    out = bytearray()
    chunks = list(self.base_memory.keys())  # snapshot: chunks may be added concurrently
    for i in range(ln):
      ri = address + i
      for ss, se in chunks:
        if ss <= ri < se:
          try:
            out.append(self.base_memory[(ss, se)][ri - ss])
          except (KeyError, IndexError):
            return bytes(out)
          break
      else:
        break  # unmapped byte: stop (callers expect a left-anchored run)
    return bytes(out)

  def add_memory_chunk(self, address: int, dat: bytes) -> None:
    """Map ``dat`` at ``address`` as base memory and a segment (ignored if a chunk starts there)."""
    for laddress, llength in list(self.base_memory):
      if address == laddress:
        if self.base_memory[(laddress, llength)] != dat and self.debug >= 1:
          print("*** WARNING, changing segment", hex(laddress), llength)
        return
    self["segments"].append((address, len(dat)))
    self.base_memory[(address, address + len(dat))] = dat

  # ---- analysis ------------------------------------------------------
  def process(self) -> None:
    """Run function/block analysis (explicit; no constructor thread)."""
    self.analyzer.analyze_functions(self)
    if self.debug >= 1:
      print("*** static found %d functions" % len(self["functions"]))
    self.save_cache()

  # ---- JSON name cache ----------------------------------------------
  def _cache_path(self) -> str | None:
    """``<cache_dir>/<sha1>.json``, or ``None`` without a cache dir."""
    if not self.cache_dir:
      return None
    from qira.core.binary import sha1_file

    return os.path.join(self.cache_dir, sha1_file(self.path) + ".json")

  def serialize(self) -> dict:
    """The cacheable state: address names (the only tag worth persisting)."""
    names = {hex(a): self.tags[a]["name"] for a in self.tags if self.tags[a]["name"]}
    return {
      "version": CACHE_VERSION,
      "arch": self.arch.name if self.arch else None,
      "entry": self.global_tags["entry"],
      "names": names,
    }

  def deserialize(self, dat: dict) -> None:
    """Apply the names from a :meth:`serialize` dict."""
    for addr_s, name in dat.get("names", {}).items():
      self[int(addr_s, 16)]["name"] = name

  def load_cache(self) -> bool:
    """Load the names from the JSON cache; False if there is none or it is unreadable/stale."""
    path = self._cache_path()
    if not path or not os.path.isfile(path):
      return False
    try:
      with open(path) as f:
        dat = json.load(f)
      if dat.get("version") != CACHE_VERSION:
        return False
      self.deserialize(dat)
    except (OSError, ValueError):
      return False
    if self.debug >= 1:
      print("*** read static cache", path)
    return True

  def save_cache(self) -> None:
    """Write the JSON cache atomically (no-op without a cache dir; write errors are ignored)."""
    path = self._cache_path()
    if not path:
      return
    try:
      os.makedirs(os.path.dirname(path), exist_ok=True)
      tmp = path + ".tmp"
      with open(tmp, "w") as f:
        json.dump(self.serialize(), f)
      os.replace(tmp, path)
    except OSError as e:
      if self.debug >= 1:
        print("*** static cache write failed:", e)
