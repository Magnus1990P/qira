# Golden fixture: hello_trace (i386)

The trace log is **not duplicated here** — it is the already-committed capture at
[`tests/fixtures/bin/hello_trace`](../../bin/hello_trace) (an i386 change log; register
size 4, register count 9). Only the derived query export lives in this directory.

- `queries.json` — register/memory snapshots at selected clnums, produced by
  `tests/compare_traces.py export tests/fixtures/bin/hello_trace --arch i386`.

`tests/functional/test_golden.py` regenerates the JSON from the committed log and asserts it
matches `queries.json`, guarding the qiradb reader and the log format against regressions.
See `docs/tasks/9-stage0-golden.md`.
