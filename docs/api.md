# API reference

The reference is generated from the docstrings (Google style) of the modern code by
[mkdocstrings](https://mkdocstrings.github.io/), one page per public package:

| Page | Package | What it covers |
|------|---------|----------------|
| [qira](reference/qira.md) | `qira`, `qira.config`, `qira.cli` | Settings (`QIRA_*`) and the `qira` command line (`run`, `serve`, `trace`, …). |
| [qira.core](reference/core.md) | `qira.core` | Architectures, binaries, the change log, `meta.json`, threads, trace queries and analyses, background runs (`RunManager`). |
| [qira.core.static](reference/static.md) | `qira.core.static` | The static analyser: disassembly, functions, blocks, names. |
| [qira.core.tracers](reference/tracers.md) | `qira.core.tracers` | Tracer backends: the QEMU plugin (blocking and asyncio), fork/replay, the traced program's environment, the socat server. |
| [qira.server](reference/server.md) | `qira.server` | The FastAPI server: `create_app`, the `/api/v1` endpoints, their response models and query services. |
| [qiradb](reference/qiradb.md) | `qiradb` | The trace database (`PyTrace`), from its type stub. |

The REST API's own OpenAPI document is served at `/api/v1/openapi.json` (interactive docs at
`/api/v1/docs`). The legacy backend (`qira.legacy`:
`middleware/`, `static2/`, `web/`) is not documented: Task 6 removes it.

Build the site with `uv run --group docs zensical build --strict` (config `zensical.toml`, output
in `site/`); preview it with `uv run --group docs zensical serve`.
