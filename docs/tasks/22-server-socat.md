# Task 22 — Stage 2: run manager and network services (the socat successor)

**Branch:** `feature/server-socat` (from `develop` at `6db2811`) · **Date:** 2026-12-12 ·
**§4:** Network services; WebSocket `run.*`

The user asked for Tasks 22 → 19 → 27 → 20 → 21 → 28 in one session and chose **stacked
branches**: each later task branches from the previous task's branch, and `develop` is untouched.
Merge them in that order.

## What was done

* **Async start** (`core/tracers/qemu_plugin.py`, `core/tracers/base.py`).
  `QemuPluginBackend.start(binary, args, …)` and `start_fork(parent, clnum, registers=, memory=)`
  return a `RunHandle` (trace id, `asyncio.subprocess.Process`, `stdin`/`stdout` streams,
  `returncode`, `wait()`, `terminate()`, `kill()`). By default stdin is a pipe and stdout+stderr
  one pipe. `wait()` finishes the trace (meta.json, derived `R` records, guest-fork children) in
  a worker thread. `trace()`/`fork_at()` keep their blocking behaviour: they run the same launch
  coroutine with `asyncio.run` and the caller's stdin/stdout. `TraceResult` gained `returncode`.
* **Concurrent runs are safe.** Two problems showed up once runs overlap, and both are fixed:
  * Trace ids: `next_run_id()` gave two runs started together the same id. `reserve_run_id()`
    now claims the id by creating the empty log with `O_EXCL`, the way the plugin already claims
    ids for guest-fork children, so runs in this process or another never collide.
  * Guest-fork children: they were "every new trace since the run started", which would claim
    another run's traces. Now a new trace counts as a child only if its header's `parent_id` chain
    leads to the run.
* **Programs that die of a signal.** The plugin writes the final log header only in its atexit
  callback, and that callback does not run when the program dies of a signal: a crash, or a run
  stopped with SIGTERM. Such a log has a running record count, `max_clnum = 0` and **`parent_id
  = 0`**, so it looks like a fork of trace 0. After a run with a negative exit status, the backend
  now rebuilds the header from the valid records and `meta.json`
  (`log.finish_header`, `log.finish_replay_header`; pid stays 0 to show it was repaired). See
  "For later tasks" about fixing this in the plugin itself.
* **`core/runs.py` `RunManager`:** `start`, `start_fork`, `runs()`, `get`, `running()`, `write`
  (stdin), `close_stdin`, `subscribe` (several listeners, each first given a bounded backlog of
  64 KiB by default; a subscription ends after the run has ended and its trace is finished, so
  `get()` then has the exit status), `wait`, `kill` (SIGTERM, which QEMU passes to the program,
  then SIGKILL after a timeout), `shutdown`. At most `max_runs` running at once
  (`RunLimitError`); a fork that cannot be replayed raises before it takes a slot. `RunInfo` (pydantic) is the
  snapshot the REST API will serve (Task 27): id, kind (`trace`/`fork`), binary, argv,
  parent/clnum, state (`running`/`exited`/`killed`/`failed`), returncode, forks, times, error.
* **`core/tracers/socat.py` `SocatServer`:** asyncio TCP server on `host:socat_port`. Each
  connection starts a traced run of the configured binary with stdin/stdout/stderr bridged to the
  socket through the `RunManager`, so the WebSocket can follow it later. The fork port
  (`socat_port + 1`) serves a `ForkQueue` of `ForkRequest(parent, clnum, registers, memory)`,
  one connection per fork. A connection with nothing queued gets `qira: no fork queued` and is
  closed; a run that cannot start (limit, bad fork) is refused the same way. When the client
  closes its side, the program's stdin is closed; when the program exits, the connection is
  closed. Port `0` picks free ports, which the tests use.
* **CLI:** `qira-core trace --server [--socat-port N] [--host H] BINARY [ARGS]` listens until
  Ctrl-C, prints each run as it starts (`run 0: trace from 127.0.0.1:35770`) and ends (`run 0
  exited (code 0)`), and on Ctrl-C stops the runs that are still going. `--socat-port`/`--host`
  without `--server` is a usage error.
* **Fixture:** `tests/fixtures/src/interact.c` → `tests/fixtures/bin/{x86_64,aarch64}/interact`
  (static musl, 4.4/4.8 KB; `build.sh` builds it). It prints `name? `, echoes `hello, <name>`,
  prints `number? `, prints `secret: qira-42` for 42 and `wrong` otherwise, and loops until
  `quit` or EOF (then `bye`). It reads one byte per `read(2)` and writes with `write(2)`, so no
  stdio buffering differs between a pipe, a terminal and a socket. The comparison is
  `cmp edi, 0x2a` in a `noinline` `check()` on x86_64. Only `interact` was built; the other
  fixture binaries are byte-identical.
* **Docs:** README (`trace --server`), API reference pages gained `qira.core.runs` and
  `qira.core.tracers.socat`.

