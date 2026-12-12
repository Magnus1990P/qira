"""Functional tests for ``./qira run`` on the new stack (Task 28), as subprocesses.

* ``./qira run tests/fixtures/bin/x86_64/loop`` traces run 0 with the terminal's stdio and serves
  it: ``/api/v1/traces`` lists it, the UI page loads, the program's output is on the terminal;
* ``./qira run --server`` on ``interact``: each socket connection is its own run and trace;
* SIGINT (Ctrl-C) stops it cleanly.

Ports are free ephemeral ones (rule 6/9: one pytest process holds server and client).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import time
import urllib.request

import pytest
from conftest import FIXTURES, REPO

from qira.config import Settings

QIRA = os.path.join(REPO, "qira")
LOOP = os.path.join(FIXTURES, "bin", "x86_64", "loop")
INTERACT = os.path.join(FIXTURES, "bin", "x86_64", "interact")
_plugin = Settings(_env_file=None).plugin

pytestmark = [
  pytest.mark.functional,
  pytest.mark.skipif(
    not os.path.exists(_plugin) or shutil.which("qemu-x86_64") is None,
    reason="needs libqira.so and qemu-x86_64 (devenv shell)",
  ),
]


def _free_port():
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


def _get(port, path):
  with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=5) as r:
    return r.status, r.read()


class Qira:
  """``./qira run …`` in the background, its output in a file."""

  def __init__(self, tmp_path, *args):
    self.log = tmp_path / "qira.log"
    env = dict(os.environ, QIRA_ASM_FILE=str(tmp_path / "asm"), QIRA_CACHE_DIR=str(tmp_path / "c"))
    self.proc = subprocess.Popen(
      [QIRA, "--env-file", "", "run", "--trace-dir", str(tmp_path / "t"), *args],
      stdin=subprocess.DEVNULL,
      stdout=open(self.log, "w"),
      stderr=subprocess.STDOUT,
      env=env,
      cwd=REPO,
    )

  def output(self):
    return self.log.read_text()

  def wait_for(self, text, timeout=60):
    end = time.time() + timeout
    while text not in self.output():
      assert self.proc.poll() is None, self.output()
      assert time.time() < end, "no %r in:\n%s" % (text, self.output())
      time.sleep(0.1)

  def stop(self):
    if self.proc.poll() is None:
      self.proc.send_signal(signal.SIGINT)
    return self.proc.wait(20)


def test_qira_run_traces_and_serves_run_0(tmp_path):
  port = _free_port()
  q = Qira(tmp_path, "--host", "127.0.0.1", "--port", str(port), LOOP)
  try:
    q.wait_for("run 0 exited")
    status, body = _get(port, "/api/v1/traces")
    (t,) = json.loads(body)
    assert status == 200 and t["fork"] == 0 and t["finished"] and t["maxclnum"] > 100
    status, page = _get(port, "/")
    assert status == 200 and b"socket.io" in page
    assert "the UI stays up" in q.output()
  finally:
    code = q.stop()
  assert code == 0 and "QIRA stopped" in q.output()
  out = q.output()
  between = out[out.index("run 0: tracing") : out.index("run 0 exited")]
  assert "\n5" in between  # loop writes '5' (sum 0..9 mod 10) to the terminal's stdout


def test_qira_run_server_traces_each_connection(tmp_path):
  port, socat = _free_port(), _free_port()
  q = Qira(
    tmp_path, "--server", "--host", "127.0.0.1", "--port", str(port), "--socat-port", str(socat),
    INTERACT,
  )  # fmt: skip
  try:
    q.wait_for("for each connection")
    outs = []
    for name, num in (("alice", 7), ("bob", 42)):
      with socket.create_connection(("127.0.0.1", socat), timeout=30) as s:
        s.sendall(b"%s\n%d\nquit\n" % (name.encode(), num))
        s.shutdown(socket.SHUT_WR)
        out = b""
        while chunk := s.recv(4096):
          out += chunk
      outs.append(out)
    assert outs[0].endswith(b"wrong\nname? bye\n") and b"secret: qira-42" in outs[1]
    end = time.time() + 30
    while True:
      traces = json.loads(_get(port, "/api/v1/traces")[1])
      if len(traces) == 2 and all(t["finished"] for t in traces):
        break
      assert time.time() < end, traces
      time.sleep(0.2)
    assert sorted(t["fork"] for t in traces) == [0, 1]
    assert "run 0: trace from 127.0.0.1" in q.output() and "run 1: trace" in q.output()
  finally:
    assert q.stop() == 0


def test_qira_without_a_command_is_run(tmp_path):
  port = _free_port()
  q = subprocess.run(
    [QIRA, "--env-file", "", "--port", str(port), "--trace-dir", str(tmp_path), "--no-run",
     "--help"],
    capture_output=True, text=True, timeout=60, cwd=REPO,
  )  # fmt: skip
  assert q.returncode == 0 and "Usage: qira run" in q.stdout
