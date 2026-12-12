"""The QEMU TCG plugin tracer backend.

Wraps the existing ``libqira.so`` loaded into an upstream ``qemu-<arch>`` (built in Task 5),
reproducing the command the legacy ``qira_program.plugin_command`` builds, and writes the
``<id>.meta.json`` sidecar after the run. Task 12 made the plugin data-driven, so every
architecture in :data:`qira.core.arch.ARCHES` with a layout is supported (i386, x86_64, arm,
aarch64, mips/mipsel, ppc, riscv64); a binary whose arch has no layout raises
:class:`NotImplementedError`.

Fork/replay (Task 15). Every run is made reproducible: QEMU runs under ``setarch -R`` (host
ASLR off, so the guest's mmap/stack layout is the same each time) with a ``-seed`` recorded in
``meta.json``, together with the arguments, environment and working directory. The environment
is the minimal one from :mod:`.guest_env`, never the caller's whole shell environment. :meth:`fork_at`
re-runs the program with all of these and the plugin's ``parent=``/``start_clnum=`` arguments:
up to the fork point the plugin answers syscalls from the parent's ``<id>_replay`` record, then
writes the ``<child>_mods`` edits into registers/memory and the run continues live. A guest
``fork()`` makes a trace of its own; :meth:`trace` and :meth:`fork_at` find those children
afterwards and write their ``meta.json`` too.

Threads (Task 16). The plugin runs each guest thread on its own vCPU and writes ``<id>_tidmap``
and ``<id>_threads.jsonl`` (see [threads][qira.core.threads]), so every trace's ``meta.json`` is
``format_version`` 2. After each run the register reads are derived into the log
(:func:`qira.core.regaccess.annotate_reads`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import shutil
import subprocess
from collections.abc import Coroutine, Mapping
from typing import IO, Any

from qira.config import Settings
from qira.core import arch as _arch
from qira.core import log as _log
from qira.core import regaccess
from qira.core.models import TraceMeta
from qira.core.tracers.base import RunHandle, TraceResult, TracerBackend
from qira.core.tracers.guest_env import guest_env

logger = logging.getLogger(__name__)

#: what a subprocess accepts as stdin: a file object, a descriptor, ``subprocess.DEVNULL``, …
Stdin = IO[bytes] | int | None


def _sha1(path: str) -> str:
    """The SHA-1 hex digest of the file at ``path``."""
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _qemu_version(qemu_bin: str) -> str | None:
    """The version ``qemu_bin --version`` reports, or ``None`` if it cannot be read."""
    try:
        out = subprocess.run(
            [qemu_bin, "--version"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"version ([0-9][0-9.]*)", out)
    return m.group(1) if m else None


class ForkError(ValueError):
    """A fork-at-clnum request that cannot be replayed (bad clnum, missing record, …)."""


class QemuPluginBackend(TracerBackend):
    """Trace a binary by running it under ``qemu-<arch> -plugin libqira.so``."""

    name = "qemu-plugin"

    def __init__(self, config: Settings):
        self.config = config

    # ---- helpers -------------------------------------------------------
    def _log_dir(self) -> str:
        """The trace directory (``Settings.trace_dir``) as a string."""
        return str(self.config.trace_dir)

    def _path(self, run_id: int, suffix: str = "") -> str:
        """The path of trace ``run_id``'s file with ``suffix``."""
        return os.path.join(self._log_dir(), "%d%s" % (run_id, suffix))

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

    @staticmethod
    def _no_aslr_prefix() -> list[str]:
        """``setarch -R`` (util-linux): runs QEMU with host ASLR off, so runs are reproducible."""
        setarch = shutil.which("setarch")
        if setarch is None:
            logger.warning("setarch not found: traces will not be reproducible, fork_at may diverge")
            return []
        return [setarch, "-R"]

    def next_run_id(self) -> int:
        """The next numbered trace id in the trace dir (highest numeric filename + 1)."""
        best = -1
        for rid in self._runs():
            best = max(best, rid)
        return best + 1

    def _runs(self) -> set[int]:
        """The numbered trace ids in the trace directory."""
        out: set[int] = set()
        try:
            for fn in os.listdir(self._log_dir()):
                if "_" not in fn and "." not in fn:
                    try:
                        out.add(int(fn))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def resolve_arch(self, binary: str) -> _arch.Arch:
        """The :class:`~qira.core.arch.Arch` of ``binary``, which the plugin must have a layout for.

        Raises:
            NotImplementedError: The arch has no ``plugin_register_names``.
        """
        a = _arch.detect_arch(binary)
        if not a.plugin_register_names:
            raise NotImplementedError(
                "no plugin register layout for %s (add one to core/arch.py)" % a.name
            )
        return a

    # ---- interface -----------------------------------------------------
    def build_command(
        self,
        binary: str,
        args: list[str],
        run_id: int,
        *,
        seed: int | None = None,
        parent: int | None = None,
        start_clnum: int | None = None,
        gate: int | None = None,
    ) -> list[str]:
        """The tracer argv. ``parent``/``start_clnum`` make it a fork-at-clnum replay.

        ``gate`` makes the plugin trace nothing until that pc runs (``--gate-trace``).
        """
        arch = self.resolve_arch(binary)
        qemu_bin = self._find_qemu(arch.qemu_target)
        spec = "%s,dir=%s,run=%d,asm=%s" % (
            self.config.plugin,
            self._log_dir(),
            run_id,
            self.config.asm_file,
        )
        if self.config.trace_libraries:
            spec += ",tracelibs=on"
        if parent is not None:
            spec += ",parent=%d,start_clnum=%d" % (parent, start_clnum or 0)
        if gate is not None:
            spec += ",gate=0x%x" % gate
        cmd = [*self._no_aslr_prefix(), qemu_bin]
        if seed is not None:
            cmd += ["-seed", str(seed)]
        return [*cmd, "-plugin", spec, binary, *args]

    def trace(
        self,
        binary: str,
        args: list[str] | None = None,
        *,
        stdin: Stdin = None,
        env: Mapping[str, str] | None = None,
        cwd: str | None = None,
        seed: int | None = None,
        env_extra: Mapping[str, str] | None = None,
        gate: int | None = None,
    ) -> TraceResult:
        """Trace ``binary`` to completion (blocking; :meth:`start` is the asyncio form).

        ``cwd`` defaults to this process's, ``seed`` to a random one. ``env`` is used as given;
        without it the program gets :func:`.guest_env.guest_env` of this process's environment
        (system variables, ``QIRA_TRACE_ENV`` names) plus ``env_extra``. All are recorded in
        ``meta.json`` so the trace can be forked (:meth:`fork_at`). The program's stdout and
        stderr are this process's. ``gate``: trace nothing until that pc runs.
        """
        meta = self._trace_meta(
            binary, args, env=env, cwd=cwd, seed=seed, env_extra=env_extra, gate=gate
        )
        return _blocking(self._launch(meta, stdin=stdin, stdout=None, stderr=None))

    async def start(
        self,
        binary: str,
        args: list[str] | None = None,
        *,
        stdin: Stdin = subprocess.PIPE,
        stdout: Stdin = subprocess.PIPE,
        stderr: Stdin = subprocess.STDOUT,
        env: Mapping[str, str] | None = None,
        cwd: str | None = None,
        seed: int | None = None,
        env_extra: Mapping[str, str] | None = None,
        gate: int | None = None,
    ) -> RunHandle:
        """Start tracing ``binary`` and return at once with a :class:`RunHandle`.

        Takes the arguments of :meth:`trace`. By default the program's stdin is a pipe
        (:attr:`RunHandle.stdin`) and its stdout and stderr one pipe (:attr:`RunHandle.stdout`);
        pass ``stdin``/``stdout``/``stderr`` as for :mod:`asyncio.subprocess` to change that.
        ``await handle.wait()`` finishes the trace (``meta.json``, ``R`` records, guest-fork
        children) after the program exits.
        """
        meta = self._trace_meta(
            binary, args, env=env, cwd=cwd, seed=seed, env_extra=env_extra, gate=gate
        )
        return await self._launch(meta, stdin=stdin, stdout=stdout, stderr=stderr)

    def _trace_meta(
        self,
        binary: str,
        args: list[str] | None,
        *,
        env: Mapping[str, str] | None,
        cwd: str | None,
        seed: int | None,
        env_extra: Mapping[str, str] | None,
        gate: int | None = None,
    ) -> TraceMeta:
        """The run description (binary, argv, guest env, cwd, seed) of a new trace."""
        binary = os.path.realpath(binary)
        cwd = os.path.abspath(cwd or os.getcwd())
        if env is None:
            env = guest_env(
                os.environ, passthrough=self.config.trace_env, extra=env_extra, cwd=cwd
            )
        elif env_extra:
            env = {**env, **env_extra}
        return TraceMeta(
            tracer=self.name,
            arch="",
            register_names=[],
            register_size=0,
            big_endian=False,
            binary_path=binary,
            binary_sha1="",
            argv=list(args or []),
            env=dict(env),
            cwd=cwd,
            seed=secrets.randbelow(1 << 31) if seed is None else seed,
            gate=gate,
        )

    def fork_at(  # type: ignore[override]
        self,
        parent_id: int,
        clnum: int,
        *,
        registers: Mapping[str, int] | None = None,
        memory: Mapping[int, bytes] | None = None,
        stdin: Stdin = subprocess.DEVNULL,
    ) -> TraceResult:
        """Fork trace ``parent_id`` at ``clnum`` into a new trace (blocking).

        The program is re-run and replays the parent exactly until ``clnum``; then the
        ``registers`` (by name, e.g. ``{"RAX": 1}``) and ``memory`` (``{address: bytes}``) edits
        are applied and instruction ``clnum`` runs live. ``stdin`` feeds the reads after the fork
        point (the reads before it come from the parent's record). Raises :class:`ForkError` when
        the parent cannot be replayed. :meth:`start_fork` is the asyncio form.
        """
        meta, child_id = self._fork_meta(parent_id, clnum, registers, memory)
        return _blocking(
            self._launch(meta, stdin=stdin, stdout=None, stderr=None, run_id=child_id)
        )

    async def start_fork(
        self,
        parent_id: int,
        clnum: int,
        *,
        registers: Mapping[str, int] | None = None,
        memory: Mapping[int, bytes] | None = None,
        stdin: Stdin = subprocess.PIPE,
        stdout: Stdin = subprocess.PIPE,
        stderr: Stdin = subprocess.STDOUT,
    ) -> RunHandle:
        """Start a fork of ``parent_id`` at ``clnum`` (see :meth:`fork_at`) and return at once.

        Raises :class:`ForkError` before anything runs when the parent cannot be replayed.
        """
        meta, child_id = self._fork_meta(parent_id, clnum, registers, memory)
        return await self._launch(meta, stdin=stdin, stdout=stdout, stderr=stderr, run_id=child_id)

    def _fork_meta(
        self,
        parent_id: int,
        clnum: int,
        registers: Mapping[str, int] | None,
        memory: Mapping[int, bytes] | None,
    ) -> tuple[TraceMeta, int]:
        """Check that ``parent_id`` can be forked at ``clnum``; reserve the child and write its mods.

        Raises:
            ForkError: The parent has no meta/replay record, ``clnum`` is outside it, the binary
                changed, or a register name is unknown.
        """
        meta_path = self._path(parent_id, ".meta.json")
        replay_path = self._path(parent_id, "_replay")
        if not os.path.exists(meta_path):
            raise ForkError("trace %d has no meta.json" % parent_id)
        if not os.path.exists(replay_path):
            raise ForkError("trace %d has no _replay record (re-record it)" % parent_id)
        pmeta = TraceMeta.load(meta_path)
        if pmeta.seed is None or pmeta.env is None:
            raise ForkError("trace %d was recorded without seed/env and cannot be replayed" % parent_id)
        with open(self._path(parent_id), "rb") as f:
            max_clnum = _log.read_header(f).max_clnum
        if not 1 <= clnum <= max_clnum:
            raise ForkError("clnum %d is outside trace %d (1..%d)" % (clnum, parent_id, max_clnum))
        if not os.path.exists(pmeta.binary_path) or _sha1(pmeta.binary_path) != pmeta.binary_sha1:
            raise ForkError("%s changed since trace %d was recorded" % (pmeta.binary_path, parent_id))

        arch = _arch.by_name(pmeta.arch)
        mods = mods_for(arch, clnum, registers or {}, memory or {})  # ForkError before reserving
        child_id = self.reserve_run_id()
        mods_path = self._path(child_id, "_mods")
        if mods:
            _log.write_mods(mods_path, mods)
        elif os.path.exists(mods_path):
            os.unlink(mods_path)
        meta = pmeta.model_copy(update={"parent_id": parent_id, "start_clnum": clnum})
        return meta, child_id

    # ---- running ---------------------------------------------------------
    def reserve_run_id(self) -> int:
        """Claim the next free trace id by creating its (empty) change log with ``O_EXCL``.

        The plugin claims the ids of guest-fork children the same way, so runs started at the
        same time, in this process or another, never write the same trace.
        """
        os.makedirs(self._log_dir(), exist_ok=True)
        rid = self.next_run_id()
        while True:
            try:
                os.close(os.open(self._path(rid), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
                return rid
            except FileExistsError:
                rid += 1

    async def _launch(
        self,
        meta: TraceMeta,
        *,
        stdin: Stdin,
        stdout: Stdin,
        stderr: Stdin,
        run_id: int | None = None,
    ) -> RunHandle:
        """Start the tracer as ``meta`` describes and return a handle that finishes the trace.

        A ``meta.parent_id >= 0`` makes it a fork-at-clnum replay of that trace into ``run_id``.
        """
        binary = meta.binary_path
        arch = self.resolve_arch(binary)
        qemu_bin = self._find_qemu(arch.qemu_target)
        asm_dir = os.path.dirname(self.config.asm_file)
        if asm_dir:
            os.makedirs(asm_dir, exist_ok=True)
        if run_id is None:
            run_id = self.reserve_run_id()
        before = self._runs()
        forking = meta.parent_id >= 0
        cmd = self.build_command(
            binary,
            meta.argv,
            run_id,
            seed=meta.seed,
            parent=meta.parent_id if forking else None,
            start_clnum=meta.start_clnum if forking else None,
            gate=meta.gate,
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=stdin, stdout=stdout, stderr=stderr, env=meta.env, cwd=meta.cwd
            )
        except OSError:
            if os.path.getsize(self._path(run_id)) == 0:
                os.unlink(self._path(run_id))  # give the reserved id back
            raise

        def finish(returncode: int | None) -> TraceResult:
            """Finish this run's trace (called by ``RunHandle.wait``)."""
            return self._complete(meta, run_id, before, arch, qemu_bin, returncode)

        return RunHandle(run_id=run_id, process=proc, finish=finish)

    def _complete(
        self,
        meta: TraceMeta,
        run_id: int,
        before: set[int],
        arch: _arch.Arch,
        qemu_bin: str,
        returncode: int | None,
    ) -> TraceResult:
        """Finish trace ``run_id`` and its guest-fork children after the tracer exited.

        Fills in the arch, layout, SHA-1, QEMU version and format 2 before saving ``meta.json``.
        The traced binary may exit non-zero by design; the trace is what matters, and the
        plugin's atexit handler finalised the log header when the process exited.
        """
        meta = meta.model_copy(
            update={
                "arch": arch.name,
                "register_names": list(arch.register_names),
                "register_size": arch.register_size,
                "big_endian": arch.big_endian,
                "binary_sha1": meta.binary_sha1 or _sha1(meta.binary_path),
                "qemu_version": _qemu_version(qemu_bin),
                # the plugin writes <id>_tidmap / <id>_threads.jsonl (Task 16)
                "format_version": 2,
                "threads": True,
            }
        )
        if returncode is not None and returncode < 0:
            # killed by a signal (a crash, or RunManager.kill): the plugin's exit handler did
            # not run, so the log header is still the running count; rebuild it
            self._repair(run_id, meta)
        self._finish(run_id, meta, arch)

        # a guest fork() made one trace per child process (the plugin picks the ids); other
        # runs may have started meanwhile, so a new trace is ours only if its lineage leads here
        family = {run_id}
        forks: list[int] = []
        headers: dict[int, _log.LogHeader] = {}
        for fid in sorted(self._runs() - before - {run_id}):
            try:
                with open(self._path(fid), "rb") as f:
                    headers[fid] = _log.read_header(f)
            except (OSError, ValueError):
                continue
        for fid, hdr in headers.items():  # ids ascend: a parent precedes its children
            if hdr.parent_id in family and not os.path.exists(self._path(fid, ".meta.json")):
                family.add(fid)
                forks.append(fid)
                fmeta = meta.model_copy(
                    update={"parent_id": hdr.parent_id, "start_clnum": hdr.first_clnum}
                )
                self._finish(fid, fmeta, arch)
        return TraceResult(
            trace_dir=self._log_dir(),
            run_id=run_id,
            meta=meta,
            forks=tuple(forks),
            returncode=returncode,
        )

    def _repair(self, run_id: int, meta: TraceMeta) -> None:
        """Finish the log and replay headers of a run whose program died of a signal."""
        try:
            fixed = _log.finish_header(
                self._path(run_id),
                first_clnum=meta.start_clnum,
                parent_id=meta.parent_id,
            )
            if fixed is not None:
                logger.warning(
                    "trace %d: the program died of a signal; header rebuilt (%d records)",
                    run_id,
                    fixed.change_count - 1,
                )
                if os.path.exists(self._path(run_id, "_replay")):
                    _log.finish_replay_header(self._path(run_id, "_replay"))
        except OSError as e:
            logger.warning("trace %d: could not rebuild the header: %s", run_id, e)

    def _finish(self, run_id: int, meta: TraceMeta, arch: _arch.Arch) -> None:
        """Add the derived ``R`` records to trace ``run_id`` (best effort) and save its meta."""
        # the plugin records register writes but cannot observe reads; derive the R records
        # from capstone and fold them into the log (see qira.core.regaccess).
        try:
            regaccess.annotate_reads(self._log_dir(), run_id, arch)
        except (OSError, ValueError):
            pass  # a readable trace without R records beats no trace
        meta.save(self._path(run_id, ".meta.json"))


def _blocking(launch: Coroutine[Any, Any, RunHandle]) -> TraceResult:
    """Run a :meth:`QemuPluginBackend._launch` coroutine and wait for the finished trace.

    Raises:
        RuntimeError: Called from a running event loop (use ``start``/``start_fork`` there).
    """

    async def run() -> TraceResult:
        """Start the run and wait for its finished trace."""
        handle = await launch
        return await handle.wait()

    return asyncio.run(run())


def mods_for(
    arch: _arch.Arch, clnum: int, registers: Mapping[str, int], memory: Mapping[int, bytes]
) -> list[_log.Change]:
    """The ``<id>_mods`` records for edits applied when a fork reaches ``clnum``.

    Register edits are ``W`` records at ``address = index * register_size``; memory edits are one
    ``S`` record per byte. Both carry ``clnum - 1``, as the legacy UI wrote them. Register names
    are matched case-insensitively against ``arch.register_names``.
    """
    names = {n.upper(): i for i, n in enumerate(arch.register_names) if n}
    size = arch.register_size
    out: list[_log.Change] = []
    for name, value in registers.items():
        idx = names.get(name.upper())
        if idx is None:
            raise ForkError("%s has no register %r" % (arch.name, name))
        mask = (1 << (8 * size)) - 1
        out.append((idx * size, value & mask, clnum - 1, _log.IS_VALID | _log.IS_WRITE | size * 8))
    for address, data in memory.items():
        for i, byte in enumerate(data):
            flags = _log.IS_VALID | _log.IS_WRITE | _log.IS_MEM | 8
            out.append((address + i, byte, clnum - 1, flags))
    return out
