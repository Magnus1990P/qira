"""Unit tests for qira.core.tracers.guest_env: a traced program gets only the system's
variables, never the caller's secrets (they would end up in meta.json and the _env dump)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from qira.core.tracers.guest_env import SYSTEM_VARS, guest_env

pytestmark = pytest.mark.unit

SHELL = {
  "PATH": "/usr/bin",
  "HOME": "/home/u",
  "LANG": "C.UTF-8",
  "LC_TIME": "nb_NO.UTF-8",
  "GITHUB_TOKEN": "ghp_secret",
  "AWS_SECRET_ACCESS_KEY": "aws_secret",
  "SSH_AUTH_SOCK": "/run/agent",
  "PWD": "/somewhere/else",
}


def test_keeps_only_system_variables():
  env = guest_env(SHELL, cwd="/work")
  assert env == {
    "HOME": "/home/u",
    "LANG": "C.UTF-8",
    "LC_TIME": "nb_NO.UTF-8",
    "PATH": "/usr/bin",
    "PWD": "/work",
  }


def test_passthrough_and_extra():
  env = guest_env(SHELL, passthrough=["SSH_AUTH_SOCK", "MISSING"], extra={"FOO": "", "PATH": "/x"})
  assert env["SSH_AUTH_SOCK"] == "/run/agent"
  assert "MISSING" not in env
  assert env["FOO"] == "" and env["PATH"] == "/x"  # explicit settings win
  assert "GITHUB_TOKEN" not in env


def test_without_cwd_pwd_is_dropped():
  assert "PWD" not in guest_env(SHELL)


@given(st.dictionaries(st.text("ABCXYZ_", min_size=1, max_size=8), st.text(max_size=5)))
def test_never_keeps_an_unlisted_name(environ):
  env = guest_env(environ)
  assert all(k in SYSTEM_VARS or k.startswith("LC_") for k in env)
  assert list(env) == sorted(env)  # the same inputs give the same initial stack
