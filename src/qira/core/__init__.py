"""QIRA core: the modern Python 3 library that can trace a binary and answer queries.

This package is the clean-break replacement for the legacy ``qira.legacy`` middleware
(UPGRADE.md Stage 1D/1E). It works without the web stack:

* [arch][qira.core.arch]: the data-driven architecture descriptors (register layouts, capstone
  modes, the QEMU plugin's register names).
* [binary][qira.core.binary]: identify a binary (ELF, PE, Mach-O).
* [log][qira.core.log]: the change-log, ``_replay`` and ``_mods`` reader/writer.
* [models][qira.core.models]: the shared pydantic models, among them ``meta.json``.
* [db][qira.core.db]: the query wrapper over the ``qiradb`` trace database.
* [threads][qira.core.threads]: the ``_tidmap``/``_threads.jsonl`` thread sidecars.
* [regaccess][qira.core.regaccess]: derive register-read records with capstone.
* [trace][qira.core.trace], [program][qira.core.program] and [analysis][qira.core.analysis]:
  a binary, its traces and the analyses over them.
* [static][qira.core.static]: the static analyser (functions, blocks, names).
* [tracers][qira.core.tracers]: the tracer backends (the QEMU plugin, with fork/replay).
"""
