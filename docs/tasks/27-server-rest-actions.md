# Task 27 — Stage 2: REST API, part 2 — runs, forks, analysis and static

**Branch:** `feature/server-rest-actions`, stacked on `feature/server-rest` (Task 19) ·
**Date:** 2026-12-12 · **§4:** REST API

## What was done

* **App:** the lifespan now also creates the `RunManager` (`app.state.runs`) and, when
  `create_app(..., socat=(binary, args))` is given (a `--server` run, Task 28), starts the
  `SocatServer` (`app.state.socat`); on shutdown it closes the socat ports and stops the runs.
  One table maps service exceptions to HTTP statuses (`ERROR_STATUS`): unknown trace, run, name
  or function, or static off → 404; a live trace or no fork port → 409; `max_runs` → 429; no
  Graphviz → 503; a bad value or a `ForkError` → 422.
* **`src/qira/server/actions.py`** (services, shared with the Task 21 adapter):
  `start_run`, `pending_edits` (the legacy `forkat` `{daddr, ddata}` rules), `fork_edits`,
  `fork`, `delete_trace`, `navigate` (legacy `navigatefunction` on the depth map, offset by
  `minclnum` so a fork that starts late works), `slice_at`, `analyse`.
* **`src/qira/server/static.py`** (services): `names`, `goto`, `tags` (`gettagsa`), `all_tags`
  (`gettagss`), `set_tags` (only `name`, `comment`, `type`, `len`; the analyser's own tags are
  refused), `view` (`getstaticview`: function blocks or a flat listing), `function`,
  `function_dot` (the CFG as Graphviz source), `layout` (Graphviz `dot -T<fmt>` in a
  `TemporaryDirectory`, not the legacy fixed `/tmp/in.dot`), `make`, `set_function_args`.
* **Endpoints** (`api_actions.py`, `api_static.py`):

  | Endpoint | Replaces | Notes |
  |---|---|---|
  | `POST /runs` `{binary?, args, env, stdin: pipe\|empty}` → 201 | `qira run`, re-run | default binary: the program |
  | `GET /runs`, `GET /runs/{id}` | — | state, exit code, guest-fork children |
  | `POST /runs/{id}/kill` | — | extra: SIGTERM, then SIGKILL |
  | `POST /traces/{fork}/fork` `{clnum, pending, registers, memory, stdin: empty\|pipe\|fork_port}` → 201, or 202 when queued | `forkat` | `pending` in the legacy shape; `registers`/`memory` by name/address |
  | `DELETE /traces/{fork}` → 204 | `deletefork` | the log and every sidecar; 409 while it records |
  | `GET /traces/{fork}/navigate?clnum=&direction=back\|forward` | `navigatefunction` | |
  | `GET /traces/{fork}/slice?clnum=` | `doslice` | |
  | `POST /traces/{fork}/analysis` `{tid?}` | `doanalysis` | returns the timeline |
  | `GET /static/names?addrs=`, `GET /static/goto?name=` | `getnames`, `gotoname` | |
  | `GET /static/tags?addrs=[&all=true]`, `POST /static/tags` | `gettagsa`/`gettagss`, `settags` | |
  | `GET /static/view?address=&flat=&before=&after=` | `getstaticview` | |
  | `GET /static/function/{addr}`, `GET /static/graph/{addr}?format=` | `/dot` | |
  | `POST /static/dot?format=` (text body) | `/dot` | extra: the `web/` client lays out its own dot source (Task 21) |
  | `POST /static/make` `{type, address}` | `make` | |
  | `PUT /static/function/{addr}/args` `{args}` | `setfunctionargswrap` | `"3"` or `"X64_SYSV 3"` |

* **Docs:** `docs/reference/server.md` gained the four modules.

### Missing system package (rule 3)

Graphviz is not installed on the host or in the devenv shell, so `/static/graph` and
`/static/dot` answer **503** "Graphviz is not installed". To get the layouts:

```
sudo apt-get install graphviz        # or add pkgs.graphviz to devenv.nix and enter the shell once
```

The Docker image (Task 23) should install `graphviz` in the runtime stage.

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv run --env-file .env pytest -q                    # 437 passed (417 after Task 19), 1 warning (I13)
uv run ruff check src tests && uv run mypy          # clean
uv run --group docs interrogate -c pyproject.toml src/qira   # 100%
uv run --group docs zensical build --strict         # no issues
```

| Done-when criterion | Test | Result |
|---|---|---|
| A run made over REST shows up in `GET /traces` | `tests/functional/test_server_actions_live.py::test_post_runs_creates_a_listed_trace` (`loop`) | pass |
| A fork made over REST shows up in `GET /traces` and is the child `test_fork_replay.py` expects; `DELETE` removes it | `…::test_fork_over_rest_with_a_pending_register_edit` (`forktest`, a legacy `pending` edit of RDI to 42 at the `exit_group` clnum → exit status 42, the edit in `exit_group`'s args, `parent`/`start_clnum` in `/traces`; delete leaves no file) | pass |
| Every row of the §4 REST table answers | Task 19's tests plus `tests/unit/test_server_actions.py` (17): runs (start, empty stdin, errors 404/422/429, kill), `pending` conversion (registers, bytes, words, big-endian, errors), fork edits merged and passed to the manager, fork errors (404, 409 without `--server`, 422 bad edit and `ForkError`), fork-port queueing (202), delete (409 while live, 204, 404), navigate (bounds of the call on the depth map, 422), slice and analysis against `qira.core`, static off → 404, static names/goto/tags/set tags, function/view/flat view/args, make, graph → 503 without Graphviz, the dot source | pass |
| Static names and the function view | on `tests/fixtures/bin/loop` (unit, `with_static`). The plan said `hello_trace`, but that fixture is a change log with no binary | pass |
| Graphviz in a temporary directory | `…::test_graph_layout_runs_dot` (a stand-in `dot` on `PATH`, because Graphviz is not installed) | pass |

## Not verified

* The real Graphviz layout (not installed; see above).
* `stdin: pipe` for runs and forks is accepted and keeps stdin open, but nothing writes to it
  until Task 20's `run.stdin`.

## For later tasks

* Task 21: the adapter's `forkat`, `deletefork`, `doslice`, `doanalysis`, `navigatefunction`,
  `getnames`, `gotoname`, `settags`, `getstaticview`, `make`, `setfunctionargswrap` and the HTTP
  `/hasstatic`, `/gettagsa`, `/gettagss`, `/dot` map onto `actions.*`/`static.*`.
* Task 28: `qira run --server` passes `socat=(binary, args)` to `create_app`.
* Task 23: install `graphviz` in the runtime image.
