"""The web UI in a real browser (headless Firefox via Selenium).

Serves the synthetic trace from conftest.py with the new server (``qira`` with the legacy
launcher's options, ``./qira run`` and ``qira serve``; the Socket.IO adapter of Task 21), and a
live plugin trace with ``qira serve``, and checks that the panes fill in.
This caught the socket.io 4 regression where every client module opened its own
connection, so registers, instructions and memory never rendered.

Skipped when Firefox or geckodriver (on PATH in the devenv shell) is missing.
"""

import os
import shutil
import socket
import subprocess
import sys
import time

import pytest
from conftest import LOOP, REPO, STACK

selenium = pytest.importorskip("selenium")
from selenium import webdriver  # noqa: E402
from selenium.common.exceptions import WebDriverException  # noqa: E402
from selenium.webdriver.common.by import By  # noqa: E402
from selenium.webdriver.firefox.service import Service  # noqa: E402
from selenium.webdriver.support.ui import WebDriverWait  # noqa: E402

pytestmark = [pytest.mark.functional, pytest.mark.ui]

os.environ.setdefault("SE_AVOID_STATS", "true")


def _free_port():
  s = socket.socket()
  s.bind(("127.0.0.1", 0))
  port = s.getsockname()[1]
  s.close()
  return port


def _start(cmd, env, tmp_path, port):
  """Start a server command; yield its URL once the port accepts connections."""
  log = open(tmp_path / "server.log", "w")
  proc = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)
  try:
    end = time.time() + 30
    while True:
      try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        break
      except OSError:
        assert proc.poll() is None, open(tmp_path / "server.log").read()
        assert time.time() < end, "server did not start"
        time.sleep(0.2)
    yield "http://127.0.0.1:%d/" % port
  finally:
    proc.terminate()
    proc.wait(10)


def _serve_cmd(port, trace_dir, binary):
  """``qira serve``: the new server with the Socket.IO adapter (Task 21)."""
  return [
    sys.executable, "-m", "qira.cli", "--env-file", "", "serve",
    "--host", "127.0.0.1", "--port", str(port), "--trace-dir", str(trace_dir), binary,
  ]  # fmt: skip


@pytest.fixture(params=["qira", "run", "serve"])
def server(request, loop_trace, tmp_path):
  """The synthetic trace, served by the new stack three ways (Task 28).

  ``qira``: the legacy launcher's command line, which ``qira`` still accepts (no command means
  ``run``; ``--web-port``/``--no-delete-runs`` are aliases); ``run``: ``./qira run``;
  ``serve``: ``qira serve``.
  """
  port = _free_port()
  env = dict(
    os.environ,
    QIRA_TRACE_DIR=str(loop_trace),
    QIRA_ASM_FILE=str(tmp_path / "qira_asm"),
    QIRA_STATIC_CACHE_DIR=str(tmp_path / "static_cache"),
  )
  if request.param == "qira":
    cmd = [
      sys.executable, "-m", "qira", "--no-run", "--no-delete-runs", "--host", "127.0.0.1",
      "--web-port", str(port), "--socat-port", str(_free_port()), LOOP,
    ]  # fmt: skip
  elif request.param == "run":
    cmd = [
      os.path.join(REPO, "qira"), "--env-file", "", "run", "--no-run", "--keep-runs",
      "--host", "127.0.0.1", "--port", str(port), LOOP,
    ]  # fmt: skip
  else:
    cmd = _serve_cmd(port, loop_trace, LOOP)
  yield from _start(cmd, env, tmp_path, port)


@pytest.fixture
def browser(tmp_path):
  if not shutil.which("firefox"):
    pytest.skip("firefox not installed")
  opts = webdriver.FirefoxOptions()
  opts.add_argument("-headless")
  # Firefox hangs at startup if it cannot write $HOME (e.g. in Claude's sandbox)
  home = tmp_path / "home"
  home.mkdir()
  try:
    driver = webdriver.Firefox(options=opts, service=Service(env=dict(os.environ, HOME=str(home))))
  except WebDriverException as e:
    pytest.skip("no geckodriver: %s" % e.msg)
  driver.set_window_size(1600, 1000)
  yield driver
  driver.quit()


def _text(driver, sel):
  return driver.find_element(By.CSS_SELECTOR, sel).text


def test_ui_panes_fill_in(server, browser):
  browser.get(server)
  wait = WebDriverWait(browser, 20)
  # the client uses a single Socket.IO connection for all modules
  wait.until(lambda d: d.execute_script("return typeof stream !== 'undefined' && stream.connected"))
  browser.execute_script('$("#control_clnum").val("2").trigger("change");')

  wait.until(lambda d: "push" in _text(d, "#idump"))
  idump = _text(browser, "#idump")
  assert "main" in idump and "mov" in idump and "sub" in idump

  wait.until(lambda d: "RSP" in _text(d, "#regviewer"))
  # the UI shows the registers before the selected change: after `mov rbp, rsp`, before `sub rsp, 0x10`
  regs = _text(browser, "#regviewer")
  assert "RSP: %s" % hex(STACK - 8) in regs and "RIP: 0x40053a" in regs

  # select the stack slot written at clnum 0; the hexdump shows the stored bytes
  browser.execute_script('$("#control_daddr").val("%s").trigger("change");' % hex(STACK - 8))
  wait.until(lambda d: "88 77 66 55 44 33 22 11" in _text(d, "#hexdump"))


PLUGIN_LOOP = os.path.join(REPO, "tests", "fixtures", "bin", "x86_64", "loop")


@pytest.fixture
def live_server(tmp_path):
  """A plugin trace of ``loop`` served by ``qira serve``."""
  from qira.config import Settings
  from qira.core.tracers.qemu_plugin import QemuPluginBackend

  settings = Settings(
    _env_file=None, trace_dir=tmp_path / "t", asm_file=tmp_path / "asm", cache_dir=tmp_path / "c"
  )
  if not os.path.exists(settings.plugin) or shutil.which("qemu-x86_64") is None:
    pytest.skip("needs libqira.so and qemu-x86_64 (devenv shell)")
  QemuPluginBackend(settings).trace(PLUGIN_LOOP, [], stdin=subprocess.DEVNULL)
  port = _free_port()
  env = dict(os.environ, QIRA_CACHE_DIR=str(tmp_path / "c"))
  yield from _start(_serve_cmd(port, tmp_path / "t", PLUGIN_LOOP), env, tmp_path, port)


def test_ui_on_a_live_plugin_trace(live_server, browser):
  browser.get(live_server)
  wait = WebDriverWait(browser, 20)
  wait.until(lambda d: d.execute_script("return typeof stream !== 'undefined' && stream.connected"))
  # the UI selects the last clnum of fork 0 on its own; go to a clnum inside main()
  wait.until(lambda d: d.execute_script("return Session.get('max_clnum') !== undefined"))
  browser.execute_script('$("#control_clnum").val("80").trigger("change");')
  wait.until(lambda d: "RIP" in _text(d, "#regviewer") and "0x" in _text(d, "#idump"))
  regs = _text(browser, "#regviewer")
  assert "RSP: 0x" in regs and "FS_BASE" in regs  # the plugin's 30-slot x86_64 layout
  assert len(_text(browser, "#idump").splitlines()) > 5
  wait.until(lambda d: _text(d, "#strace").strip() != "")
  assert "write" in _text(browser, "#strace") or "brk" in _text(browser, "#strace")
