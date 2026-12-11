"""Static analysis of a binary (the Python 3 port of the legacy ``static2`` package).

Public surface:

* :class:`~qira.core.static.store.Static` -- the managed tag store for one binary.
* :class:`~qira.core.static.model.Instruction` and the :class:`~qira.core.static.model.CsInsn`
  it builds, plus :class:`~qira.core.static.model.Function`, :class:`Block`, ``DESTTYPE`` and
  ``ABITYPE``.
"""

from __future__ import annotations

from qira.core.static.model import (
  ABITYPE,
  DESTTYPE,
  Block,
  CsInsn,
  Function,
  Instruction,
  Tags,
)
from qira.core.static.store import Static

__all__ = [
  "ABITYPE",
  "Block",
  "CsInsn",
  "DESTTYPE",
  "Function",
  "Instruction",
  "Static",
  "Tags",
]
