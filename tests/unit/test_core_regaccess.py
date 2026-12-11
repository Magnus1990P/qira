"""Unit tests for qira.core.regaccess (capstone-derived R records + _asm fill).

Build a tiny real trace on disk -- a change log plus a ``_base`` that maps a buffer of x86_64
machine code -- and check that ``annotate_reads`` inserts the right ``R`` records, keeps each
clnum's records contiguous, fills ``_asm``, and is repeatable.
"""

import struct

import pytest

from qira.core import arch, log, regaccess, threads

pytestmark = pytest.mark.unit

V, W, START = log.IS_VALID, log.IS_WRITE, log.IS_START
RS = 8  # x86_64 register size
X = arch.X86_64


def _idx(name: str) -> int:
  i = X.register_index(name)
  assert i is not None
  return i


# machine code we map at vaddr 0x1000, one instruction per pc:
#   0x1000: 48 89 e5           mov rbp, rsp         reads rsp
#   0x1003: 50                 push rax             reads rsp, rax
#   0x1004: 48 01 d8           add rax, rbx         reads rax, rbx
#   0x1007: 74 05              je 0x100e            reads eflags(rflags)
CODE = (
  bytes.fromhex("4889e5") + bytes.fromhex("50") + bytes.fromhex("4801d8") + bytes.fromhex("7405")
)
PCS = [0x1000, 0x1003, 0x1004, 0x1007]
EXPECTED_READS = {
  0x1000: {"RSP"},
  0x1003: {"RSP", "RAX"},
  0x1004: {"RAX", "RBX"},
  0x1007: {"EFLAGS"},
}


@pytest.fixture
def trace(tmp_path):
  """A minimal x86_64 trace: I records for CODE, a couple of W records, and a _base map."""
  code_path = tmp_path / "code.bin"
  code_path.write_bytes(CODE)
  (tmp_path / "0_base").write_text("1000-%x 0 %s\n" % (0x1000 + len(CODE), code_path))

  changes: list[log.Change] = []
  # seed a known RSP value at clnum 0 so the R record can carry it
  changes.append((_idx("RSP") * RS, 0x7FFF0000, 0, V | W | 64))
  for n, pc in enumerate(PCS, start=1):
    changes.append((pc, 1, n, V | START))  # the I record
    changes.append((_idx("RIP") * RS, pc, n, V | W | 64))  # rip = pc[n]
  log.write_log(str(tmp_path / "0"), changes)
  return tmp_path


def _records(path):
  with open(path, "rb") as f:
    return log.read_log(f)


