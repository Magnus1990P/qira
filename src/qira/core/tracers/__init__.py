"""Tracer backends: drive a tracer to produce a QIRA change log.

Task 10 provides the :class:`~qira.core.tracers.base.TracerBackend` interface and the
:class:`~qira.core.tracers.qemu_plugin.QemuPluginBackend` that wraps the existing x86_64 QEMU
plugin. The angr/wine/pin backends and fork/replay land in later Stage 1 tasks.
"""
