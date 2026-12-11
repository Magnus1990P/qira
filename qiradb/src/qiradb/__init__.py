"""QIRA's trace database.

``PyTrace(filename, trace_index, register_size, register_count, is_big_endian)`` opens a QIRA
change log, indexes it on a background thread (following the file while the tracer appends to
it) and answers register, memory and instruction queries. The behaviour every backend must keep
is specified by the conformance suite in ``qiradb/tests/``.
"""

from importlib.metadata import version as _version

from .qiradb import PyTrace

__all__ = ["PyTrace", "__version__"]
__version__ = _version("qiradb")
