# Task 20 — Stage 2: WebSocket streaming

**Branch:** `feature/server-ws`, stacked on `feature/server-rest-actions` (Task 27) ·
**Date:** 2026-12-12 · **§4:** WebSocket

## What was done

* **`src/qira/server/ws.py`:** the envelope `{"type", "payload"}` as two pydantic discriminated
  unions (`ClientMessage`, `ServerMessage`, with `TypeAdapter`s); every model has
  `extra="forbid"`.
  * Client → server: `subscribe {forks}` and `unsubscribe {forks}` (`forks: null` means every
    trace; a subscription is answered with a `trace.updated` snapshot per trace), and
    `run.stdin {run_id, data, eof}`. `eof` is an addition: it closes the run's stdin, which the
    UI needs to end a program's input.
  * Server → client: `trace.added`, `trace.removed` (extra), `trace.updated {fork, minclnum,
    maxclnum}`, `timeline.updated`, `strace.append {fork, entries}`, `pmaps.updated {pages}`,
    `thread.spawned`/`thread.exited {fork, thread}`, `analysis.ready {fork}`, `run.started`
    (extra), `run.stdout {run_id, data, raw}` (`raw` is the exact bytes in base64), `run.exited
    {run_id, code, state}`, and `error {message}`. Fork events go only to the fork's
    subscribers; everything else goes to every client.
  * `Hub`: the clients and their queues (one sender task per connection, so publishing never
    blocks). `Hub.follow_run` is a new `RunManager.add_listener` callback: it subscribes to each
    run's output at its start and publishes `run.started`, `run.stdout` and `run.exited`.
  * The endpoint `/api/v1/ws`. A bad message is answered with `error` and the connection stays
    open.
* **`src/qira/server/watcher.py` `TraceWatcher`** (lifespan task, every 0.2 s; replaces
  `mwpoll`/`mwpoller`): new and removed traces; growth (qiradb `did_update()`, now on
  `TraceDB`, or a changed clnum range) → `trace.updated` plus the new syscalls and thread events;
  once a trace stops growing for a poll, or is finished, it recomputes the analysis and sends
  `timeline.updated` and `analysis.ready`; and the merged `pmaps`. `poll()` is a plain function
  of the state returning the messages, so the unit tests drive it without an event loop.
  `create_app(..., watch_interval=0)` turns the watcher off.
* **`core/runs.py`:** `RunManager.add_listener(callback)`, called with each new run before any
  output is pumped.
* `services.clnum_range`: qiradb reports an empty trace's `minclnum` as `2**32 - 1`; the API now
  reports `(0, 0)` until something is indexed (it showed up in `trace.added` for a just-started
  run).

### A crash found and fixed: SIGBUS when a finished log is rewritten

One run in five of the functional test died with **`Fatal Python error: Bus error`** in qiradb.
After a run, `regaccess.annotate_reads` folds the derived `R` records into the log by rewriting
the file in place (`open(path, "wb")`). The watcher already had the live trace open, and qiradb
memory-maps the log, so truncating it under the mapping kills the reader. The legacy server never
rewrote a log. A server that has a trace open while it is being recorded, which is the normal case
now, would crash at random.

* `log.replace_file(path, data)` writes a temporary file in the same directory and `os.replace`s
  it over the log. A reader keeps the old inode. `annotate_reads`, `finish_header` and
  `finish_replay_header` (Task 22) use it.
* `ServerState.trace()` reopens a trace whose log inode changed, so the server picks up the
  final log with its `R` records.
* After the fix: 8 repeated runs of the WebSocket and REST-action functional tests passed, where
  1 in 5 had crashed before.

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv run --env-file .env pytest -q                    # 471 passed (437 after Task 27), 1 warning (I13)
uv run ruff check src tests && uv run mypy          # clean
uv run --group docs interrogate -c pyproject.toml src/qira   # 100%
```

| Done-when criterion | Test | Result |
|---|---|---|
| Start `interact` with `POST /runs`, send `run.stdin`, receive its `run.stdout`, `trace.updated` with a growing max clnum, and `run.exited` with code 0; a second subscriber sees the same events | `tests/functional/test_server_ws_live.py::test_type_into_a_run_and_watch_its_trace_grow` (two clients; the output is the secret branch; `trace.updated` max clnums ascend past 1000; `strace.append`, `timeline.updated`, `analysis.ready`; the run events of both clients are identical) | pass |
| `mwpoll` has no counterpart left in the core | the watcher lives in `qira.server`; `src/qira/core` has no polling loop (`grep`: only `wait_for_update` and `reserve_run_id` loop) | pass |
| Unit: envelope models (round trips, unknown types rejected) | `tests/unit/test_server_ws.py`: 11 server messages round-trip, hex addresses on the wire, 4 client messages parse, 7 bad ones are rejected (unknown or missing type, missing payload, extra field, bad `forks`, a server-only type, not JSON) | pass |
| Hub, watcher, endpoint | `…::test_fork_events_go_to_subscribers_and_the_rest_to_everyone`, `::test_the_hub_follows_every_run`, the watcher on the golden trace (`added` → `updated`/`strace`/`thread`/`timeline`/`analysis.ready`/`pmaps` once, then nothing; delete → `trace.removed` + `pmaps.updated`; strace entries = REST), the endpoint (snapshot on subscribe, `error` on a bad message, `run.stdin` into a fake run, output and exit back, errors for an ended or unknown run); `test_core_runs.py::test_listeners_hear_of_each_new_run_before_any_output` | pass |
| Atomic rewrite and reopen | `test_core_log.py::test_replace_file_is_atomic_for_open_readers` (an `mmap` of the old file stays readable), `test_server_api.py::test_a_replaced_log_is_opened_again` | pass |

The tests wait on WebSocket messages with a timeout through the private `_send_rx` of
Starlette's test session: its `receive_json()` has no timeout, and a missing message would hang
the suite.

## Not verified

* A browser or another process as a WebSocket client (only Starlette's in-process client). Task
  21's Socket.IO adapter and Task 29's session tests exercise the server over real sockets.
* Analysis on very large live traces: the watcher waits until a trace stops growing for one poll,
  then recomputes the whole flow/depth analysis in a worker thread. Incremental analysis (§4)
  is not done.

## For later tasks

* Task 21: the adapter's `maxclnum`, `setpicture`, `strace` and `pmaps` pushes come from the
  same watcher messages. Subscribe to the hub with a `Client` and translate.
* Any other code that rewrites a trace file must use `log.replace_file`.