def test_inserts_expected_read_records(trace):
  added = regaccess.annotate_reads(str(trace), 0, X)
  assert added == sum(len(v) for v in EXPECTED_READS.values())

  recs = _records(trace / "0")
  by_clnum: dict[int, set[str]] = {}
  for addr, _data, clnum, flags in recs:
    if log.flag_to_type(flags) == "R":
      by_clnum.setdefault(clnum, set()).add(X.register_names[addr // RS])
  got = {PCS[c - 1]: names for c, names in by_clnum.items()}
  assert got == EXPECTED_READS


def test_read_record_carries_register_value(trace):
  regaccess.annotate_reads(str(trace), 0, X)
  recs = _records(trace / "0")
  # the RSP read by the first instruction (clnum 1) should carry the seeded RSP value
  rsp_reads = [
    data
    for addr, data, clnum, flags in recs
    if log.flag_to_type(flags) == "R" and addr == _idx("RSP") * RS and clnum == 1
  ]
  assert rsp_reads == [0x7FFF0000]


def test_records_stay_contiguous_per_clnum(trace):
  regaccess.annotate_reads(str(trace), 0, X)
  recs = _records(trace / "0")
  # every clnum's records must form one unbroken run (FetchChangesByClnum relies on it)
  seen: set[int] = set()
  last = None
  for _addr, _data, clnum, _flags in recs:
    if clnum != last:
      assert clnum not in seen, "clnum %d is not contiguous" % clnum
      seen.add(clnum)
      last = clnum


def test_rip_is_not_emitted_as_a_read(trace):
  regaccess.annotate_reads(str(trace), 0, X)
  recs = _records(trace / "0")
  rip_off = _idx("RIP") * RS
  assert not any(log.flag_to_type(f) == "R" and a == rip_off for a, _d, _c, f in recs)


def test_idempotent(trace):
  first = regaccess.annotate_reads(str(trace), 0, X)
  n1 = sum(1 for *_x, f in _records(trace / "0") if log.flag_to_type(f) == "R")
  second = regaccess.annotate_reads(str(trace), 0, X)
  n2 = sum(1 for *_x, f in _records(trace / "0") if log.flag_to_type(f) == "R")
  assert first == second == n1 == n2  # re-running drops and recomputes, no duplicates


def test_header_entry_count_updated(trace):
  before = _records(trace / "0")
  added = regaccess.annotate_reads(str(trace), 0, X)
  with open(trace / "0", "rb") as f:
    count = struct.unpack("I", f.read(4))[0]
  # header count includes the header record itself
  assert count == len(before) + added + 1


def test_fills_empty_asm(trace):
  (trace / "0_asm").write_text("")  # plugin left it empty (no qemu disassembler)
  regaccess.annotate_reads(str(trace), 0, X)
  asm = (trace / "0_asm").read_text()
  assert "mov rbp, rsp" in asm
  # the reader (qira_program.read_asm_file) splits x86 lines on "<pc>:  <text>"
  first = asm.splitlines()[0]
  assert first.startswith("1000:") and first.split(":")[1].strip() == "mov rbp, rsp"


def test_does_not_clobber_populated_asm(trace):
  (trace / "0_asm").write_text("1000:  real qemu disasm\n")
  regaccess.annotate_reads(str(trace), 0, X)
  assert (trace / "0_asm").read_text() == "1000:  real qemu disasm\n"


def test_subreg_mapping_folds_to_full_register():
  # the alias map is arch-driven now (core/arch.py). eax/ax/al all read RAX; rflags -> EFLAGS.
  m = arch.X86_64.capstone_alias_map
  assert m["eax"] == "rax"
  assert m["al"] == "rax"
  assert m["r9d"] == "r9"
  assert m["rflags"] == "eflags"
  # the pc is skipped, not aliased; a wide vector reg maps to nothing
  assert "rip" in arch.X86_64.read_skip
  assert "xmm0" not in m


def test_alias_map_is_arch_specific():
  # aarch64 folds the 32-bit w-views onto x-registers; arm folds sb/sl/fp but not "ip" (R12)
  assert arch.AARCH64.capstone_alias_map["w0"] == "x0"
  assert arch.ARM.capstone_alias_map["sl"] == "R10"
  assert "ip" not in arch.ARM.capstone_alias_map  # ip is R12, not skipped
  # arches without capstone regs_access have no aliases (no R records anyway)
  assert arch.MIPS.capstone_alias_map == {}


def test_reads_use_the_running_threads_registers(tmp_path):
  """Task 16: each thread has its own running register state (from ``_tidmap``)."""
  code_path = tmp_path / "code.bin"
  code_path.write_bytes(CODE)
  (tmp_path / "0_base").write_text("1000-%x 0 %s\n" % (0x1000 + len(CODE), code_path))
  rsp = _idx("RSP") * RS
  changes: list[log.Change] = [
    (rsp, 0xAAAA, 0, V | W | 64),  # thread A's registers at start-up
    (0x1000, 3, 1, V | START),  # A: mov rbp, rsp (reads rsp)
    (rsp, 0xBBBB, 2, V | W | 64),  # B's initial registers, before its first I record
    (0x1003, 1, 2, V | START),  # B: push rax (reads rsp)
    (0x1000, 3, 3, V | START),  # A again: reads A's rsp, not B's
  ]
  log.write_log(str(tmp_path / "0"), changes)
  threads.write_tidmap(str(tmp_path / "0_tidmap"), [(0, 1), (2, 2), (3, 1)])
  regaccess.annotate_reads(str(tmp_path), 0, X)
  reads = {
    clnum: data
    for addr, data, clnum, flags in _records(tmp_path / "0")
    if log.flag_to_type(flags) == "R" and addr == rsp
  }
  assert reads == {1: 0xAAAA, 2: 0xBBBB, 3: 0xAAAA}
