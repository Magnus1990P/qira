"""Tie a binary to its traces: identity, static view, and the trace store -- no threads.

Ports ``qira_program.Program`` to the core. Unlike the legacy class it starts no threads in the
constructor (static analysis is run explicitly via :meth:`analyze`), creates no global
``/tmp/qira_binary`` symlink, and keeps no ad-hoc ``tregs`` tuple -- architecture is the one
:class:`~qira.core.arch.Arch`. It drives the QEMU plugin backend to record traces and opens them
back through :class:`~qira.core.trace.Trace`.
"""

from __future__ import annotations

from qira.config import QiraConfig
from qira.core import arch as _arch
from qira.core import binary as _binary
from qira.core.arch import Arch
from qira.core.models import BinaryInfo
from qira.core.static.store import Static
from qira.core.trace import Trace, TraceStore


class Program:
  """A binary and the traces recorded from it."""

  def __init__(self, binary_path: str, config: QiraConfig | None = None, debug: int = 0):
    self.config = config or QiraConfig.from_env()
    self.binary: BinaryInfo = _binary.identify(binary_path)
    self.arch: Arch = _arch.by_name(self.binary.arch)
    self.static = Static(binary_path, debug=debug, cache_dir=self.config.static_cache_dir)
    self.store = TraceStore(self.config.trace_file_base)

  @property
  def path(self) -> str:
    """The binary's path."""
    return self.binary.path

  def analyze(self) -> None:
    """Run static function/block analysis (explicit; the legacy constructor did this on a thread)."""
    self.static.process()

  def open_trace(self, run_id: int = 0, wait: bool = True) -> Trace:
    """Open an already-recorded trace ``run_id`` from this program's trace store."""
    return Trace.open(self.store, run_id, self.static, self.arch, wait=wait)

  def trace(self, args: list[str] | None = None, wait: bool = True) -> Trace:
    """Record a new trace of the binary with the QEMU plugin backend and open it."""
    from qira.core.tracers.qemu_plugin import QemuPluginBackend

    result = QemuPluginBackend(self.config).trace(self.binary.path, list(args or []))
    return self.open_trace(result.run_id, wait=wait)

  def runs(self) -> list[int]:
    """The ids of the traces in this program's trace store, sorted."""
    return self.store.runs()
