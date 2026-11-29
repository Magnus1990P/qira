"""Functional test: capture a live plugin trace of loop and diff it against the
legacy reference capture with compare_traces.

Skipped unless an upstream qemu-x86_64, the built plugin, and samples/legacy/0
are all present. Documents, as assertions, the differences Task 2 classifies:
the main-binary instruction sequence is identical. Task 11 added syscall-name
resolution, the _syscalls.jsonl sidecar, library/_env modules and kernel-write
S records; Task 11b added register fidelity -- full W (rip every instruction,
segment selectors) and R records derived from capstone -- so the former "plugin
gap" assertions are inverted here to require those records to be present.
"""

import os
import shutil
import time

import compare_traces as ct
import pytest
from conftest import LEGACY, LOOP
from qira.legacy import qira_config, qira_program

qemu = shutil.which("qemu-x86_64") or (
  (qira_config.TRACER_DIR + "qemu/qemu-x86_64")
  if os.path.exists(qira_config.TRACER_DIR + "qemu/qemu-x86_64")
  else None
)

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(qemu is None, reason="no qemu-x86_64 (enter the devenv shell)"),
  pytest.mark.skipif(
    not os.path.exists(qira_config.QEMU_PLUGIN),
    reason="libqira.so not built (run: meson setup tracers/qemu-plugin/build tracers/qemu-plugin && meson compile -C tracers/qemu-plugin/build)",
  ),
  pytest.mark.skipif(
    not os.path.exists(os.path.join(LEGACY, "0")),
    reason="samples/legacy/0 not present (local only)",
  ),
]


@pytest.fixture
def port_capture(tmp_path, monkeypatch):
  """Capture a plugin trace of loop into tmp_path; return the directory."""
  d = tmp_path / "port"
  d.mkdir()
  monkeypatch.setattr(qira_config, "TRACE_FILE_BASE", str(d) + "/")
  monkeypatch.setattr(qira_config, "ASM_FILE", str(d / "0_asm"))
  p = qira_program.Program(LOOP)
  assert p.use_plugin, "plugin not selected for an x86_64 ELF"
  proc = p.execqira(shouldfork=True)
  proc.wait(timeout=30)
  deadline = time.time() + 10
  while not (d / "0").exists() or (d / "0").stat().st_size < 0x18:
    assert time.time() < deadline, "tracer wrote no log"
    time.sleep(0.05)
  # the R records are derived in the core (the plugin API cannot see register reads); run
  # that post-pass, as qira.core.tracers.qemu_plugin does, so the capture is complete.
  from qira.core import arch, regaccess

  regaccess.annotate_reads(str(d), 0, arch.X86_64)
  return d


def test_main_instruction_sequence_is_identical(port_capture):
  legacy = ct.load_trace(LEGACY, "0")
  port = ct.load_trace(str(port_capture), "0")
  head, lines = ct.cmp_main_insns(legacy, port, 5)
  assert "diffs" not in head, "\n".join(lines)
  assert any("identical" in ln for ln in lines)
  # same number of instruction-start records and same final clnum
  assert legacy.type_counts()["I"] == port.type_counts()["I"] == 149


def test_register_reads_and_writes_present(port_capture):
  """Task 11b: R records (capstone-derived) and full W records are now present.

  Both sides carry R and W, so the Task 2 "B has no R records" note is gone. Values differ by
  ASLR and libc version (Task 2), so only presence/structure is asserted here.
  """
  from qira.legacy import qira_log

  legacy = ct.load_trace(LEGACY, "0")
  port = ct.load_trace(str(port_capture), "0")
  assert port.type_counts()["R"] > 0
  assert port.type_counts()["W"] > 0
  # the cmp header no longer flags a missing record type on either side
  assert "no R records" not in ct.cmp_type_counts(legacy, port)[0]

  with open(port_capture / "0", "rb") as f:
    changes = qira_log.read_log(f)
  # RIP (index 16 -> offset 128) is written on every one of the 149 instructions
  rip_writes = sum(
    1 for a, _d, _c, fl in changes if qira_log.flag_to_type(fl) == "W" and a == 16 * 8
  )
  assert rip_writes == 149
  # the segment selectors / TLS bases (indices 22..29 -> offsets 176..232) are recorded
  seg_writes = {
    a for a, _d, _c, fl in changes if qira_log.flag_to_type(fl) == "W" and 176 <= a <= 232
  }
  assert seg_writes, "no segment/TLS-base W records"


def test_asm_file_is_populated(port_capture):
  """Task 11b: the core pass fills <id>_asm from capstone when the plugin left it empty.

  The nixpkgs qemu-user has no built-in disassembler, so the plugin's _asm is empty; the core
  (qira.core.regaccess) writes it from capstone in the "<pc>:  <text>" form the reader wants.
  """
  asm = (port_capture / "0_asm").read_text(errors="replace").splitlines()
  assert asm, "0_asm is empty"
  pc0, _, text0 = asm[0].partition(":")
  int(pc0, 16)  # first field is a hex pc
  assert text0.strip()  # followed by disassembly text


def test_base_tracks_libraries_and_env(port_capture):
  """Task 11: _base now maps the shared libraries (mmap tracking) and the _env region."""
  port = ct.load_trace(str(port_capture), "0")
  names = [m.name for m in port.modules]
  assert len(port.modules) > 2  # main binary + libraries + _env (was 2: main only)
  assert any("libc" in n for n in names)
  assert port.has_env
  assert any("_env" in n for n in names)


def test_kernel_writes_recorded(port_capture):
  """Task 11: buffers the kernel fills (fstat/getrandom/uname/read) are byte S records.

  A kernel-written buffer is a run of consecutive 1-byte stores at one clnum (e.g. a
  144-byte struct stat); ordinary code does not write 100+ consecutive bytes one at a
  time in a single instruction's clnum, so a long run is the kernel-write signal.
  """
  from collections import defaultdict

  from qira.legacy import qira_log

  with open(port_capture / "0", "rb") as f:
    changes = qira_log.read_log(f)

  byte_stores = defaultdict(set)
  for addr, _data, clnum, flags in changes:
    if qira_log.flag_to_type(flags) == "S" and (flags & qira_log.SIZE_MASK) == 8:
      byte_stores[clnum].add(addr)

  longest_run = 0
  for addrs in byte_stores.values():
    ordered = sorted(addrs)
    run = 1
    for a, b in zip(ordered, ordered[1:], strict=False):
      run = run + 1 if b == a + 1 else 1
      longest_run = max(longest_run, run)
  assert longest_run >= 100  # at least one struct stat / utsname kernel write


def test_syscall_names_are_resolved(port_capture):
  """Task 11: syscalls now carry resolved names and a structured jsonl sidecar."""
  import json

  legacy = ct.load_trace(LEGACY, "0")
  port = ct.load_trace(str(port_capture), "0")
  shead, _ = ct.cmp_syscalls(legacy, port, 5)
  assert "unresolved" not in shead

  strace = (port_capture / "0_strace").read_text(errors="replace")
  assert "brk(" in strace and "syscall_" not in strace  # all of loop's syscalls are named

  jsonl = port_capture / "0_syscalls.jsonl"
  assert jsonl.exists()
  rows = [json.loads(ln) for ln in jsonl.read_text().splitlines() if ln.strip()]
  assert rows and {"clnum", "pid", "nr", "name", "args", "ret"} <= rows[0].keys()
  assert any(r["name"] == "brk" for r in rows)
