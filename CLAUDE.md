# QIRA fork: modernisation

Goal: run QIRA (timeless debugger) on Debian 13.
Scope: recording Linux and Windows binaries. Other arches/features are out of scope unless asked.

## Current state
- Code is upstream QIRA 1.4 ported to Python 3 (Task 1): a uv project (`pyproject.toml`, `uv.lock`),
  installed as package `qira`: `src/qira/` (new code) and `qira.legacy` (mapped from middleware/,
  static2/, web/); the trace database is the workspace member `qiradb` (`qiradb/`, Task 13). Tracer:
  QEMU 11.1 TCG plugin (`tracers/qemu-plugin/`, Task 5), built with Meson and data-driven across
  i386/x86_64/arm/aarch64/mips/mipsel/ppc/riscv64 (Task 12; layout from `core/arch.py`, mips has no
  readable registers so it records I/L/S + pc only). Fork/replay (Task 15): `qira fork RUN CLNUM`
  re-runs a trace (setarch -R + -seed, syscalls replayed from `<id>_replay`) and applies `_mods`;
  a guest fork() gets its own trace. Threads (Task 16): per-vCPU plugin state, `<id>_tidmap` +
  `<id>_threads.jsonl`, meta.json format 2; qiradb/core take a `tid`. Build it with
  `meson setup tracers/qemu-plugin/build tracers/qemu-plugin && meson compile -C tracers/qemu-plugin/build`.
- Traced programs get a minimal environment (`core/tracers/guest_env.py`): only system variables,
  plus `QIRA_TRACE_ENV` names and `qira trace --env`; it is stored in meta.json, so never pass
  the whole shell environment (UPGRADE.md A10).
- Settings (Task 18): `qira.config.Settings` (pydantic-settings, flat, frozen; option > env > `.env` >
  default; `qira config show` prints values and sources). Pass `Settings` around; never read
  `QIRA_*` from `os.environ` directly. CLI: package `src/qira/cli/` (one module per command group,
  registered in `cli/main.py`; build settings with `cli.common.load_settings`).
- Server (Stage 2, Tasks 22/19/27/20/21/28, stacked branches): `qira` is one click CLI (`run`,
  `serve`, `trace`, `fork`, …; `qira BINARY` = `qira run`; `qira-core` an alias until Task 6).
  `src/qira/server/`: FastAPI `create_app` (REST `/api/v1`, WebSocket `/api/v1/ws`, `TraceWatcher`),
  services shared with the temporary Socket.IO adapter for `web/` (`create_asgi_app`); runs go
  through `core/runs.py` `RunManager`, `--server` through `core/tracers/socat.py`. Rewrite a trace
  file only with `log.replace_file` (qiradb memory-maps logs; in-place rewrites crash readers).
- API reference: `docs/api.md` indexes one mkdocstrings page per package in `docs/reference/`;
  add a page when a package lands (e.g. `qira.server`). The site builds with Zensical
  (`zensical.toml`; `uv run --group docs zensical build --strict`); docstring gates: interrogate
  fail-under 95 and ruff `D` (google) for src/.
- Don't run install.sh: it targets Ubuntu 16.04 and uses sudo.
- Legacy reference: podman image qira-legacy. You can't run it; reference output is in samples/legacy/.
  Ask me to run anything else against it.
- Work queue: UPGRADE.md "Task queue". When asked to do Task N, follow its rules there.
  Linux first (user, 2026-12-11): Stage 2 (server, Docker deployment, interactive user test),
  the Python 2 residue, Task 6, Task 4, then Stage 3 (UI); Windows under Wine (Tasks 17, 24) is
  deferred until QIRA on Linux is complete.
- Clean break: the modernized QIRA keeps no legacy code. `qira.legacy` only bridges the gap and is
  deleted in Task 6; don't build new features on it. Overall order: the table at the top of UPGRADE.md.

## Rules
- Python 3 only; use uv (`uv sync`, `uv run pytest`, `uv run qira …`). The env is `.venv/`.
- Dev shell: devenv (`devenv.nix`) + direnv (`.envrc`). Settings (`QIRA_*`) live in `.env` (template `.env.example`);
  your commands don't go through direnv: prefix them with
  `export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_TOOL_DIR=$TMPDIR/uv-tools UV_PYTHON_DOWNLOADS=never`
  and use `uv run --env-file .env …`.
- Sandbox: `/tmp/qira_logs` and `/tmp/qira_asm` are writable (the tracer's fixed paths). A server and its
  client must run in the same command. Status, open issues and assumptions: top of UPGRADE.md.
- Work on feature branches off develop. You commit; I push.
- Shelf-ware first: use established, maintained tools and libraries for development and testing.
  Write custom code or libraries only when absolutely necessary, and say why in the commit or report.
- Tests: every change adds unit tests, and functional tests for planned behaviour; mark each test
  `unit`, `functional` or `ui` (UPGRADE.md "Testing strategy"). `uv run pytest -m unit` is the quick run.
- Agents in `.claude/agents/`: shelfware-auditor, cleanup-steward, test-author, trace-verifier,
  plan-steward, docs-author ([docs/ai-tooling.md](docs/ai-tooling.md)).

## Layout
- middleware/: legacy Python backend (Flask + Socket.IO; `python -m qira.legacy.qira`), deleted in Task 6
- qiradb/: the trace database (C++ + Cython), its own distribution (uv workspace member, standalone
  wheel: `uv build --package qiradb`); `qiradb/tests/` is the conformance suite every backend must pass
- tracers/qemu-plugin/: QEMU TCG plugin tracer (libqira.so); tracers/qemu/: legacy QEMU fork tracer
- tracers/pin/: Intel PIN tracer
- web/: browser UI on port 3002
- tests/: pytest suite, split by level into tests/{unit,functional,ui}/; shared fixtures and the
  compare_traces.py tool at tests/, data in tests/fixtures/ (markers unit/functional/ui)
- docker/: images for Debian 13 and Ubuntu 26.04 (build.sh, test.sh)
