"""Tracer backends: drive a tracer to produce a QIRA change log.

* [base][qira.core.tracers.base]: the :class:`~qira.core.tracers.base.TracerBackend` interface.
* [qemu_plugin][qira.core.tracers.qemu_plugin]: the
  :class:`~qira.core.tracers.qemu_plugin.QemuPluginBackend`, which runs the QEMU TCG plugin
  (i386, x86_64, arm, aarch64, mips/mipsel, ppc, riscv64) and forks traces at a clnum.
* [guest_env][qira.core.tracers.guest_env]: the minimal environment a traced program gets.
"""
