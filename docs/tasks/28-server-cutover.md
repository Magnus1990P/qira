# Task 28 — Stage 2: cut over `qira` to the new server

**Branch:** `feature/server-cutover`, stacked on `feature/server-socketio-adapter` (Task 21), the
last of the stack 22 → 19 → 27 → 20 → 21 → 28 · **Date:** 2026-12-12 · **§4:** CLI

## What was done

* **One CLI.** `[project.scripts] qira = "qira.cli.main:main"`. `qira-core` points to the same
  function and stays until Task 6. Commands: `run`, `serve`, `trace`, `fork`, `info`, `show`,
  `clean`, `config`. `python -m qira` and `./qira` are the new CLI. The legacy launcher is
  reachable only as `python -m qira.legacy.qira`, for comparisons.
* **`qira BINARY [ARGS]` without a command** works as `qira run`. `QiraGroup.parse_args` skips the
  group's own options (`--env-file [=]VALUE`) and looks at the next argument: if that is not a
  command name and not `--help`/`--version`, it inserts `run` there. So `qira ./prog`,
  `qira -s ./prog`, `qira --env-file x ./prog a b` and the legacy launcher's whole command line
  (`qira --no-run --no-delete-runs --web-port 3012 ./prog`) work. `run` stops parsing options at
  BINARY, so the program's own `-v` and `--foo` reach it.
* **`qira run BINARY [ARGS]`** (`src/qira/cli/run.py`) with the §4 options `-s/--server`,
  `--gate-trace ADDR`, `-t/--trace-libraries`, `-S/--static`, `--no-run`, `--keep-runs`,
  `--host`, `--port`, `--socat-port`, plus `--trace-dir` and `--env NAME=VALUE`. The legacy
  spellings `--web-port`, `--no-delete-runs` and `--tracelibraries` are aliases.
  1. It empties the trace dir unless `--keep-runs` or `--no-run`, keeping the directory (mount
     points; the same helper and the same home/root refusal as `qira clean`).
  2. It runs uvicorn with the full app (`create_app` + the Task 21 adapter) on its own event loop,
     and once the server is up:
  3. Without `--server`, it starts run 0 through the app's `RunManager` with
     `inherit_stdio=True` (new), so the program's stdin and stdout are the terminal of
     `qira run`, as in the legacy launcher. When it exits: `run 0 exited (code N); the UI stays
     up, Ctrl-C stops`. With `--server`, the app's `SocatServer` traces BINARY per connection
     (`run N: trace from HOST:PORT` lines), and `forkat`/`POST …/fork` with `stdin: fork_port`
     queue for the fork port.
  4. Ctrl-C: uvicorn shuts down, and the lifespan stops the watcher, the socat ports and the runs.
* **A QIRA already on the port** (the legacy `qira_is_running` case): `qira run BINARY` traces in
  the foreground into the shared trace dir, without emptying it, and the running server's
  watcher shows the new trace. With `--server` or `--no-run` it is an error.
* **`--gate-trace`:** the plugin has supported `gate=ADDR` since Task 5, but nothing passed it.
  `QemuPluginBackend.trace/start(gate=)` → `build_command` adds `gate=0x…`; it is recorded in
  `meta.json` (`TraceMeta.gate`), so a fork replays with the same gate. `RunManager.start` and
  `SocatServer(run_options=…)` pass backend options through; `create_app(socat_options=…)`
  reaches the socat server.
