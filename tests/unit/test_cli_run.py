"""Unit tests for ``qira run`` and the one ``qira`` command line (Task 28).

``qira run``'s server loop (``_serve``) is replaced by a recorder, so no server starts and no
tracer runs; the RunManager/socat plumbing is checked with the fake backend.
"""

from __future__ import annotations

import asyncio

import click
import pytest
from click.testing import CliRunner
from conftest import LOOP
from fake_runs import FakeBackend

from qira.cli import run as run_mod
from qira.cli.main import QiraGroup, cli
from qira.config import Settings
from qira.core.runs import RunManager
from qira.core.tracers.socat import SocatServer

pytestmark = pytest.mark.unit


@pytest.fixture
def recorded(monkeypatch):
  """Replace the server loop; return what it was called with."""
  seen: dict = {}

  async def fake_serve(settings, binary, args, server, no_run, extra, options):
    seen.update(
      settings=settings, binary=binary, args=args, server=server, no_run=no_run, extra=extra,
      options=options,
    )  # fmt: skip

  monkeypatch.setattr(run_mod, "_serve", fake_serve)
  monkeypatch.setattr(run_mod, "server_running", lambda host, port: False)
  return seen


def invoke(*args):
  return CliRunner().invoke(cli, ["--env-file", "", *args])


def test_options_map_onto_settings(recorded, tmp_path):
  res = invoke(
    "run", "-s", "--gate-trace", "0x400536", "-t", "-S", "--host", "localhost", "--port", "3012",
    "--socat-port", "4010", "--trace-dir", str(tmp_path), "--env", "A=1", LOOP, "-x", "y",
  )  # fmt: skip
  assert res.exit_code == 0, res.output
  st = recorded["settings"]
  assert (st.host, st.port, st.socat_port, st.fork_port) == ("localhost", 3012, 4010, 4011)
  assert st.with_static and st.trace_libraries and st.trace_dir == tmp_path
  assert recorded["server"] and not recorded["no_run"]
  assert recorded["binary"] == LOOP and recorded["args"] == ["-x", "y"]  # options after BINARY
  assert recorded["extra"] == {"A": "1"} and recorded["options"] == {"gate": 0x400536}


def test_legacy_option_names_still_work(recorded, tmp_path):
  res = invoke(
    "run", "--web-port", "3013", "--no-delete-runs", "--tracelibraries", "--trace-dir",
    str(tmp_path), LOOP,
  )  # fmt: skip
  assert res.exit_code == 0, res.output
  assert recorded["settings"].port == 3013 and recorded["settings"].trace_libraries


@pytest.mark.parametrize(
  "argv,expected",
  [
    ([LOOP], ["run", LOOP]),
    ([LOOP, "-v"], ["run", LOOP, "-v"]),
    (["-s", LOOP], ["run", "-s", LOOP]),
    (["--env-file", "x.env", LOOP], ["--env-file", "x.env", "run", LOOP]),
    (["--env-file=x.env", LOOP], ["--env-file=x.env", "run", LOOP]),
    (["trace", LOOP], ["trace", LOOP]),
    (["run", LOOP], ["run", LOOP]),
    (["--help"], ["--help"]),
    (["--version"], ["--version"]),
    ([], []),
  ],
)
def test_no_command_means_run(argv, expected, monkeypatch):
  seen = {}
  monkeypatch.setattr(
    click.Group, "parse_args", lambda self, ctx, args: seen.setdefault("args", args)
  )
  QiraGroup(commands={"run": click.Command("run"), "trace": click.Command("trace")}).parse_args(
    click.Context(click.Command("qira")), list(argv)
  )
  assert seen["args"] == expected


def test_qira_binary_runs_it(recorded, tmp_path):
  # run options before BINARY, the program's arguments after it (even ones that look like options)
  res = invoke("--keep-runs", "--trace-dir", str(tmp_path), LOOP, "--trace-dir-is-an-arg")
  assert res.exit_code == 0, res.output
  assert recorded["binary"] == LOOP and recorded["args"] == ["--trace-dir-is-an-arg"]
  assert recorded["settings"].trace_dir == tmp_path


def test_the_trace_dir_is_emptied_unless_keep_runs(recorded, tmp_path):
  (tmp_path / "0").write_bytes(b"old")
  (tmp_path / "sub").mkdir()
  assert invoke("run", "--keep-runs", "--trace-dir", str(tmp_path), LOOP).exit_code == 0
  assert (tmp_path / "0").exists()
  assert invoke("run", "--no-run", "--trace-dir", str(tmp_path), LOOP).exit_code == 0
  assert (tmp_path / "0").exists() and recorded["no_run"]
  res = invoke("run", "--trace-dir", str(tmp_path), LOOP)
  assert res.exit_code == 0 and "emptied" in res.output
  assert tmp_path.is_dir() and list(tmp_path.iterdir()) == []  # the directory itself is kept


def test_refuses_to_empty_home(recorded, monkeypatch, tmp_path):
  monkeypatch.setenv("HOME", str(tmp_path))
  res = invoke("run", "--trace-dir", str(tmp_path), LOOP)
  assert res.exit_code != 0 and "home directory" in res.output


def test_bad_gate_and_env(recorded, tmp_path):
  assert invoke("run", "--gate-trace", "zz", LOOP).exit_code == 2
  assert invoke("run", "--env", "NOEQUALS", LOOP).exit_code == 2
  assert invoke("run", "--port", "70000", LOOP).exit_code == 2


def test_with_a_server_already_running(monkeypatch, tmp_path):
  monkeypatch.setattr(run_mod, "server_running", lambda host, port: True)
  traced = {}
  monkeypatch.setattr(
    run_mod, "_trace_into_running", lambda st, b, a, e, g: traced.update(binary=b, gate=g)
  )
  res = invoke("run", "--server", LOOP)
  assert res.exit_code == 1 and "already running" in res.output
  res = invoke("run", "--trace-dir", str(tmp_path), "--gate-trace", "16", LOOP)
  assert res.exit_code == 0 and traced == {"binary": LOOP, "gate": 16}


def test_run_manager_can_leave_stdio_to_the_terminal():
  async def main():
    backend = FakeBackend()
    m = RunManager(Settings(_env_file=None), backend)
    await m.start("/bin/fake", ["a"], inherit_stdio=True, gate=0x10)
    await m.start("/bin/fake")
    return backend.options

  inherit, piped = asyncio.run(main())
  assert inherit == {"stdin": None, "stdout": None, "stderr": None, "gate": 0x10}
  assert piped == {}


def test_socat_runs_get_the_run_options():
  async def main():
    backend = FakeBackend()
    m = RunManager(Settings(_env_file=None), backend)
    srv = SocatServer(m, "/bin/fake", ["x"], port=0, host="127.0.0.1", run_options={"gate": 7})
    async with srv:
      _, w = await asyncio.open_connection("127.0.0.1", srv.port)
      while not backend.handles:
        await asyncio.sleep(0.01)
      backend.handles[0].exit(0)
      w.close()
    return backend.options

  assert asyncio.run(main()) == [{"gate": 7}]
