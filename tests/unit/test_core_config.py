"""Unit tests for qira.config.Settings (QIRA_* names, precedence, validation, sources)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from qira import config as qconfig
from qira.config import Settings, env_names, value_sources

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
  """No QIRA_* variables from the caller, and a working dir without a .env."""
  import os

  for name in list(os.environ):
    if name.upper().startswith("QIRA_"):
      monkeypatch.delenv(name)
  monkeypatch.chdir(tmp_path)


# Every name of assumption A3 (and the other names in use before Task 18) still sets its field.
@pytest.mark.parametrize(
  ("var", "field", "value", "expected"),
  [
    ("QIRA_TRACE_DIR", "trace_dir", "/data/logs/", Path("/data/logs")),
    ("QIRA_ASM_FILE", "asm_file", "/data/asm", Path("/data/asm")),
    ("QIRA_STATIC_CACHE_DIR", "cache_dir", "/data/cache", Path("/data/cache")),
    ("QIRA_CACHE_DIR", "cache_dir", "/data/cache2", Path("/data/cache2")),
    ("QIRA_TRACER_DIR", "tracer_dir", "/data/tracers", Path("/data/tracers")),
    ("QIRA_LIBS_DIR", "libs_dir", "/data/libs", Path("/data/libs")),
    ("QIRA_QEMU_PLUGIN", "qemu_plugin", "/data/libqira.so", Path("/data/libqira.so")),
    ("QIRA_TRACE_LIBRARIES", "trace_libraries", "1", True),
    ("QIRA_TRACE_ENV", "trace_env", " FOO, ,BAR ", ("FOO", "BAR")),
    ("QIRA_PORT", "port", "3012", 3012),
    ("QIRA_WEB_PORT", "port", "3013", 3013),
    ("QIRA_SOCAT_PORT", "socat_port", "4010", 4010),
    ("QIRA_HOST", "host", "::1", "::1"),
    ("QIRA_WITH_STATIC", "with_static", "yes", True),
    ("QIRA_CORS_ORIGINS", "cors_origins", "http://a,http://b", ("http://a", "http://b")),
    ("QIRA_LOG_LEVEL", "log_level", "debug", "DEBUG"),
    ("QIRA_MAX_RUNS", "max_runs", "8", 8),
  ],
)
def test_env_names(monkeypatch, var, field, value, expected):
  monkeypatch.setenv(var, value)
  assert getattr(Settings(), field) == expected


def test_defaults():
  s = Settings()
  assert s.trace_dir == Path("/tmp/qira_logs")
  assert s.asm_file == Path("/tmp/qira_asm")
  assert s.cache_dir == Path("/tmp/qira_static_cache")
  assert s.trace_libraries is False and s.with_static is False
  assert s.trace_env == () and s.cors_origins == ()
  assert s.host == "127.0.0.1" == s.bind_host
  assert (s.port, s.socat_port, s.fork_port) == (3002, 4000, 4001)
  assert s.log_level == "INFO" and s.max_runs == 4
  # in a checkout the tracer dir is the repo's tracers/, and the plugin sits under it
  assert s.tracer_dir.name == "tracers"
  assert s.plugin.name == "libqira.so" and "qemu-plugin" in s.plugin.parts


def test_plugin_prefers_the_meson_build(tmp_path):
  built = tmp_path / "qemu-plugin" / "build" / "libqira.so"
  assert Settings(tracer_dir=tmp_path).plugin == tmp_path / "qemu-plugin" / "libqira.so"
  built.parent.mkdir(parents=True)
  built.touch()
  assert Settings(tracer_dir=tmp_path).plugin == built


def test_data_dir_follows_xdg(monkeypatch, tmp_path):
  monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
  assert qconfig._data_dir() == tmp_path / "qira"
  monkeypatch.delenv("XDG_DATA_HOME")
  assert qconfig._data_dir() == Path.home() / ".local" / "share" / "qira"


def test_precedence_option_env_dotenv_default(monkeypatch, tmp_path):
  (tmp_path / ".env").write_text("QIRA_PORT=5000\nQIRA_SOCAT_PORT=5100\nQIRA_MAX_RUNS=7\n")
  monkeypatch.setenv("QIRA_PORT", "6000")
  monkeypatch.setenv("QIRA_SOCAT_PORT", "6100")
  s = Settings(port=7000)
  assert s.port == 7000  # option beats environment and .env
  assert s.socat_port == 6100  # environment beats .env
  assert s.max_runs == 7  # .env beats the default
  assert s.log_level == "INFO"  # default
  assert Settings(_env_file=None).max_runs == 4  # .env can be turned off


def test_dotenv_takes_legacy_names(tmp_path):
  env = tmp_path / "custom.env"
  env.write_text("QIRA_STATIC_CACHE_DIR=/x/cache\nQIRA_TRACE_DIR=/x/logs\nOTHER=ignored\n")
  s = Settings(_env_file=env)
  assert s.cache_dir == Path("/x/cache") and s.trace_dir == Path("/x/logs")


@pytest.mark.parametrize(
  "kwargs",
  [
    {"port": 0},
    {"port": 65536},
    {"port": "http"},
    {"socat_port": 65535},  # its fork port (+1) would be out of range
    {"host": "300.1.1.1"},  # all-digit last label: a bad IPv4 address, not a host name
    {"host": "not a host"},
    {"host": "-dash.example"},
    {"host": "a..b"},
    {"host": "under_score"},
    {"host": "x" * 64},  # a label longer than 63
    {"host": ""},
    {"max_runs": 0},
    {"log_level": "LOUD"},
    {"trace_libraries": "maybe"},
  ],
)
def test_invalid_values_are_rejected(kwargs):
  with pytest.raises(ValidationError):
    Settings(**kwargs)


def test_invalid_env_value_is_rejected(monkeypatch):
  monkeypatch.setenv("QIRA_PORT", "70000")
  with pytest.raises(ValidationError):
    Settings()


def test_home_is_expanded(monkeypatch, tmp_path):
  monkeypatch.setenv("HOME", str(tmp_path))
  assert Settings(trace_dir="~/traces").trace_dir == tmp_path / "traces"


def test_frozen_and_with_overrides(tmp_path):
  s = Settings()
  with pytest.raises(ValidationError):
    s.port = 1  # type: ignore[misc]
  s2 = s.with_overrides(port=3012, tracer_dir=tmp_path)
  assert s2.port == 3012 and s.port == 3002
  assert s2.plugin == tmp_path / "qemu-plugin" / "libqira.so"  # re-derived from the new dir
  with pytest.raises(ValidationError):
    s.with_overrides(port=-1)


def test_env_names_lists_aliases():
  assert env_names("cache_dir") == ("QIRA_CACHE_DIR", "QIRA_STATIC_CACHE_DIR")
  assert env_names("port") == ("QIRA_PORT", "QIRA_WEB_PORT")
  assert env_names("trace_dir") == ("QIRA_TRACE_DIR",)


def test_value_sources(tmp_path):
  env_file = tmp_path / "x.env"
  env_file.write_text("QIRA_STATIC_CACHE_DIR=/c\nQIRA_PORT=1234\n")
  src = value_sources(
    options={"trace_dir": "/t", "asm_file": None},
    env_file=env_file,
    environ={"QIRA_PORT": "5000", "qira_max_runs": "2"},
  )
  assert src["trace_dir"] == "option"
  assert src["asm_file"] == "default"  # a None option was not given
  assert src["port"] == "environment (QIRA_PORT)"  # environment beats .env
  assert src["max_runs"] == "environment (QIRA_MAX_RUNS)"  # case-insensitive, like Settings
  assert src["cache_dir"] == "%s (QIRA_STATIC_CACHE_DIR)" % env_file
  assert value_sources(env_file=None, environ={})["cache_dir"] == "default"
  assert set(src) == set(Settings.model_fields)


@pytest.mark.parametrize(
  ("value", "expected"),
  [
    ("0.0.0.0", "0.0.0.0"),
    ("::", "::"),
    ("::0", "::"),  # addresses are normalised
    ("localhost", "localhost"),
    ("devserver-01", "devserver-01"),
    ("QIRA.Example.org.", "qira.example.org"),  # lower-cased, trailing dot dropped
    ("1host.example", "1host.example"),  # digits are fine in labels, just not as the last one
  ],
)
def test_host_accepts_addresses_and_host_names(monkeypatch, value, expected):
  monkeypatch.setenv("QIRA_HOST", value)
  assert Settings().host == expected == Settings().bind_host
