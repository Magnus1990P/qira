# qiradb

QIRA's trace database: a C++ reader of QIRA's change log (`Trace/Trace.{h,cpp}`) with a Cython
binding (`qiradb.pyx`). `qiradb.PyTrace` maps the log, indexes it on a background thread while the
tracer is still appending to it, and answers register, memory and instruction queries.

It is its own distribution (a uv workspace member of the `qira` project) so that it builds as a
standalone wheel and a later backend can replace it behind the same API.

```sh
uv build --package qiradb --wheel     # dist/qiradb-<version>-cp3XX-*.whl (run from the repo root)
uv run pytest qiradb/tests            # the conformance suite and the benchmarks
```

## Conformance suite

`tests/` is the contract every backend must pass (UPGRADE.md §3 1C; the Stage 4 Rust backend is
checked with `QIRA_DB_BACKEND=rust uv run pytest qiradb/tests`). It checks the `PyTrace` API on
synthetic logs written with `qira.core.log`, on Hypothesis-generated logs against a small
pure-Python reference model (`tests/refmodel.py`), and on the committed golden traces. The benchmarks
(pytest-benchmark) record ingest speed, query latency and peak RSS; the C++ baseline is in
`benchmarks/`.
