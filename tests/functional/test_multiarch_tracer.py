"""Multi-architecture tracer (Task 12): the plugin traces each arch's loop fixture.

For every arch with a committed ``tests/fixtures/bin/<arch>/loop`` and an available
``qemu-<arch>``, trace it with the plugin and check the trace is coherent:

* the instruction (``I``) records exist and each pc, disassembled from the binary bytes with
  capstone, is a real instruction start whose size matches the recorded one;
* the pc register write at each clnum equals that clnum's ``I`` pc (debugger-consistent);
* the ``write(1, &c, 1)`` syscall is recorded with its name resolved and wrote the byte ``'5'``
  (sum(0..9) % 10), proving the loop executed and was captured correctly.

Skips (with a reason) when a binary or ``qemu-<arch>`` is missing, or the plugin cannot be built.
"""

from __future__ import annotations

import json
import os
import shutil

import capstone
import pytest
from conftest import ARCH_BINS, build_plugin

from qira.config import QiraConfig
from qira.core import arch as _arch
from qira.core import log
from qira.core.regaccess import _ByteReader, _parse_base
from qira.core.tracers.qemu_plugin import QemuPluginBackend

pytestmark = pytest.mark.functional

# the "Done when" set plus the cheap extras; x86_64 is covered by the golden tests too
ARCHES = ["x86_64", "i386", "arm", "aarch64", "mips", "mipsel", "ppc", "riscv64"]


def _trace(arch_name: str, tmp_path) -> tuple[str, int, _arch.Arch]:
  binary = ARCH_BINS[arch_name]
  if not os.path.exists(binary):
    pytest.skip("no fixture binary for %s (run tests/fixtures/src/build.sh)" % arch_name)
  arch = _arch.detect_arch(binary)
  if shutil.which("qemu-" + arch.qemu_target) is None:
    pytest.skip("no qemu-%s (enter the devenv shell)" % arch.qemu_target)
  so = build_plugin()
  if so is None:
    pytest.skip("libqira.so not built (meson setup/compile in tracers/qemu-plugin)")

  config = QiraConfig.from_env(
    {
      "QIRA_TRACE_DIR": str(tmp_path),
      "QIRA_ASM_FILE": str(tmp_path / "asm"),
      "QIRA_QEMU_PLUGIN": so,
    }
  )
  result = QemuPluginBackend(config).trace(binary)
  return result.trace_dir, result.run_id, arch


def _read_log(trace_dir: str, run_id: int):
  with open(os.path.join(trace_dir, str(run_id)), "rb") as f:
    f.read(log.RECORD_SIZE)  # header
    return list(log.read_log(f))


@pytest.mark.parametrize("arch_name", ARCHES)
def test_instruction_sequence(arch_name, tmp_path):
  trace_dir, run_id, arch = _trace(arch_name, tmp_path)
  changes = _read_log(trace_dir, run_id)

  # pc write per clnum, and the I records
  pc_slot = arch.pc_index * arch.register_size
  insns: list[tuple[int, int, int]] = []  # (clnum, pc, size)
  pc_write: dict[int, int] = {}
  for address, data, clnum, flags in changes:
    t = log.flag_to_type(flags)
    if t == "I":
      insns.append((clnum, address, data))
    elif t == "W" and address == pc_slot:
      pc_write[clnum] = data

  assert len(insns) > 15, "expected the loop to produce a run of instructions"

  # the pc register at clnum N is the N-th instruction's pc (what a debugger shows)
  for clnum, pc, _size in insns:
    assert pc_write.get(clnum) == pc, "pc register != I pc at clnum %d (%s)" % (clnum, arch_name)

  # every main-binary I pc is a real instruction start: disassemble the bytes at that pc
  reader = _ByteReader(_parse_base(os.path.join(trace_dir, "%d_base" % run_id)))
  md = capstone.Cs(arch.capstone_arch, arch.capstone_mode)
  checked = matched = 0
  for _clnum, pc, size in insns:
    code = reader.read(pc, 16)
    if not code:
      continue  # library code we did not map; skip
    checked += 1
    try:
      ins = next(md.disasm(code, pc, count=1))
    except StopIteration:
      continue
    if ins.size == size:
      matched += 1
  assert checked > 10, "could not read bytes for enough instructions (%s)" % arch_name
  # capstone and QEMU agree on the instruction boundary for essentially all of them
  assert matched >= checked * 0.95, "capstone disagreed on %d/%d insn sizes (%s)" % (
    checked - matched,
    checked,
    arch_name,
  )


@pytest.mark.parametrize("arch_name", ARCHES)
def test_write_syscall_recorded(arch_name, tmp_path):
  trace_dir, run_id, _arch_ = _trace(arch_name, tmp_path)
  path = os.path.join(trace_dir, "%d_syscalls.jsonl" % run_id)
  writes = []
  with open(path) as f:
    for line in f:
      obj = json.loads(line)
      if obj.get("name") == "write" and obj["args"][0] == 1:
        writes.append(obj)
  assert writes, "no write(1, ...) syscall recorded for %s" % arch_name
  w = writes[-1]
  assert w["ret"] == 1  # wrote one byte successfully
  assert w["args"][2] == 1  # length argument

  # the program stored the byte '5' (sum(0..9) % 10) that it then writes; it appears as an S
  # change at the write buffer's address, proving the loop computed the right value.
  buf = w["args"][1]
  changes = _read_log(trace_dir, run_id)
  stored_at_buf = [
    data & 0xFF
    for address, data, _cl, flags in changes
    if address == buf and (flags & log.IS_MEM) and (flags & log.IS_WRITE)
  ]
  assert 0x35 in stored_at_buf, (
    "the written byte '5' (0x35) was not stored at the write buffer (%s): %r"
    % (
      arch_name,
      stored_at_buf,
    )
  )
