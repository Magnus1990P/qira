"""The QEMU TCG plugin tracer backend.

Wraps the existing ``libqira.so`` loaded into an upstream ``qemu-<arch>`` (built in Task 5),
reproducing the command the legacy ``qira_program.plugin_command`` builds, and writes the
``<id>.meta.json`` sidecar after the run. Task 12 made the plugin data-driven, so every
architecture in :data:`qira.core.arch.ARCHES` with a layout is supported (i386, x86_64, arm,
aarch64, mips/mipsel, ppc, riscv64); a binary whose arch has no layout raises
:class:`NotImplementedError`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess

from qira.config import QiraConfig
from qira.core import arch as _arch
from qira.core import regaccess
from qira.core.tracers.base import TraceResult, TracerBackend
from qira.core.models import TraceMeta


def _sha1(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _qemu_version(qemu_bin: str) -> str | None:
    try:
        out = subprocess.run(
            [qemu_bin, "--version"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"version ([0-9][0-9.]*)", out)
    return m.group(1) if m else None


class QemuPluginBackend(TracerBackend):
    """Trace a binary by running it under ``qemu-<arch> -plugin libqira.so``."""

    name = "qemu-plugin"

    def __init__(self, config: QiraConfig):
        self.config = config

    # ---- helpers -------------------------------------------------------
    def _log_dir(self) -> str:
        return self.config.trace_file_base.rstrip("/") or "/"

    def _find_qemu(self, qemu_target: str) -> str:
        """The upstream ``qemu-<target>``: in ``TRACER_DIR/qemu/`` (an install) or on PATH."""
        cand = os.path.join(self.config.tracer_dir, "qemu", "qemu-" + qemu_target)
        if os.path.exists(cand):
            return cand
        found = shutil.which("qemu-" + qemu_target)
        if found is None:
            raise FileNotFoundError(
                "qemu-%s not found (enter the devenv shell or install the tracer)" % qemu_target
            )
        return found

    def next_run_id(self) -> int:
        """The next numbered trace id in the trace dir (highest numeric filename + 1)."""
        best = -1
        try:
            for fn in os.listdir(self._log_dir()):
                if "_" not in fn and "." not in fn:
                    try:
                        best = max(best, int(fn))
                    except ValueError:
                        pass
        except OSError:
            pass
        return best + 1

    def resolve_arch(self, binary: str) -> _arch.Arch:
        a = _arch.detect_arch(binary)
        if not a.plugin_register_names:
            raise NotImplementedError(
                "no plugin register layout for %s (add one to core/arch.py)" % a.name
            )
        return a

    # ---- interface -----------------------------------------------------
    def build_command(self, binary: str, args: list[str], run_id: int) -> list[str]:
        arch = self.resolve_arch(binary)
        qemu_bin = self._find_qemu(arch.qemu_target)
        spec = "%s,dir=%s,run=%d,asm=%s" % (
            self.config.qemu_plugin,
            self._log_dir(),
            run_id,
            self.config.asm_file,
        )
        if self.config.trace_libraries:
            spec += ",tracelibs=on"
        return [qemu_bin, "-plugin", spec, binary, *args]

    def trace(self, binary: str, args: list[str] | None = None) -> TraceResult:
        args = list(args or [])
        binary = os.path.realpath(binary)
        arch = self.resolve_arch(binary)
        qemu_bin = self._find_qemu(arch.qemu_target)

        log_dir = self._log_dir()
        os.makedirs(log_dir, exist_ok=True)
        asm_dir = os.path.dirname(self.config.asm_file)
        if asm_dir:
            os.makedirs(asm_dir, exist_ok=True)

        run_id = self.next_run_id()
        cmd = self.build_command(binary, args, run_id)
        # the traced binary may exit non-zero by design; the trace is what matters, and the
        # plugin's atexit handler finalises the log header when the process exits.
        subprocess.run(cmd, check=False)

        # the plugin records register writes but cannot observe reads; derive the R records
        # from capstone and fold them into the log (see qira.core.regaccess).
        try:
            regaccess.annotate_reads(log_dir, run_id, arch)
        except (OSError, ValueError):
            pass  # a readable trace without R records beats no trace

        meta = TraceMeta(
            tracer=self.name,
            arch=arch.name,
            register_names=list(arch.register_names),
            register_size=arch.register_size,
            big_endian=arch.big_endian,
            binary_path=binary,
            binary_sha1=_sha1(binary),
            qemu_version=_qemu_version(qemu_bin),
        )
        meta.save(os.path.join(log_dir, "%d.meta.json" % run_id))
        return TraceResult(trace_dir=log_dir, run_id=run_id, meta=meta)
