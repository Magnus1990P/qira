"""Identify a binary's format, architecture and OS as a :class:`BinaryInfo`.

Ports ``qira_program.identify_program`` and folds in ``static2/loader.get_arch``, the two
places the legacy code sniffed binaries. ELF architecture is read straight from the header
(:func:`qira.core.arch.detect_arch`); PE and Mach-O are parsed with LIEF. The result is the
small, typed :class:`BinaryInfo` the rest of the core and the API consume -- not the legacy
``Program`` object's pile of ad-hoc attributes.

Scope is QIRA's: Linux (ELF) and Windows (PE). Mach-O is identified for completeness but not a
supported trace target.
"""

from __future__ import annotations

import hashlib

from qira.core import arch as _arch
from qira.core.models import BinaryInfo

# LIEF PE machine name -> canonical Arch name (see qira.core.arch)
_PE_MACHINE_TO_ARCH: dict[str, str] = {
  "I386": "i386",
  "AMD64": "x86_64",
  "ARM": "arm",
  "ARMNT": "arm",
  "ARM64": "aarch64",
}

# LIEF Mach-O cpu-type name -> canonical Arch name
_MACHO_CPU_TO_ARCH: dict[str, str] = {
  "X86_64": "x86_64",
  "x86_64": "x86_64",
  "X86": "i386",
  "I386": "i386",
  "ARM64": "aarch64",
  "ARM": "arm",
}


def sha1_file(path: str, chunk: int = 1 << 16) -> str:
  """The SHA-1 of a file, read in chunks (binaries can be large)."""
  h = hashlib.sha1()
  with open(path, "rb") as f:
    for block in iter(lambda: f.read(chunk), b""):
      h.update(block)
  return h.hexdigest()


def identify(path: str) -> BinaryInfo:
  """Identify the binary at ``path``.

  ELF is classified from its header without LIEF (the common, fast path); anything else is
  handed to LIEF. Raises :class:`ValueError` for a format QIRA does not recognise.
  """
  digest = sha1_file(path)
  with open(path, "rb") as f:
    magic = f.read(4)

  if magic[:4] == b"\x7fELF":
    a = _arch.detect_arch(path)
    return BinaryInfo(path=path, sha1=digest, arch=a.name, os="linux", format="elf")

  return _identify_with_lief(path, digest)


def _identify_with_lief(path: str, digest: str) -> BinaryInfo:
  """Classify a non-ELF binary (PE / Mach-O) with LIEF."""
  import lief

  parsed = lief.parse(path)
  if parsed is None:
    raise ValueError("unrecognised binary format: %s" % path)

  fmt = parsed.format.name  # type: ignore[union-attr]  # "PE" | "MACHO" | "ELF" | ...

  if fmt == "PE":
    machine = parsed.header.machine.name  # type: ignore[union-attr]
    arch_name = _PE_MACHINE_TO_ARCH.get(machine)
    if arch_name is None:
      raise ValueError("unsupported PE machine %s in %s" % (machine, path))
    return BinaryInfo(path=path, sha1=digest, arch=arch_name, os="windows", format="pe")

  if fmt == "MACHO":
    binary = parsed.at(0) if hasattr(parsed, "at") else parsed  # a FatBinary holds slices
    cpu = str(getattr(binary.header, "cpu_type", "")).rsplit(".", 1)[-1]
    arch_name = _MACHO_CPU_TO_ARCH.get(cpu)
    if arch_name is None:
      raise ValueError("unsupported Mach-O cpu type %s in %s" % (cpu, path))
    return BinaryInfo(path=path, sha1=digest, arch=arch_name, os="macos", format="macho")

  raise ValueError("unsupported binary format %s: %s" % (fmt, path))
