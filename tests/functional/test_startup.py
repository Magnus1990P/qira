"""Import the entry point in a fresh interpreter.

The other tests run inside pytest, which has already loaded modules (e.g. zlib) that
the real `qira` command may load later or not at all. A clean subprocess catches
import-order problems such as Pillow's wheel needing the system libz.so.1, which the
Nix Python of the devenv shell cannot find unless Python's own zlib is loaded first.
"""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.functional


def _fresh(code):
  return subprocess.run(
    [sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60
  )


def test_entry_point_imports_in_a_fresh_interpreter():
  r = _fresh("from qira.cli.main import main; import qira.server; print('ok')")
  assert r.returncode == 0, r.stderr
  assert r.stdout.strip() == "ok"


def test_timeline_picture_in_a_fresh_interpreter():
  # Pillow is imported lazily by the analysis; it must load (libz) on the new path too
  r = _fresh(
    "from qira.core.analysis import vtimeline_picture; "
    "print(vtimeline_picture([0, 1, 1, 0], 0, 4)[:22])"
  )
  assert r.returncode == 0, r.stderr
  assert r.stdout.strip() == "data:image/png;base64,"


def test_qira_help_runs():
  r = _fresh("import sys; sys.argv = ['qira', '--help']; from qira.cli.main import main; main()")
  assert r.returncode == 0, r.stderr
  assert "usage" in r.stdout.lower() and "run" in r.stdout and "serve" in r.stdout


def test_python_m_qira():
  r = subprocess.run(
    [sys.executable, "-I", "-m", "qira", "run", "--help"],
    capture_output=True,
    text=True,
    timeout=60,
  )
  assert r.returncode == 0, r.stderr
  assert "--server" in r.stdout and "--keep-runs" in r.stdout


def test_legacy_launcher_is_still_reachable():
  # only as `python -m qira.legacy.qira`, for comparisons, until Task 6 deletes it
  r = subprocess.run(
    [sys.executable, "-I", "-m", "qira.legacy.qira", "--help"],
    capture_output=True,
    text=True,
    timeout=60,
  )
  assert r.returncode == 0, r.stderr
  assert "--web-port" in r.stdout


def test_legacy_is_under_qira_legacy():
  # qira is a package and the old flat names are gone (issue I6). Checked by path suffix
  # so it holds for an editable checkout (src/qira) and an installed copy (site-packages/qira).
  r = _fresh(
    "import os, qira, qira.legacy.qira_program, importlib.util as u; "
    "print(qira.__file__.endswith(os.path.join('qira', '__init__.py')), "
    "u.find_spec('qira.qira_program') is None)"
  )
  assert r.returncode == 0, r.stderr
  assert r.stdout.split() == ["True", "True"]


def test_the_new_stack_does_not_load_the_legacy_code():
  # Task 28: nothing under src/qira imports qira.legacy; web_dir() only locates web/
  r = _fresh(
    "import sys; from qira.cli.main import cli; from qira.server import create_asgi_app; "
    "from qira.server.legacy_socketio import web_dir; "
    "print((web_dir() / 'index.html').is_file(), any(m.startswith('qira.legacy') for m in sys.modules))"
  )
  assert r.returncode == 0, r.stderr
  assert r.stdout.split() == ["True", "False"]
