"""Unit tests for qira.core.arch (frozen descriptors; unified arch knowledge)."""

import dataclasses

import pytest
from conftest import LOOP

from qira.core import arch

pytestmark = pytest.mark.unit


def test_detect_loop_is_x86_64():
  assert arch.detect_arch(LOOP) is arch.X86_64


def test_by_name_and_aliases():
  assert arch.by_name("x86_64") is arch.X86_64
  assert arch.by_name("x86-64") is arch.X86_64  # legacy hyphenated spelling
  assert arch.by_name("i386") is arch.I386
  with pytest.raises(KeyError):
    arch.by_name("nope")


def test_register_counts_match_legacy():
  # same counts the legacy arch.py / qiradb use
  assert arch.X86_64.register_count == 30  # 17 GPRs+rip, eflags, 4 pads, 6 segs, fs/gs base
  assert arch.I386.register_count == 9
  assert arch.ARM.register_count == 16
  assert arch.AARCH64.register_count == 41  # 8 pads + x0..x31 + pc
  assert arch.X86_64.register_index("RIP") == 16
  assert arch.X86_64.register_index("RSP") == 4


def test_mips_and_mipsel_are_distinct_instances():
  assert arch.MIPS is not arch.MIPSEL
  assert arch.MIPS.register_names == arch.MIPSEL.register_names
  assert arch.MIPS.big_endian and not arch.MIPSEL.big_endian
  assert arch.MIPS.qemu_target == "mips" and arch.MIPSEL.qemu_target == "mipsel"
  # both share the ELF e_machine, resolved by endianness
  assert arch.BY_E_MACHINE[(arch.EM_MIPS, True)] is arch.MIPS
  assert arch.BY_E_MACHINE[(arch.EM_MIPS, False)] is arch.MIPSEL


def test_descriptors_are_frozen():
  with pytest.raises(dataclasses.FrozenInstanceError):
    arch.ARM.big_endian = True  # no runtime mutation (replaces arch.ARMREGS[2]=True)


def test_capstone_mode_present():
  import capstone

  assert arch.X86_64.capstone_arch == capstone.CS_ARCH_X86
  assert arch.X86_64.capstone_mode == capstone.CS_MODE_64
  assert arch.MIPS.capstone_mode & capstone.CS_MODE_BIG_ENDIAN


def test_detect_non_elf_raises(tmp_path):
  p = tmp_path / "x"
  p.write_bytes(b"MZ not an elf")
  with pytest.raises(ValueError):
    arch.detect_arch(str(p))
