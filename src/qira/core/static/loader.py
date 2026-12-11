"""Load an ELF into a :class:`~qira.core.static.store.Static`: arch, entry, segments, symbols.

A Python 3 port of ``static2/loader.py`` (pyelftools). The one behavioural change: the
architecture comes from :func:`qira.core.arch.detect_arch` -- the single arch source -- instead
of the loader's own duplicate ``e_machine`` table, so the loader and the disassembler can never
disagree about the arch. Segment data becomes the static base memory; function symbols, dynamic
relocations and PLT entries become address names.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection
from elftools.elf.sections import SymbolTableSection

from qira.core import arch as _arch

if TYPE_CHECKING:
  from qira.core.static.store import Static

PLT_ENTRY_SIZE = 0x10


def load_binary(static: Static) -> None:
  """Populate ``static`` from the ELF at ``static.path`` (no-op on a non-ELF)."""
  try:
    with open(static.path, "rb") as fh:
      elf = ELFFile(fh)
      _load(static, elf)
  except ELFError:
    if static.debug >= 1:
      print("*** loader: not an ELF, skipping static load of", static.path)


def _load(static: Static, elf: ELFFile) -> None:
  """Set the arch and entry, map the ``PT_LOAD`` segments and read the names."""
  static.arch = _arch.detect_arch(static.path)
  static.global_tags["arch"] = static.arch.name
  static.global_tags["entry"] = elf["e_entry"]

  for segment in elf.iter_segments():
    if segment["p_type"] == "PT_LOAD":
      memsize = segment["p_memsz"]
      static.add_memory_chunk(segment["p_vaddr"], segment.data().ljust(memsize, b"\x00"))

  ncount = 0
  for section in elf.iter_sections():
    if isinstance(section, RelocationSection):
      ncount += _load_relocations(static, elf, section)
    elif isinstance(section, SymbolTableSection):
      ncount += _load_symbols(static, section)

  if static.debug >= 1:
    print("** loaded %d names from %s" % (ncount, static.path))


def _load_relocations(static: Static, elf: ELFFile, section: RelocationSection) -> int:
  """Name relocation targets ``__<symbol>`` and the PLT stubs ``<symbol>``.

  Returns:
    The number of relocation names set (PLT stub names not counted).
  """
  symtable = cast(SymbolTableSection, elf.get_section(section["sh_link"]))
  if symtable.is_null():
    return 0

  ncount = 0
  for rel in section.iter_relocations():
    symbol = symtable.get_symbol(rel["r_info_sym"])
    if rel["r_offset"] != 0 and symbol.name != "":
      static[rel["r_offset"]]["name"] = "__" + symbol.name
      ncount += 1

  # name the PLT stubs after their relocation symbols, in order
  if section.name in (".rel.plt", ".rela.plt"):
    plt_symbols = [
      symtable.get_symbol(rel["r_info_sym"]).name for rel in section.iter_relocations()
    ]
    for plt in elf.iter_sections():
      if plt.name == ".plt":
        base = plt["sh_addr"] + PLT_ENTRY_SIZE
        for name, addr in zip(
          plt_symbols,
          range(base, base + PLT_ENTRY_SIZE * len(plt_symbols), PLT_ENTRY_SIZE),
          strict=False,
        ):
          static[addr]["name"] = name
  return ncount


def _load_symbols(static: Static, section: SymbolTableSection) -> int:
  """Name each ``STT_FUNC`` symbol's address; return how many were named."""
  ncount = 0
  for symbol in section.iter_symbols():
    if symbol["st_value"] != 0 and symbol.name != "" and symbol["st_info"]["type"] == "STT_FUNC":
      static[symbol["st_value"]]["name"] = symbol.name
      ncount += 1
  return ncount