* **Tests ported:** `test_startup.py` (fresh-interpreter import of the new CLI and server, the
  lazy Pillow import on the new path, `qira --help`, `python -m qira run --help`, and the
  legacy launcher still answering `--help`). `test_ui.py` now runs the synthetic trace three
  ways on the new stack: the legacy launcher's command line through `qira`, `./qira run`, and
  `qira serve`, plus the live plugin trace. `tests/ui_check.py`'s usage line now says
  `./qira run`. **Legacy-only, listed in Task 6's removal list:** `tests/unit/test_cli.py` (the
  legacy `qira_is_running`/`--server` check; `test_cli_run.py` covers the new one) and
  `tests/functional/test_webserver.py` (the Flask server; the adapter's tests cover the new one).
* **README** "Status" and "Using it" are rewritten for one `qira`. **UPGRADE.md**: status, the
  stacked branches, Task 6's list. **CLAUDE.md**: the current state.

### Imports of `qira.legacy`

Nothing under `src/qira` imports `qira.legacy`
(`grep -rn "import qira.legacy\|from qira.legacy" src/qira` finds nothing outside the legacy
package). The one remaining tie is not an import: `server/legacy_socketio.web_dir()` locates the
`web/` files with `importlib.util.find_spec("qira.legacy")`, which finds the package's directory
without running it; a test checks that `qira.legacy` is not in `sys.modules` afterwards. Task 6
remaps `web/` and drops it. There is no launcher shim: `src/qira/__main__.py` runs the new CLI.

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv sync                                             # regenerates .venv/bin/qira (new entry point)
uv run --env-file .env pytest -q                    # 515 passed (489 after Task 21), 1 warning (I13)
uv run ruff check src tests && uv run mypy          # clean
uv run --group docs interrogate -c pyproject.toml src/qira   # 100%
uv run --group docs zensical build --strict         # no issues
```

| Done-when criterion | Test | Result |
|---|---|---|
| `./qira BINARY` does what the legacy launcher did: UI on the port, live trace | `tests/functional/test_qira_run.py::test_qira_run_traces_and_serves_run_0` (`/api/v1/traces` lists run 0, the UI page loads, the program's `5` is on the terminal between the start and exit lines, SIGINT → exit 0); `test_ui.py[qira]`, `[run]` | pass |
| … `--server` | `…::test_qira_run_server_traces_each_connection` (two socket clients on the socat port → traces 0 and 1, the secret branch for 42) | pass |
| No-command form | `tests/unit/test_cli_run.py::test_no_command_means_run` (10 argument lists), `::test_qira_binary_runs_it`, `test_qira_run.py::test_qira_without_a_command_is_run` | pass |
| CLI options map onto `Settings` and `RunManager` calls | `test_cli_run.py`: all options incl. host name, ports, `fork_port`, static, libraries, trace dir, env, gate; the legacy aliases; emptying vs `--keep-runs`/`--no-run`; refusing `$HOME`; bad gate/env/port; a server already running; `RunManager.start(inherit_stdio=True, gate=…)` → backend `stdin/stdout/stderr=None, gate`; socat runs get `run_options` | pass (19) |
| UI: `test_ui.py` against `./qira run` | `tests/ui/test_ui.py` (4 tests) | pass |
| Nothing under `src/qira` imports `qira.legacy` | the grep above; `web_dir()` does not load `qira.legacy` | pass |

By hand, port 3012 and socat port 4010 (server and clients in one command, rule 9):

```
$ ./qira --env-file "" run --port 3012 --trace-dir $D/t tests/fixtures/bin/loop </dev/null
QIRA on http://127.0.0.1:3012/ (API: /api/v1/docs); Ctrl-C stops
run 0: tracing tests/fixtures/bin/loop
0
1 … 4                                   (the program's output, on the terminal)
run 0 exited (code 2); the UI stays up, Ctrl-C stops
$ curl -s http://127.0.0.1:3012/api/v1/traces
[{"fork":0,"parent":null,"start_clnum":0,"minclnum":0,"maxclnum":149,"threads":1,"finished":true}]
^C QIRA stopped                         (exit 0)

$ ./qira --env-file "" run --server --port 3012 --socat-port 4010 --trace-dir $D/t tests/fixtures/bin/x86_64/interact
emptied /tmp/claude-1000/run28/t (10 files; --keep-runs keeps them)
QIRA on http://127.0.0.1:3012/ (API: /api/v1/docs); Ctrl-C stops
tracing tests/fixtures/bin/x86_64/interact for each connection to 127.0.0.1:4010 (forks: 4011)
run 0: trace from 127.0.0.1:38732
run 1: trace from 127.0.0.1:38734
   alice b'name? hello, alice\nnumber? wrong\nname? bye\n'
   bob   b'name? hello, bob\nnumber? secret: qira-42\nname? bye\n'
$ curl -s http://127.0.0.1:3012/api/v1/traces      → traces 0 and 1, both finished
^C QIRA stopped                         (exit 0)
```

## Not verified

* `qira run` from an interactive terminal: the tests feed `/dev/null` or a pipe. Ctrl-C reaches
  QEMU and the program as well (same process group, as with the legacy launcher), so the run
  ends with SIGINT and gets a rebuilt header (Task 22).
* An installed copy (`uv tool install .`): the entry point is the same function; the tracer
  lookup is unchanged (I4).

## Notes for the user

* After merging, run `uv sync` once: `.venv/bin/qira` still points at the legacy launcher
  until the entry point is regenerated.
* `ruff format src` also reformats `src/qira/core/arch.py`'s hand-aligned register tables (I17).
  I reverted that in the working tree; no commit touches the file. Format only the files you
  change until I17 is fixed.

## For later tasks

* Task 23: the runtime image's command is `qira serve` (or `qira run --server …`); healthcheck
  `GET /api/v1/health`. Install Graphviz in it (Task 27).
* Task 29: `qira run --server` plus a socket client is the interactive session path; the
  `interact` fixture and `test_qira_run.py` show how to drive it.
* Task 6: remove the `qira-core` alias, `tests/unit/test_cli.py`, `tests/functional/test_webserver.py`,
  the legacy test parameters, and `web_dir()`'s `find_spec` lookup once `web/` is remapped.
