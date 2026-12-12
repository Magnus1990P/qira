# Task 19 — Stage 2: REST API, part 1 — reading traces

**Branch:** `feature/server-rest`, stacked on `feature/server-socat` (Task 22; the user's choice
for this chain) · **Date:** 2026-12-12 · **§4:** REST API

## What was done

* **Dependencies:** `fastapi`, `uvicorn` (main); `httpx2` and `openapi-spec-validator` (dev).
  The plan named `httpx`. Starlette 1.10's `TestClient` now warns *"Using `httpx` with
  `starlette.testclient` is deprecated; install `httpx2` instead"*, so the dev group uses
  `httpx2`.
* **`src/qira/server/`** (new package, in `pyproject.toml`'s package list together with the
  missing `qira.cli`):
  * `app.py`: `create_app(settings, *, binary=None, state=None)`. The lifespan opens the program
    and the trace store in a worker thread (`ServerState.load`). No module globals; the state is
    `app.state.qira`. OpenAPI at `/api/v1/openapi.json`, Swagger UI at `/api/v1/docs`. CORS only
    when `QIRA_CORS_ORIGINS` is set. `TraceNotFoundError`/`NoProgramError` → 404,
    `ValueError` from a service → 422.
  * `state.py`: `ServerState`. It holds the `Program` (from `binary`, or else the binary named
    by the lowest trace's `meta.json`, or none) and its `TraceStore`, and opens traces lazily and
    keeps them open, since qiradb follows a live trace. It also caches the flow/depth analysis
    per trace and recomputes it when the trace has grown. Opening is locked because sync
    endpoints run in FastAPI's thread pool.
  * `services.py`: the queries, ported from the legacy `qira_webserver` handlers onto
    `qira.core`, so Task 21's Socket.IO adapter can call the same functions. They keep what the
    UI relies on: register `regactions` from the next clnum's `R`/`W` records, instruction
    `depth` and `slice` flags, the 50-entry thinning rule of `getchanges`
    (`sample_clnums`), and the legacy `pmaps` merge.
  * `schemas.py`: response models. Addresses and 64-bit values are hex strings (`Hex`, which
    also accepts decimal and `0x` input); `extra="forbid"` everywhere. **No model has an `env`
    field**: `TraceMetaOut` lists the `meta.json` fields it serves.
  * `api.py`: the router.
* **Endpoints** (`/api/v1`): `GET /health`, `/program`, `/arch`, `/pmaps`, `/traces` (each with
  `parent`, `start_clnum`, `minclnum`/`maxclnum`, thread count, `finished`), `/traces/{fork}`
  (plus the recording metadata without `env`), and under `/traces/{fork}/`: `registers?clnum=`,
  `memory?clnum=&address=&length=` (≤ 1 MiB), `instructions?clnum=&before=&after=`,
  `clnums?clnum=&types=&limit=`, `changes?address=&type=&start=&end=&cscale=&clnum=`,
  `strace`, `timeline`, `threads`. `tid` is accepted on `registers`, `instructions`, `clnums` and
  `changes`.
* **Docs:** `docs/reference/server.md`, `docs/api.md`, the `qira` package docstring and
  `zensical.toml`.

### Deviations from the plan

* `/clnums` takes `clnum` (plus `types`, `limit`), not `address`. The legacy `getclnum` it
  replaces returns the records *of a clnum*, filtered by type. §4's table said `address=`; it is
  updated.
* `/changes` takes `start`/`end` for the legacy `cview` window and `clnum` for the focus the
  thinning keeps; `cscale` as before.
* **`tid` on a one-thread trace:** qiradb matches nothing for a `tid` on a trace without a
  `_tidmap` (format 1). The services resolve it: that trace's own thread id means "the whole
  trace", and a tid the trace does not have is a 422 (`resolve_tid`).
* `GET /traces/{fork}` (detail) is extra; the UI will want the recording parameters.

No custom code replaces a library. The services are a port of the legacy query logic.

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv run --env-file .env pytest -q                    # 417 passed (376 after Task 22), 1 warning (I13)
uv run ruff check src tests && uv run mypy          # clean
uv run --group docs interrogate -c pyproject.toml src/qira   # 100%
uv run --group docs zensical build --strict         # no issues
```

| Done-when criterion | Test | Result |
|---|---|---|
| Every read endpoint answers on `loop` as `qira.core` does (golden fixture, `queries.json`) | `tests/unit/test_server_api.py`: registers and memory at every golden clnum against `Trace` and `queries.json`; instructions (address, size, text, depth, slice); clnums; changes; strace; timeline; threads; pmaps; program/arch; traces list/detail | pass (38 tests) |
| … on `threads` | `tests/functional/test_server_rest.py::test_threads_endpoint_and_tid_queries` (thread count, per-thread registers and instructions with `tid`, another thread's clnum is empty) | pass |
| Plugin trace of `loop`: registers, memory, instructions at several clnums equal `Trace` | `…::test_loop_answers_as_core_does` | pass |
| The spec validates | `…::test_openapi_document_validates` (openapi-spec-validator) | pass |
| No response carries `env` | `test_server_api.py::test_env_is_never_served`: the trace's meta.json gets `SECRET_TOKEN=hunter2…`; no response contains the name, the value or an `env` key, and the OpenAPI `TraceMetaOut` has no `env` | pass |
| 404 for an unknown fork, 422 for bad parameters | `::test_unknown_trace_is_404` (5), `::test_bad_parameters_are_422` (8), `::test_tid_parameter_reaches_the_query` | pass |

The golden `threads` fixture the plan mentions does not exist: `threads` is traced live in the
functional test, as in Task 16.

## Not verified

* A browser or a real HTTP client against `uvicorn`. Everything runs in-process through
  `TestClient`. `qira-core serve` arrives in Task 21.
* The latency of `/instructions` on a large trace: the first call computes the whole flow/depth
  analysis (cached afterwards; recomputed when a live trace grows). Task 20's `TraceWatcher` is
  the place to precompute it.

## For later tasks

* Task 27 adds the action endpoints to `api.py`/`services.py` and the `RunManager` to the app
  state. Task 21 calls `services.*` from the Socket.IO handlers.
* `ServerState.forget(fork)` is there for `DELETE /traces/{fork}`.
