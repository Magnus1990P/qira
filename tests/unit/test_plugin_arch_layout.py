"""The generated plugin headers stay in step with core/arch.py and the musl syscall tables.

These guard the single-source-of-truth design (Task 12): the C the plugin compiles is generated
from ``qira.core.arch`` and musl's syscall numbers, never hand-edited.
"""

import importlib.util
import os

import pytest

from qira.core import arch

pytestmark = pytest.mark.unit

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "tools")


def _load(name):
  path = os.path.join(TOOLS, name)
  spec = importlib.util.spec_from_file_location(name[:-3], path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def test_arch_layout_header_matches_arch_py():
  gen = _load("gen_plugin_arch.py")
  want = gen.render()
  with open(gen.HEADER_PATH) as f:
    assert f.read() == want, "arch_layout.h is stale; run: python tools/gen_plugin_arch.py"


def test_arch_layout_covers_every_arch():
  gen = _load("gen_plugin_arch.py")
  text = gen.render()
  for a in arch.ALL_ARCHES:
    assert ('"%s"' % a.qemu_target) in text


PLUGIN_DIR = os.path.join(os.path.dirname(TOOLS), "tracers", "qemu-plugin")


def test_syscall_tables_header_present():
  # the committed syscall headers exist (regenerating needs the `cross` group / ziglang, so we
  # do not run the generator here; test_syscall_numbers checks a few values from the headers).
  for name in ("syscalls.h", "syscalls_x86_64.h", "syscalls_arm.h", "syscalls_mips.h"):
    assert os.path.exists(os.path.join(PLUGIN_DIR, name))


def _syscall_number(arch_suffix, name):
  """Find [N] = "name" in the committed syscalls_<arch>.h."""
  import re

  text = open(os.path.join(PLUGIN_DIR, "syscalls_%s.h" % arch_suffix)).read()
  m = re.search(r"\[(\d+)\]\s*=\s*\"%s\"" % re.escape(name), text)
  return int(m.group(1)) if m else None


def test_syscall_numbers_match_the_kernel_abi():
  # a few well-known numbers, as a guard that the per-arch tables are wired to the right files
  assert _syscall_number("x86_64", "read") == 0
  assert _syscall_number("x86_64", "write") == 1
  assert _syscall_number("i386", "openat") == 295
  assert _syscall_number("arm", "openat") == 322
  assert _syscall_number("aarch64", "openat") == 56  # generic (also riscv64)
  assert _syscall_number("riscv64", "openat") == 56
  assert _syscall_number("mips", "write") == 4004  # o32: +4000
  assert _syscall_number("ppc", "write") == 4
