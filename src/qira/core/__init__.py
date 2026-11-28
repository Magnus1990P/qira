"""QIRA core: the modern Python 3 library that can trace a binary and answer queries.

This package is the clean-break replacement for the legacy ``qira.legacy`` middleware
(UPGRADE.md Stage 1D). Task 10 adds the foundation — the change-log reader/writer
([log][qira.core.log]), the architecture descriptors ([arch][qira.core.arch]), the shared
[models][qira.core.models], the trace database wrapper ([db][qira.core.db]) and the tracer
backends ([tracers][qira.core.tracers]) — enough to drive the existing QEMU plugin tracer
through ``qira trace`` and read the result back without the web stack.
"""
