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
  # same counts the legacy arch.py / qiradb use, plus the Task 12 status-register slots
  assert arch.X86_64.register_count == 30  # 17 GPRs+rip, eflags, 4 pads, 6 segs, fs/gs base
  assert arch.I386.register_count == 9  # unchanged: keeps the committed i386 golden identical
  assert arch.ARM.register_count == 17  # R0..R11, IP, SP, LR, PC, + CPSR (Task 12)
  assert arch.AARCH64.register_count == 42  # 8 pads + x0..x31 + pc + CPSR (Task 12)
  assert arch.X86_64.register_index("RIP") == 16
  assert arch.X86_64.register_index("RSP") == 4


def test_pc_and_sp_indices():
  # the pc slot is written from the instruction address, never read via the plugin API
  for a in arch.ALL_ARCHES:
    assert a.register_names[a.pc_index] is not None
    assert a.plugin_register_names[a.pc_index] is None
    if a.sp_index is not None:
      assert a.register_names[a.sp_index] is not None
  assert arch.ARM.pc_index == 15 and arch.ARM.sp_index == 13
  assert arch.AARCH64.pc_index == 40 and arch.AARCH64.sp_index == 39
  assert arch.PPC.pc_index == 74 and arch.PPC.sp_index == 1
  assert arch.RISCV64.register_index("sp") == 2


def test_plugin_register_names_align():
  for a in arch.ALL_ARCHES:
    assert len(a.plugin_register_names) == a.register_count
  # mips exposes no registers through the plugin API
  assert set(arch.MIPS.plugin_register_names) == {None}
  assert set(arch.MIPSEL.plugin_register_names) == {None}
  # gdb names the arm R12 slot "r12" (not "ip"), and x86_64 slot 16 is the pc (not read)
  assert arch.ARM.plugin_register_names[arch.ARM.register_index("IP")] == "r12"
  assert arch.X86_64.plugin_register_names[16] is None


def test_mismatched_plugin_names_rejected():
  with pytest.raises(ValueError):
    dataclasses.replace(arch.I386, plugin_register_names=("eax",))


def test_riscv64_detect_and_aliases():
  assert arch.by_name("riscv64") is arch.RISCV64
  assert arch.by_name("rv64") is arch.RISCV64
  assert arch.BY_E_MACHINE[(arch.EM_RISCV, False)] is arch.RISCV64


def test_read_skip_is_pc_only_not_arm_ip():
  # the x86 "ip"/R12 confusion: arm's IP (R12) must not be in read_skip
  assert "ip" not in arch.ARM.read_skip
  assert arch.ARM.read_skip == ("pc",)
  assert arch.X86_64.read_skip == ("rip",)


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
