"""Unit tests for qira.core.binary (format / arch / OS identification)."""

import os

import pytest
from conftest import LOOP, REPO

from qira.core import binary

pytestmark = pytest.mark.unit

WINDOWS = os.path.join(REPO, "tests_manual", "windows")
FIB32 = os.path.join(WINDOWS, "fibonacci32.exe")
FIB64 = os.path.join(WINDOWS, "fibonacci64.exe")


def test_identify_elf_x86_64():
  b = binary.identify(LOOP)
  assert b.format == "elf"
  assert b.os == "linux"
  assert b.arch == "x86_64"
  assert b.path == LOOP
  assert b.sha1 == binary.sha1_file(LOOP)
  assert len(b.sha1) == 40


@pytest.mark.skipif(not os.path.exists(FIB32), reason="PE fixture not present")
def test_identify_pe_32bit():
  b = binary.identify(FIB32)
  assert (b.format, b.os, b.arch) == ("pe", "windows", "i386")


@pytest.mark.skipif(not os.path.exists(FIB64), reason="PE fixture not present")
def test_identify_pe_64bit():
  b = binary.identify(FIB64)
  assert (b.format, b.os, b.arch) == ("pe", "windows", "x86_64")


def test_identify_rejects_non_binary(tmp_path):
  junk = tmp_path / "notes.txt"
  junk.write_text("this is not an executable\n")
  with pytest.raises(ValueError):
    binary.identify(str(junk))


def test_sha1_file_matches_hashlib(tmp_path):
  import hashlib

  p = tmp_path / "blob"
  p.write_bytes(b"qira" * 1000)
  assert binary.sha1_file(str(p)) == hashlib.sha1(b"qira" * 1000).hexdigest()
