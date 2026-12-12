# Task 21 — Stage 2: Socket.IO adapter for the legacy `web/` UI

**Branch:** `feature/server-socketio-adapter`, stacked on `feature/server-ws` (Task 20) ·
**Date:** 2026-12-12 · **§4:** Socket.IO adapter

## What was done

* **`src/qira/server/legacy_socketio.py`:** python-socketio's `AsyncServer` (ASGI) in front of the
  FastAPI app (`socketio.ASGIApp(sio, other_asgi_app=app)`; it forwards the lifespan), namespace
  `/qira`. Every handler calls the Task 19/27 services and only reshapes their answer for
  `web/client`: hex strings, `dat` as an offset → byte map, `None` fields left out where the UI
  would print `null`, the legacy argument conventions (`clstart`/`clend`, `cview`,
  `flatrange`, fork `-1` = every fork) and the legacy rule that a `None` argument means "not
  ready".
  * Events `web/` emits: `getchanges`, `getclnum`, `getinstructions`, `getmemory`,
    `getregisters`, `navigatefunction`, `navigateiaddr`, `setfunctionargswrap`, `deletefork`,
    `getnames`, `gotoname`, `settags`, `getstaticview`, `make`. All have handlers.
  * Also on the services, though `web/` never emits them (I16): `forkat` (with `--server` the fork
    is queued for the fork port, as legacy; otherwise it runs with empty stdin), `doslice`
    (replies `slice` with `(forknum, clnums)`), `doanalysis` (`setpicture`).
  * **`navigateiaddr`:** `controls.js` emits it from an autorun whenever the UI's current address
    changes (`Deps.autorun(... "set backend know iaddr changed" ...)`). It expects no reply, and
    the legacy server had no handler. It was a hook for the IDA bridge. The adapter accepts it
    and logs it at debug level; no reply.
  * Pushes: on connect, as the legacy `push_updates()`: `pmaps`, `maxclnum`, `arch` (the legacy
    `tregs` list), then `setpicture` and `strace` per trace. Afterwards a `Pusher` listens on
    the WebSocket hub (`Hub.add_listener`, new). `trace.added/updated/removed` →
    `maxclnum`, `timeline.updated` → `setpicture`, `strace.append` → `strace` (the full list,
    as legacy), `pmaps.updated` → `pmaps`. The `TraceWatcher` drives all of them, and
    `mwpoll` has no counterpart.
  * Legacy HTTP routes: `GET /hasstatic`, `POST /gettagsa`, `POST /gettagss`, `POST /dot`
    (Graphviz in a temp dir; 503 without it, see Task 27).
* **`web/` with `StaticFiles`:** `LegacyWebFiles(StaticFiles)` mounted at `/`. It replaces the
  legacy Flask `serve()` and the `send_file` patch (correct `Content-Length` and MIME types come
  from Starlette). The one thing plain `StaticFiles` does not do is what the legacy `serve()` did
  for QIRA's own client modules: `client/*.js` outside `client/compatibility/` is wrapped in
  `(function(){ … })();`, so the subclass does that. The directory is found as
  `qira_config.WEB_DIR` did: `qira/legacy/web` in an installed wheel, else the checkout's
  `web/`. `importlib.resources` cannot be used because `web/` has no `__init__.py`.
* **`create_asgi_app(settings, …)`:** the FastAPI app plus the adapter and `web/`; `create_app`
  alone serves only the API.
* **`qira-core serve [BINARY] [--host] [--port] [--trace-dir] [--static/--no-static]`** runs it
  with uvicorn.
* **Static names and tags without `QIRA_WITH_STATIC`:** the legacy server answered `getnames`,
  `gotoname`, `settags`, `/gettagsa` and `/gettagss` from the binary's symbols even without static
  analysis, and the UI relies on that (`main` in the instruction list). `static.require_static`
  now needs `with_static` only for the analysis (views, functions, graphs, make, args), so the
  REST `/static/names`, `/goto` and `/tags` answer whenever there is a program. Task 27's test
  was changed accordingly; §4 says the same.
* `tests/smoke_socketio.py` works against both servers. It took the last register as the pc,
  which is wrong for the plugin's 30-slot layout; it now looks the pc up by name.
* Dependency: `python-socketio>=5.12` (main; the dev group already had the client extra).

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv run --env-file .env pytest -q                    # 489 passed (471 after Task 20), 1 warning (I13)
uv run ruff check src tests && uv run mypy          # clean
uv run --group docs interrogate -c pyproject.toml src/qira   # 100%
uv run --group docs zensical build --strict         # no issues
```

| Done-when criterion | Test | Result |
|---|---|---|
| Every event `web/` emits has a handler | `tests/unit/test_server_legacy_socketio.py` (16 tests): connect pushes, `getregisters`/`getmemory`, `getinstructions` counts, `getclnum`/`getchanges` (one fork and `-1`), `navigatefunction`/`doslice`/`doanalysis`, `getnames`/`gotoname`/`settags`, `getstaticview`/`make`/`setfunctionargswrap` with and without static, `None` arguments, `navigateiaddr`, unknown fork, `forkat`/`deletefork`, strace text, the hub → push translation, the HTTP routes and the JS wrapping | pass |
| A python-socketio client walks the events on a plugin trace of `loop` | `tests/functional/test_socketio_adapter.py` (uvicorn in-process, ephemeral port, websocket transport; registers, memory and instructions at 3 clnums compared with `qira.core`) | pass |
| `test_ui.py` passes against the adapter on the synthetic trace | `tests/ui/test_ui.py::test_ui_panes_fill_in[serve]` (and `[legacy]`, the legacy launcher, until Task 28) | pass |
| … and on a live plugin trace | `tests/ui/test_ui.py::test_ui_on_a_live_plugin_trace` (registers incl. `FS_BASE`, instructions, strace) | pass |
| `qira-core serve` by hand | port 3012 on the golden `loop` trace: `/api/v1/traces`, `/` (text/html), `/client/strace.js` wrapped, fonts as `font/woff`, `/hasstatic`, `/gettagsa`, and `tests/smoke_socketio.py --url http://127.0.0.1:3012` → PASS | pass |

## Found on the way

* **I12 located:** the sandbox blocked one connection to `raw.githubusercontent.com:443` per
  Firefox start in `test_ui.py` (3 browsers, 3 denials). The source is the Selenium/Firefox
  start, not QIRA code. Likely Firefox's remote settings or Selenium's stats (`SE_AVOID_STATS`
  is already set). The fix is a Firefox profile preference; it is left for the next task that
  touches the UI test.

## Not verified

* The UI in a person's browser through the adapter. Selenium covers the panes the tests read.
  The user's interactive check is U1 (Task 29).
* `/dot` with a real Graphviz (not installed; Task 27).

## For later tasks

* Task 28: `qira run` should serve `create_asgi_app(settings, binary=…, socat=(binary, args))`
  with `--server`; the legacy launcher's UI test parameter (`[legacy]`) can then go.
* Stage 3 deletes `legacy_socketio.py`, `create_asgi_app`'s adapter part and `web/`.