No custom code replaces a library here. asyncio's subprocess and stream servers are the
standard tools for this, and socat itself cannot start a traced run per connection with the
bookkeeping the server needs.

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv run --env-file .env pytest -q                      # 376 passed (350 before), 1 warning (I13, see below)
uv run ruff check src tests && uv run mypy            # clean
```

| Done-when criterion | Test | Result |
|---|---|---|
| Two clients on the socat port at once, own output and own trace; the typed bytes are in the trace's `read` syscalls and `S` records | `tests/functional/test_socat_server.py::test_two_clients_get_their_own_runs_and_traces` | pass |
| A fork-port client gets a fork of the first run at the compare clnum with an edited register, and the other branch's output | `…::test_fork_port_runs_a_queued_fork_with_an_edited_register` (fork at `cmp edi, 0x2a` with `RDI=42` → `secret: qira-42`; the replay prints nothing before the fork point) | pass |
| Closing the socket ends the run with EOF | `…::test_closing_the_socket_ends_the_programs_input` | pass |
| `RunManager` pipes, two listeners, backlog, `max_runs` (real tracer) | `…::test_run_manager_pipes_and_listeners` | pass |
| Kill keeps a complete trace (header rebuilt) | `…::test_kill_keeps_what_was_traced` | pass |
| `trace()`/`fork_at()` unchanged | the existing suite (`test_fork_replay.py`, `test_plugin_tracer.py`, `test_threads.py`, …) | pass |
| Unit: `RunManager` bookkeeping with a fake process | `tests/unit/test_core_runs.py` (15 tests: tracking, fork lineage, limit, stdin, broken pipe, unknown run, listeners/backlog, kill, SIGKILL escalation, failure while finishing, fork errors) | pass |
| Unit: the fork queue; settings wiring | `test_core_runs.py::test_fork_queue_is_fifo`, `::test_socat_server_takes_its_ports_from_the_settings`; `tests/unit/test_cli_core.py` (3 `--server` tests) | pass |
| Unit: header repair | `tests/unit/test_core_log.py` (3 `finish_header` tests) | pass |
| Socket sessions with a fake backend | `tests/functional/test_socat_fake.py` | pass |
| `qira-core trace --server` works by hand on port 4010 | the session below | pass |

The session by hand. Server and client run in one command because of the sandbox (rule 9), and
SIGINT stands in for Ctrl-C:

```
$ qira-core --env-file "" trace --server --socat-port 4010 --trace-dir $D --asm $D/asm \
    tests/fixtures/bin/x86_64/interact &
$ # client 1 sends "alice\n7\nquit\n", client 2 "bob\n42\nquit\n", each then closes
client alice got: b'name? hello, alice\nnumber? wrong\nname? bye\n'
client bob got: b'name? hello, bob\nnumber? secret: qira-42\nname? bye\n'
$ kill -INT %1
--- server output
listening on 127.0.0.1:4010 (forks on 4011); Ctrl-C stops
run 0: trace from 127.0.0.1:35770
run 0 exited (code 0)
run 1: trace from 127.0.0.1:35782
run 1 exited (code 0)
server stopped
$ ls $D
0 0.meta.json 0_asm 0_base 0_env 0_replay 0_strace 0_syscalls.jsonl 0_threads.jsonl 0_tidmap 1 1.meta.json …
```

## Not verified

* The aarch64 `interact` was run by hand under `qemu-aarch64` (`z`, `42` → the secret) but no
  test traces it; Tasks 20/29 use the x86_64 build.
* A real `nc`/`socat` client and the 4010/4011 ports from outside the sandbox. The tests use
  Python sockets on ephemeral ports.

## Found on the way

* **I13 has a source:** the `PytestUnhandledThreadExceptionWarning` comes from the legacy
  `qira_program` analysis thread (`read_asm_file` → `AttributeError: 'Program' object has no
  attribute 'qira_asm_file'`), started by a legacy-path test. It is legacy code (Task 6 deletes it); not fixed here.
* **`src/qira/core/tracers/` is never linted or formatted.** The ruff `extend-exclude` entry
  `"tracers"` (meant for the top-level `tracers/`) matches any directory of that name, so
  `src/qira/core/tracers/*.py` is 4-space indented and skipped by `ruff check`/`ruff format`.
  The new `socat.py` follows that file style. The fix is to anchor the entry (`"/tracers"` or
  `"./tracers"`) and reformat the four files in one commit. Added to the open issues as I18.

## For later tasks

* `RunManager` is the object Tasks 27 (`POST /runs`, fork with `stdin` from the fork port) and
  20 (`run.stdin`, `run.stdout`, `run.exited`) build on: `subscribe()` gives the output and ends
  when the exit status is known.
* `SocatServer.queue_fork()` is how REST's fork with "stdin from the fork port" should work.
* Plugin: writing a final header on a fatal signal would make the Python repair a fallback only.
  The plugin could install a `SIGTERM` handler, or QEMU's `qemu_plugin_register_atexit_cb` might
  get called on `dump_core_and_abort`; check against QEMU 11.1 when the plugin is next touched.
  Until then, `max_clnum`, `parent_id` and `change_count` of a crashed or killed trace come from
  the repair, and `pid` is 0.
