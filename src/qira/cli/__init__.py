"""The ``qira-core`` command line (click), one module per command group.

* [main][qira.cli.main]: the ``qira-core`` group and its entry point.
* [trace][qira.cli.trace]: ``trace`` and ``fork`` (record traces).
* [view][qira.cli.view]: ``info`` and ``show`` (inspect binaries and traces).
* [config][qira.cli.config]: ``config show`` (the effective settings and their sources).
* [clean][qira.cli.clean]: ``clean`` (empty the trace dir and the static cache).

Run it as ``qira-core …`` or ``python -m qira.cli …``.
"""
