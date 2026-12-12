# QIRA Upgrade Plan

This document describes how QIRA moves from its current state (v1.4, Ubuntu 14.04/16.04 era) to a
modern, supported stack that runs on current Linux distributions and in Docker, and that can trace
both **Linux** and **Windows** binaries.

The modernized QIRA is a **clean break**: Python 3 only, new code in `src/qira/`, and no legacy
code left at the end (the ported legacy code, `qira.legacy`, only bridges the gap until its
replacements exist). The work is done in this order; each step must leave the project usable:

| Order | Step | Scope | Depends on |
|-------|------|-------|------------|
| 1 | Task 5 | Minimal QEMU plugin tracer (x86_64) — **done** | Task 3 |
| 2 | Task 2 | Compare the plugin's traces with the legacy capture — **done** | Task 5 |
| 3 | Stage 0 | Baseline, golden traces, repo hygiene, CI (Tasks 8–9) — **done** | — |
| 4 | Stage 1 | **Core** for Linux: full QEMU plugin tracer (1A), qiradb build + conformance suite (1C), Python 3 core package (1D), multithreaded programs (1E) — **done** (Tasks 10–16; 1A has no legacy throughput figure). The Windows part (1B) is **deferred**: order 12 | 0 |
| 5 | Stage 2 (server) | **Server**: pydantic-settings + click CLI (18), run manager + socat successor (22), REST API (19, 27), WebSocket (20), a temporary Socket.IO adapter that keeps `web/` working (21), the `qira` cut-over (28) — **done** (stacked branches, not merged yet) | 1 |
| 6 | Stage 2 (deployment) | **Docker** deploys QIRA and its attached systems (compose, operating guide; Task 23) and the **interactive user-perspective test** (Task 29), then the user runs it (**U1**) | Tasks 28, 23 |
| 7 | Tasks 7, 25, 26 | Port the remaining Python 2 code that is kept: angr tracer (7), concrete executor on claripy (25), IDA plugin, CTF scripts, autogen (26) | Stage 2 (Task 28) |
| 8 | Task 6 | **Remove the legacy code** (everything but `web/` and the adapter) | Stage 2, Tasks 7, 25, 26 |
| 9 | Task 4 | Install on Debian 13 (`install.sh`: uv tool + QEMU + plugin) for the modern stack | Task 6 |
| 10 | Stage 3 | **Update the UI**: React + TypeScript on the v1 API (Tasks 30–32), refined while the user tests (**U2**); removes `web/` and the adapter. **QIRA on Linux is then complete** | 2, Task 6 |
| 11 | Stage 4 | qiradb rewrite in Rust (PyO3), optional | 1C (conformance suite) |
| 12 | Stage 1B — **deferred** | Windows under Wine: spike (Task 17), PE modules (Task 24, only on a go) | the user resuming Windows; Stage 3 |
| 13 | Stage 5 | Windows-native tracer (DynamoRIO) | 1, 2; Task 17's result |

**Shelf-ware first.** Development, testing and the product itself use established, maintained
tools and libraries (PyPI, Debian 13, nixpkgs, GitHub Actions) wherever one does the job. Custom
code or libraries are written only when nothing maintained fits, and the task report says why.
The `shelfware-auditor` agent (`.claude/agents/`) checks the repo for custom code that should move
to such tools; [docs/ai-tooling.md](docs/ai-tooling.md) lists the agents and AI tooling for the repo.

Optional improvements that are not required for the upgrade (AI assistance, the C++/nanobind
modernization of qiradb, debugger integrations, other tracers and reverse-engineering toolkits, …)
are listed in [TODO.md](TODO.md).

Tasks are listed in the [Task queue](#task-queue-debian-13-track); stages have their own sections
(§2–§7). Tasks 1–3, 5 and 8–16 are done and merged; Task 18 is done on its branch.
**Stage 0 and Stage 1 (Linux) are complete.** The user decided on 2026-12-11 to finish QIRA on
Linux first: **Stage 2** is under way (Task 18 done, **Task 22** next); Windows (Stage 1B, Tasks 17 and 24) is
deferred.

---

## Status, open issues and assumptions (updated 2026-12-12)

### Done so far

All merged into `develop` (`chore/docs-update` on 2026-12-11) except the Stage 2 server tasks.
Task 18 is on `feature/server-config-cli`; Tasks 22, 19, 27, 20, 21 and 28 are **stacked
branches** (the user's choice of 2026-12-12 for doing them in one session), each branched from
the one before: `feature/server-socat` → `feature/server-rest` → `feature/server-rest-actions` →
`feature/server-ws` → `feature/server-socketio-adapter` → `feature/server-cutover`. Merge them in
that order. Details and verification are in the task reports.

| What | Branch | Result |
|------|--------|--------|
| Task 1: Python 3 port | `feature/py3-middleware` | The legacy middleware, qiradb (Cython 3, C++17, built by `setup.py`) and static2 run on Python 3.13; Flask-SocketIO 5 + socket.io client 4.8; uv project (`pyproject.toml`, `uv.lock`), `uv tool install .` works. [Report](docs/tasks/1-py3-middleware.md). |
| Dev environment | `feature/py3-middleware` | devenv (`devenv.nix`) + direnv (`.envrc`), `QIRA_*` settings in `.env` (template `.env.example`). |
| Sandbox | `feature/py3-middleware` | `/tmp/qira_logs` and `/tmp/qira_asm` are writable from Claude's sandbox; QIRA empties/truncates them instead of deleting them (they are mount points there). |
| Task 1 follow-ups | `feature/task1-followups` | `./qira` failed to start on the Nix Python (Pillow needs the system `libz.so.1`; fixed by importing `zlib` first). Legacy bugs fixed: `doanalysis` arguments, `--server` starting a second server, `--flush-cache` running `rm -rf /tmp/qira*`, `os.fork()` from the threaded server (now `subprocess` + a thread for socat), the global `/tmp/qira_binary` symlink. Installed copies look for the tracer in `${XDG_DATA_HOME:-~/.local/share}/qira/tracers` (was I4). The legacy code is the package `qira.legacy` under `src/qira/` (was I6). [Report section](docs/tasks/1-py3-middleware.md#follow-ups-on-featuretask1-followups). |
| Web UI fix | `feature/ui-fix` | The UI showed no registers, instructions, memory or data changes since the socket.io 4 update: each client module opened its own connection and the replies went to the wrong one. One shared socket in `early.js` fixes it (was I8; checked by the user in a browser). |
| UI test | `feature/ui-fix` | `tests/ui/test_ui.py` drives the UI in headless Firefox with Selenium; `tests/ui_check.py` inspects a running server (JS errors, pane text, screenshot). |
| Task 3: tracer assessment | `feature/tracer-assessment` | **Decision proposed: replace the tracer with a QEMU TCG plugin, pinned to QEMU 11.1.x** (plugin API 7); do not rebase the QEMU 2.5.1 fork. Development uses nixpkgs `qemu-user` 11.1.2 (plugins on); `install.sh`/Docker build QEMU from source, since Debian 13's `qemu-user` is static and cannot load plugins. A spike plugin reproduces the legacy `(clnum, pc, size)` sequence of `loop` exactly. [Assessment](docs/tracer-assessment.md), [report](docs/tasks/3-tracer-assessment.md). |
| Task 5: QEMU plugin tracer | `feature/qemu-plugin-tracer` | `tracers/qemu-plugin/qira.c` (`libqira.so`) traces x86_64 live in upstream QEMU 11.1.2; the middleware (`qira_program`) runs `qemu-x86_64 -plugin …` and the legacy UI works unchanged. Its `(clnum, pc, size)` sequence for `loop` equals `samples/legacy/0`. Writes trace/asm paths from plugin args, which **fixes I1**. No `R` records, fewer `W`/`L`, no kernel writes/fork yet (Stage 1A). ~324k insn/s. [Report](docs/tasks/5-qemu-plugin-tracer.md). |
| Testing levels | `feature/testing-and-tooling` | Every test is marked `unit`, `functional` or `ui` (`--strict-markers`); `pytest-cov` added; see [Testing strategy](#testing-strategy). geckodriver comes from the devenv shell (nixpkgs) instead of a Selenium Manager download. |
| Docker | `feature/testing-and-tooling` | `docker/Dockerfile` builds the Python 3 port with upstream QEMU 11.1.3 + `libqira.so` on `debian:13` (default) and `ubuntu:26.04`; `docker/build.sh`, `docker/test.sh`. Linted with hadolint; built later by the user (see "CI / Docker build fixes"). |
| Agents | `feature/testing-and-tooling`, `feature/stage0-ci` | `.claude/agents/`: `shelfware-auditor`, `cleanup-steward`, `test-author`, `trace-verifier`, `plan-steward`, `docs-author` ([docs/ai-tooling.md](docs/ai-tooling.md)). |
| Task 2: trace comparison | `feature/trace-compare-loop` | `tests/compare_traces.py` diffs two trace dirs; the plugin reproduces `loop`'s main-binary instruction stream **exactly** (149 `I` records, identical normalised sequence). Every other difference vs `samples/legacy/` is expected (libc/QEMU version, ASLR, paths) or a known Stage 1A gap (`R` records, full `W`, library `_base`, syscall names, `_env`, `_asm`); no port bug. [Report](docs/tasks/2-trace-compare-loop.md). |
| Task 8: Stage 0 CI & packaging | `feature/stage0-ci` | ruff (lint+format) + mypy + pre-commit gates; GitHub Actions (`.github/workflows/ci.yml`) replacing Travis; the suite moved to `tests/{unit,functional,ui}/`. [Report](docs/tasks/8-stage0-ci.md). |
| Task 9: Stage 0 golden fixtures | `feature/stage0-ci` | `compare_traces.py export` (JSON query export); committed golden fixtures for `loop` (plugin capture) and `hello_trace` (i386) under `tests/fixtures/golden/`, checked by `tests/functional/test_golden.py`. Autogen binaries blocked on Task 7 / podman. [Report](docs/tasks/9-stage0-golden.md). |
| docs-author agent | `feature/stage0-ci` | Agent + opt-in `docs` dep group (mkdocs + mkdocstrings + interrogate) that autogenerates the `src/qira` API reference and tracks docstring coverage; `mkdocs.yml` + `docs/` scaffold. |
| Task 10: core foundation (Stage 1D pt) | `feature/core-foundation` | `src/qira/core` spine — `log.py`, `arch.py` (frozen descriptors unifying the four scattered legacy arch sources; no runtime mutation), `models.py` (pydantic, incl. `TraceMeta`/`<id>.meta.json`), `db.py` (qiradb wrapper reading `meta.json`), `tracers/{base,qemu_plugin}.py`, `config.py`, and the `qira-core trace` CLI. [Report](docs/tasks/10-core-foundation.md). |
| Task 11 (partial): tracer sidecars & memory fidelity (Stage 1A) | `feature/tracer-x86-records` | Plugin now resolves syscall names + writes `<id>_syscalls.jsonl`; tracks library mmaps and dumps the `_env` region into `<id>_base`; records kernel-written buffers as `S` changes; writes a per-run `<id>_asm`. |
| Task 11b: x86_64 register fidelity (Stage 1A) | `feature/tracer-registers` | x86_64 register layout widened to 30 slots (eflags + segment selectors + fs/gs base) in `core/arch.py`; the plugin diffs the full set and writes `rip` as the current pc every instruction (`fetch_registers(N)[rip] == pc[N]`). `R` records are derived in the new `core/regaccess.py` from capstone `regs_access` and folded into the log (reads the instruction bytes via `_base`); the same pass fills `<id>_asm` from capstone when the plugin (nixpkgs qemu, no disassembler) leaves it empty. Fixed a PIE `_base` load-bias bug. Golden `loop/` refreshed; gap assertions inverted. **`EFLAGS` holds only the non-lazy bits — the plugin API cannot read QEMU's lazy arithmetic condition codes** ([report](docs/tasks/11b-tracer-registers.md)). |
| Task 12: multi-arch tracer (Stage 1A) | `feature/tracer-multiarch` | One plugin traces i386, x86_64, arm, aarch64, mips, mipsel, ppc and riscv64. `core/arch.py` is the single source of the register layouts; `tools/gen_plugin_arch.py` and `tools/gen_syscall_tables.py` generate the plugin's `arch_layout.h` and `syscalls_<arch>.h` (unit tests catch drift). The plugin build moved to **Meson**; Docker `QEMU_TARGETS` widened to all eight; per-arch golden fixtures. mips exposes no registers through the plugin API (I/L/S + pc only). **Docker build not run yet** (podman). [Report](docs/tasks/12-tracer-multiarch.md). |
| CI / Docker build fixes | `fix/build-ci` | GitHub Actions `ui` job uses `setup-firefox@v1` + `setup-geckodriver@latest`; the Docker `test` stage installs QEMU's glib runtime deps; two tests made robust to a non-editable, `QIRA_TRACER_DIR`-set image. The Docker image builds and the UI runs end-to-end (user-verified in a browser). |
| Task 13: qiradb wheel + conformance (Stage 1C) | `feature/qiradb-conformance` | qiradb moved from `middleware/qiradb/` to **`qiradb/`**, its own distribution (uv workspace member, setuptools + Cython; the root `setup.py` is gone) with a **reproducible** wheel (`uv build --package qiradb`). Docker `qiradb-build` stage, whose wheel `app-build`/`test` install; CI `qiradb-wheel` job on 3.12/3.13/3.14. **Conformance suite** `qiradb/tests/` (43 tests; `QIRA_DB_BACKEND` selects the backend): API rules, Hypothesis logs vs. a reference model, golden logs, growing logs, pytest-benchmark + peak RSS; C++ baseline in `qiradb/benchmarks/`. `core/db.py`: waits for the **whole** log (it returned half-indexed past 1M records), empty logs, unsupported `format_version` rejected. **Docker build not run yet** (podman). [Report](docs/tasks/13-qiradb-conformance.md). |
| Web static serving fix | `fix/web-static-serving` | `serve()` uses Flask `send_file`, fixing large static files truncating under the dev server (`NS_ERROR_NET_PARTIAL_TRANSFER`, the blank Docker UI) and fonts served as `text/html`. Superseded by the Stage 2 FastAPI server. |
| IDA-bridge WS host fix | `fix/ida-ws-host` | `web/client/ida.js` derived the IDA socket from `ws://localhost:3003`, so the bridge failed when the UI was viewed on any other host (I11); it now uses `window.location.hostname`. |
| Task 14: core package — rest (Stage 1D) | `feature/core-rest` | `core/binary.py` (`identify` → `BinaryInfo`; ELF via `core.arch`, PE/Mach-O via **LIEF**), the `core/static/` package (Python 3 / capstone 5 port of `static2`, `Arch`-driven, JSON name cache, no BAP/pickle), `core/analysis.py` (the five kept analyses as pure functions), and `core/program.py` + `core/trace.py` + `TraceStore` — **no constructor threads**, no `/tmp/qira_binary` symlink, no `tregs`; the `qira_asm_file` ordering bug is designed out. `qira info`/`qira show` CLI. A REPL opens a trace through `qira.core` and gets registers/memory/instructions/syscalls, checked against `golden/loop/queries.json`. [Report](docs/tasks/14-core-rest.md). |
| Task 15: fork/replay (Stage 1A) | `feature/tracer-fork` | **Fork-at-clnum** works again on the plugin: a deterministic re-run (`setarch -R` + a `-seed`, argv/env/cwd recorded in `meta.json`) whose syscalls are answered from the parent's new `<id>_replay` record through QEMU's syscall filter until the fork point; `<child>_mods` is applied there with the register/memory write APIs. A guest `fork()` gives the child process its own trace (`parent_id` in the header). `exit_group` and more kernel writes (`readv`, time, `wait4`, …) are recorded. `QemuPluginBackend.fork_at`, `qira-core fork RUN CLNUM --reg/--mem`. Instruction-level nondeterminism (`rdtsc`) is not replayed. [Report](docs/tasks/15-tracer-fork.md). |
| Task 16: multithreaded programs (Stage 1E) | `feature/threads` | The plugin keeps per-thread state in a per-vCPU scoreboard and serializes record writes under one lock; every record carries its own thread's clnum (so a threaded log has late, out-of-order records). New sidecars `<id>_tidmap` (thread per clnum) and `<id>_threads.jsonl` (spawn/fork/exit); `meta.json` `format_version` 2. qiradb: per-thread register history, `fetch_tid`, `get_threads`, `tid` filters, late records indexed by clnum (+ conformance). Core: `ThreadInfo`, `Trace.threads()`, `tid` on queries and `analyse`, per-thread `R` records. A guest fork child now copies exactly the history up to the fork. API/UI parts are Stages 2/3. [Report](docs/tasks/16-threads.md). |
| Task 18: settings + CLI package (Stage 2) | `feature/server-config-cli` | `qira.config.Settings` (pydantic-settings, flat, frozen) replaces `QiraConfig`; precedence option > environment > `.env` > default; every A3 name kept (`QIRA_STATIC_CACHE_DIR` → `cache_dir`, `QIRA_WEB_PORT` → `port`); server fields `host` (IP address or host name), `port`, `socat_port` (+`fork_port`), `with_static`, `cors_origins`, `log_level`, `max_runs`. `src/qira/cli/` package (`qira.cli.main:main`) with `--env-file`, `config show [--json]` (value + source) and `clean` (replaces `--flush-cache`). [Report](docs/tasks/18-server-config-cli.md). |
| Task 22: run manager + socat successor (Stage 2) | `feature/server-socat` | `QemuPluginBackend.start`/`start_fork` → `RunHandle` (asyncio; `trace()`/`fork_at()` are blocking wrappers); trace ids reserved with `O_EXCL` and guest-fork children found by header lineage, so concurrent runs are safe; a program that dies of a signal gets its log header rebuilt (the plugin writes it only at a normal exit). `core/runs.py` `RunManager` (stdin, output listeners with backlog, `max_runs`, kill, shutdown); `core/tracers/socat.py` `SocatServer` (socat port: a run per connection; fork port: queued forks); `qira-core trace --server`; `interact` fixture. Stacked branches from here to Task 28 (the user's choice). [Report](docs/tasks/22-server-socat.md). |
| Task 19: REST API, read endpoints (Stage 2) | `feature/server-rest` | `src/qira/server/`: `create_app(settings)` (lifespan opens the program and trace store; no globals), `ServerState` (lazy, kept-open traces; analysis cached per maxclnum), `services.py` (the legacy query logic on `qira.core`, shared with the Task 21 adapter), `schemas.py` (hex-string addresses; no `env` anywhere, A10). `/api/v1`: health, program, arch, pmaps, traces, trace detail, registers, memory, instructions, clnums, changes, strace, timeline, threads, with `tid`. OpenAPI validated. [Report](docs/tasks/19-server-rest.md). |
| Task 27: REST API, actions (Stage 2) | `feature/server-rest-actions` | `POST/GET /runs`, `POST /runs/{id}/kill`, `POST /traces/{fork}/fork` (legacy `pending` edits, `registers`/`memory`, stdin `empty`/`pipe`/`fork_port`), `DELETE /traces/{fork}`, `navigate`, `slice`, `analysis`, and the `/static/*` endpoints (only with `QIRA_WITH_STATIC`; Graphviz in a temp dir, 503 without it). Services in `server/actions.py` and `server/static.py`; the app owns a `RunManager` and, for `--server`, the socat server. Graphviz is not installed on the host (`sudo apt-get install graphviz`). [Report](docs/tasks/27-server-rest-actions.md). |
| Task 20: WebSocket (Stage 2) | `feature/server-ws` | `/api/v1/ws`: pydantic discriminated-union envelopes both ways (`subscribe`/`unsubscribe`/`run.stdin`; `trace.added/removed/updated`, `strace.append`, `timeline.updated`, `analysis.ready`, `pmaps.updated`, `thread.spawned/exited`, `run.started/stdout/exited`, `error`); `Hub` (per-client queues, follows every run through `RunManager.add_listener`); `TraceWatcher` lifespan task replaces `mwpoll`. **Fixed a SIGBUS:** finished logs were rewritten in place under qiradb's memory map; now `log.replace_file` (atomic rename) and the server reopens a replaced log. [Report](docs/tasks/20-server-ws.md). |
| Task 21: Socket.IO adapter (Stage 2) | `feature/server-socketio-adapter` | `server/legacy_socketio.py`: python-socketio ASGI in front of FastAPI, namespace `/qira`, a handler for every event `web/` emits (plus `forkat`/`doslice`/`doanalysis`; `navigateiaddr` is a no-op notification) on the shared services; legacy pushes from the hub; `/hasstatic`, `/gettagsa`, `/gettagss`, `/dot`; `web/` through a `StaticFiles` subclass that keeps the legacy module wrapping. `create_asgi_app`, `qira-core serve`. `test_ui.py` passes against it (synthetic and live plugin trace). Names/tags need only a program, as in legacy. [Report](docs/tasks/21-server-socketio-adapter.md). |
| Task 28: `qira` cut-over (Stage 2) | `feature/server-cutover` | One click CLI `qira` (`run`, `serve`, `trace`, `fork`, `info`, `show`, `clean`, `config`; `qira-core` an alias until Task 6). `qira run BINARY` (or `qira BINARY`, via `QiraGroup`) empties the trace dir unless `--keep-runs`, serves the full app with uvicorn and traces run 0 on the terminal, or with `--server` per socat connection; `--gate-trace` reaches the plugin (`gate=`, recorded in meta.json); the legacy option names are aliases; with a server already on the port it only traces into the shared dir. `python -m qira` is the new CLI; the legacy launcher is only `python -m qira.legacy.qira`. Nothing under `src/qira` imports `qira.legacy`. [Report](docs/tasks/28-server-cutover.md). |
| Dependabot | `chore/dependabot` | `.github/dependabot.yml`: weekly version-update PRs against `develop` for uv (the workspace `uv.lock`), docker (`docker/`), github-actions and pre-commit. GitHub reads it from the default branch, so it takes effect once merged into `master`. |
| Minimal trace environment | `feature/trace-env` | The user's decision on the Task 15 question: a traced program gets only the system's variables (`core/tracers/guest_env.py`: `PATH`, `HOME`, `USER`, `LANG`, `LC_*`, `TERM`, `TZ`, `TMPDIR`, …), plus the names in `QIRA_TRACE_ENV` and `qira-core trace --env NAME=VALUE`, so shell secrets never reach `meta.json` or `_env` (A10). [Task 15 report, question 1](docs/tasks/15-tracer-fork.md#open-questions-for-the-user). |
| Cleanup and docs | `chore/docs-update` | Dropped the orphan PhantomJS script `tests/load_page.js` and the unused `plugin_so` fixture; fixed stale notes in `.env.example`, `qiradb/README.md` and the golden-fixture README; docstrings in `src/qira` at 100% (interrogate) and one API reference page per package (`docs/api.md` → `docs/reference/*.md`). The user approved the docstring gates (interrogate `fail-under` 95, ruff `D` with the google convention for `src/`, in CI and pre-commit) and the move from mkdocs-material to **Zensical** (`zensical.toml`; `uv run --group docs zensical build --strict`), which fixes I15. |

Tests: `uv run --env-file .env pytest -q` → **515
passed** (`tests/` and `qiradb/tests/`; 4 `ui`) on `feature/server-cutover`. Build the plugin in the devenv shell with
`meson setup tracers/qemu-plugin/build tracers/qemu-plugin && meson compile -C tracers/qemu-plugin/build`.
`./qira run BINARY` (or `./qira BINARY`) runs on the new stack (Task 28): it traces with the plugin
on every arch that has a layout (i386, x86_64, arm, aarch64, mips, mipsel, ppc, riscv64; Task 12)
and serves the legacy UI through the Socket.IO adapter, the REST API (`/api/v1`, OpenAPI) and the
WebSocket (`/api/v1/ws`); `--server` traces once per socat connection. Forks are made with
`qira fork RUN CLNUM` or `POST /api/v1/traces/{fork}/fork` (the `web/` UI has no fork control,
I16). `qira serve` serves existing traces; `qira trace`/`info`/`show`/`config`/`clean` as before.
The legacy launcher is only `python -m qira.legacy.qira`.

### What is next

The order is the table at the top of this file. Done: Tasks 1–3, 5, **Stage 0** (8–9) and
**Stage 1 for Linux** (Tasks 10–16: core foundation, x86_64 fidelity 11 + 11b, multi-arch tracer,
qiradb wheel + conformance, core package, fork/replay, threads), all merged into `develop`, and
**Stage 2, server** (Tasks 18, 22, 19, 27, 20, 21, 28), on branches waiting to be merged.
The Docker stages (Task 13's `qiradb-build`, Task 12's widened `QEMU_TARGETS`/Meson build) still
have to be built by the user.

**Start here next session** (state of 2026-12-12):

* The user merges, in this order: `feature/server-config-cli` (18), `feature/server-socat` (22),
  `feature/server-rest` (19), `feature/server-rest-actions` (27), `feature/server-ws` (20),
  `feature/server-socketio-adapter` (21), `feature/server-cutover` (28). Then `uv sync` once, so
  `.venv/bin/qira` is the new CLI. If the merges have not happened yet, Task 23 branches from
  `feature/server-cutover` (stacked, as for Tasks 22–28).
* Task 23 needs from the user: build the current images once (`docker/test.sh`, I5) and answer
  open question 6 (one `qira` service or several). Claude cannot run docker. The runtime image
  also needs `graphviz` (Task 27).
* Small open items Stage 2 left (none blocks Task 23): I17 and I18 (ruff format of `arch.py`, lint
  of `src/qira/core/tracers/`) as one small commit; I12 (a Firefox profile preference in
  `test_ui.py`); the plugin's missing final header on a fatal signal (the backend repairs it;
  Task 22 report); analysis of very large live traces is recomputed in full (Task 20 report).

**Linux first** (the user's decision of 2026-12-11): finish QIRA on Linux before other functions.
Windows under Wine (Tasks 17 and 24) is deferred to the end of the queue. Next:

1. ~~Merge `chore/docs-update` into `develop`~~ (done by the user on 2026-12-11).
2. **Stage 2, server:** ~~Task 18 (settings + CLI package)~~ (done) → ~~22 (run manager, socat successor, the
   `interact` fixture)~~ (done) → ~~19 (REST read API)~~ (done) → ~~27 (REST actions)~~ (done) → ~~20 (WebSocket)~~ (done) → ~~21 (Socket.IO
   adapter for `web/`)~~ (done) → ~~28 (`qira` cut-over to the new server)~~ (done).
3. **Stage 2, deployment:** Task 23 (Docker compose deployment and `docs/deploy.md`; the user
   builds and runs it) → Task 29 (the interactive user-perspective test: manual procedure plus
   automated session tests) → **U1**, the user runs the interactive test on the compose stack.
4. **Tasks 7, 25, 26** (Python 2 residue), then **Task 6** (remove the legacy code) and **Task 4**
   (`install.sh`).
5. **Stage 3** (Tasks 30–32, the new UI) with **U2**, the user's test rounds and sign-off. Then
   QIRA on Linux is complete; Stage 4 (Rust qiradb) is optional, and Windows (Stage 1B, then
   Stage 5) resumes when the user says so.

Carried over from finished tasks (not blockers):

* **Task 16:** fork-at-clnum replay of a multithreaded trace is not deterministic (thread scheduling
  is not recorded); the replay stops at the first syscall mismatch and continues live.
* **Task 15:** forking works through `qira fork`, `POST /api/v1/traces/{fork}/fork` and the
  adapter's `forkat` (Tasks 27/21); the legacy server's `forkat` still raises (it is not on any
  user path since Task 28). The `web/` UI has no fork control (I16), so until Stage 3 a fork is
  made with `qira fork` or the REST API. No API response carries a trace's `env` (A10, tested in
  Task 19).
* **Task 12:** capstone's `regs_access` covers x86/arm/aarch64 only, so mips/ppc/riscv64 get no `R`
  records; the QEMU mips target exposes no registers through the plugin API, so mips records
  I/L/S and the pc only (see the Task 12 report).
* **Task 11b:** `EFLAGS` arithmetic condition codes are not observable through the QEMU 11.1
  plugin register API. Revisit only if the UI needs them.
* **Stage 0:** the libc-matched **legacy** golden captures and the autogen binaries
  `heaptest/test64/echo` need Task 26 (`autogen.py`) or a user podman capture (`loop`, `forktest`
  and `threads` are built from `tests/fixtures/src/` since Tasks 12–16). The orphan
  `tests/load_page.js` was dropped on `chore/docs-update`.

The tracer decision (QEMU TCG plugin, QEMU 11.1.x) was signed off by the user on 2026-11-15.

### Open issues

Fixed issues (I1, I6, I7, I8, I15 and most of I4) were removed from this table; see "Done so far".
I15 (mkdocs-material end of life on 2027-05-05) is fixed: the docs build with Zensical since
2026-12-11 (`zensical.toml`, `uv run --group docs zensical build --strict`).
I1 (tracers hardcoding `/tmp/qira_logs/` and `/tmp/qira_asm`) is gone since the plugin takes `dir=`/`asm=` on every arch (Tasks 5, 12); the legacy `qira-<arch>` binaries that still hardcode them do not exist on the host (I2) and go in Task 6.

| # | Issue | Effect | Handled in |
|---|-------|--------|------------|
| I2 | The legacy tracer does not exist on the host: `tracers/qemu/qira-*` are broken symlinks; the only build is the Ubuntu 16.04 binary in `qira-legacy`. | The plugin traces i386/x86_64/arm/aarch64/mips/mipsel/ppc/riscv64 (Tasks 5, 12) and forks in the core (Task 15), but `--server`/socat are untested against a real tracer and the legacy UI's `forkat` does not work. An installed copy has no tracer (I4). | Task 4 (install QEMU + plugin), Tasks 27/21 (forking on the core), Task 22 (socat successor), Task 23 (Docker). |
| I3 | Claude's sandbox: every command has its own network and PID namespace (a server and its client must run in one command, with a `trap` that stops the server); only `pypi.org`, `files.pythonhosted.org` and `github.com` are reachable (no `cache.nixos.org`, `gitlab.com`, `download.qemu.org`, `deb.debian.org`, `raw.githubusercontent.com`); `$HOME` is read-only; sandbox setting changes need a new session; the `/tmp` paths must exist before the session starts. | Claude cannot change the devenv shell (new Nix packages), or download QEMU tarballs or Debian packages (geckodriver comes from the devenv shell). | Rules 4 and 9. The user adds domains to `~/.claude/settings.json` if a task needs them. |
| I4 | Nothing installs a tracer into `${XDG_DATA_HOME:-~/.local/share}/qira/tracers/`, where an installed copy now looks for it. | `uv tool install .` gives a `qira` that can only open existing traces (`--no-run`). | Task 4 (after Task 6). |
| I5 | `install.sh` still uses Python 2 and `requirements.txt`. `docker/Dockerfile` was rewritten for the port (Debian 13 / Ubuntu 26.04); the user built it after `fix/build-ci`, but not since Task 13's `qiradb-build` stage and Task 12's widened `QEMU_TARGETS`. | The `qira-legacy` image must be built from a commit before Task 1 (e.g. `862c3aa`). The user runs `docker/test.sh` once more and reports the result. | Task 4 (`install.sh`), Task 23 (compose deployment; the user builds it). Wine in the image is deferred with Tasks 17/24. |
| I9 | Claude's commands do not go through direnv, so `uv` and the `.env` settings are not loaded automatically. | Commands must set them explicitly. | Rule 4. |
| I10 | `.venv/` is built against the Nix Python (`/nix/store/…`), which does not search Debian's library paths. | After `devenv update` the next shell entry re-syncs `.venv`; do not mix with a Debian-Python `.venv`. Wheels that link system libraries need care (Pillow → `libz.so.1`, handled in `qira_analysis.py`, checked by `test_startup.py`). | Rule 4. |
| I11 | The legacy UI hardcodes the IDA plugin bridge at `ws://localhost:3003`. When the UI is viewed from another machine (e.g. browsing `devserver-01:3002` from a laptop) `localhost` is the viewer's machine, so it always fails; with no IDA it fails anyway. | Harmless console noise, no IDA data (the main socket.io uses the page origin, so trace data still loads); `ui_check.py` ignores it. | Task 26 ports the IDA plugin, Task 23's `docs/deploy.md` says how to run the bridge on the host; Stage 3 makes the bridge host configurable / optional; TODO.md (IDA integration). |
| I12 | Every pytest run tries to reach `raw.githubusercontent.com` (the sandbox blocks it, so the suite still passes). Task 21 located it: one attempt per Firefox start in `tests/ui/test_ui.py` (Selenium/Firefox, not QIRA code). | Breaks A8 ("nothing is downloaded at test time"); a run outside the sandbox may depend on the network without anyone noticing. | Open: a Firefox profile preference (remote settings / telemetry off) in the `browser` fixture; the next task that touches the UI test. |
| I13 | A `PytestUnhandledThreadExceptionWarning` shows up in the suite: an exception in a thread that a test started is swallowed. Source (Task 22): the legacy `qira_program` analysis thread (`read_asm_file`: `'Program' object has no attribute 'qira_asm_file'`). | A test can pass while its background thread failed. | Task 6 (the legacy code goes); no fix on `qira.legacy`. |
| I14 | `tests/compare_traces.py` and `tests/conftest.py` still import `qira.legacy` (`qira_log`, `qira_config`). | Task 6 cannot delete `middleware/` until they move to `qira.core.log` and `qira.config`. | Task 6 (step 0, see its section). |
| I16 | The legacy `web/` UI has no control that creates a fork: no code in `web/client` emits `forkat`, `doslice` or `doanalysis` (only the server handles them), and it emits `navigateiaddr`, which the legacy server does not handle. Task 21: the adapter implements all four (`navigateiaddr` is a "current address" notification for the IDA bridge and is ignored). | Until Stage 3, a fork is made with `qira-core fork`/`qira fork` or the REST API (Task 27) and then shows up in the UI; the interactive test (Task 29) says so. | Task 21 (handlers, `navigateiaddr`), Task 29 (procedure), Task 31 (fork menu in the new UI). |
| I18 | ruff's `extend-exclude = ["tracers"]` also matches `src/qira/core/tracers/`, so those modules (4-space indent) are never linted or formatted. Found in Task 22. | Lint/format/docstring gates do not cover the tracer backends. | Open: anchor the entry (`"/tracers"`) and reformat the package in one commit (like I17). |
| I17 | `ruff format --check src tests qiradb` (the CI lint step) already fails on `develop`: `src/qira/core/arch.py` (hand-aligned register tables) and `qiradb/src/qiradb/qiradb.pyi`. Found in Task 18. | The CI lint job is red regardless of the branch; a blanket `ruff format` would explode the register tables. | Open: `# fmt: off`/`# fmt: on` around the tables in `arch.py` and format the `.pyi`, as one small commit. |

### Assumptions

* A1 — Target is Debian 13 on x86_64 (devserver-01). Nix (multi-user), devenv and direnv are installed
  by the user; Claude never installs system software.
* A2 — Python 3.13 from nixpkgs is the reference interpreter; `requires-python = ">=3.12"` stays so
  Debian's own Python 3.13 also works without devenv.
* A3 — Settings are `QIRA_*` environment variables, set in `.env`. The names in use
  (`QIRA_TRACE_DIR`, `QIRA_ASM_FILE`, `QIRA_STATIC_CACHE_DIR`, `QIRA_TRACER_DIR`, `QIRA_QEMU_PLUGIN`,
  `QIRA_LIBS_DIR`, `QIRA_TRACE_LIBRARIES`, `QIRA_TRACE_ENV`; all read by `src/qira/config.py`) stay valid when Stage 2 moves to pydantic-settings (as aliases where the field
  name changes).
* A4 — The 24-byte change log and its header (§1) stay as they are; additions are sidecars, and
  `meta.json` `format_version` says which (1: Tasks 10–15, 2: threads, Task 16). `samples/legacy/`
  is the ground truth for the legacy behaviour.
* A5 — Only the user runs podman, sudo, `git push` and merges.
* A6 — The legacy `web/` UI stays as it is until Stage 3; only the Socket.IO client and its
  connection setup were changed.
* A7 — Windows binaries remain view-only until Stage 1B, which is deferred until QIRA on Linux is
  complete (the user's decision of 2026-12-11).
* A8 — Browser checks use Selenium with the system Firefox and the devenv shell's `geckodriver`
  (standard tooling, works in the sandbox); nothing is downloaded at test time (currently broken
  by I12).
* A9 — Container images are built for `debian:13` (default) and `ubuntu:26.04`; QEMU is built
  from source in the image because neither distribution's `qemu-user` can load plugins.
* A10 — QIRA is a single-user tool on local or central hardware with tightly limited access, to be
  deployed in Docker; it is not a shared, multi-user service. The compose stack publishes its
  ports on `127.0.0.1` and has no authentication (Task 23). Traces still keep secrets out: a
  traced program, and so its `meta.json` and `_env`, gets only the system's environment variables
  (`core/tracers/guest_env.py`), plus `QIRA_TRACE_ENV` names and `qira-core trace --env`.

### Open questions for the user

Decided on 2026-12-11:

1. **Docker deployment scope — decided.** Docker deploys QIRA and every attached system that can run
   in a container (server/API, UI, tracer = QEMU + plugin, qiradb, static analysis); every
   supporting system that cannot is described with how to operate it; and a documented,
   repeatable **interactive user-perspective test** (a person types input into a traced program in
   the deployed stack and inspects the trace in the UI) is a deliverable, with automated tests for
   the same path. Planned as Tasks 23 and 29 and user step U1.
2. **Docstring gates — approved** and done on `chore/docs-update`: interrogate `fail-under` 95 and
   ruff `D` (google convention) for `src/`, in CI and pre-commit.
3. **mkdocs-material end of life (I15) — decided:** moved to Zensical on `chore/docs-update`.
4. **Wine for Task 17 — deferred** with Stage 1B (Linux first). Still open for when Windows resumes:
   add Wine to `devenv.nix` (e.g. nixpkgs `wineWow64Packages.stable`, which runs 32- and 64-bit PE in
   one 64-bit prefix) and enter the shell once? Claude cannot change the shell itself (I3).
5. **Task 11 without a report:** left as is (its result is in "Done so far"); the user did not object.

Open:

6. **One container or several** (Task 23): qiradb and the static analysis are libraries in the
   server process and the tracer is its subprocess, so the plan is one `qira` service plus a `test`
   profile (test runner + `selenium/standalone-firefox`). Splitting them into separate containers
   would need a new IPC layer. Is one service what you want?
7. **Node.js for Stage 3** (Task 30): add Node.js (LTS) to `devenv.nix` and allow
   `registry.npmjs.org` in the sandbox when Stage 3 starts?
8. **Order of Stage 2 and the Python 2 residue:** the plan now runs Stage 2 (and the Docker
   interactive test) before Tasks 7/25/26, because they are not on the path to a working QIRA and
   Task 26's CTF check needs the new `qira run --server`. Before, Task 7 came first. Keep the new
   order?
9. **Stage 4 (Rust qiradb) before Windows?** The table puts the optional Stage 4 after Stage 3 and
   before the deferred Windows work. Swap them, or drop Stage 4 from the upgrade?

---

## Testing strategy

Every task and stage proves that it works as designed with automated tests, written with
shelf-ware only.

| Level | Marker | What it covers | Rules |
|---|---|---|---|
| Unit | `unit` | One module or class in isolation: log I/O, arch descriptors, qiradb queries on small logs, parsers, bitvector arithmetic | No subprocess, QEMU or network; fixtures and `tmp_path` only; the whole level runs in seconds |
| Functional | `functional` | Real components together: the tracer on a test binary, the CLI, server + client (in one command, rule 9), golden-trace comparisons, the qiradb conformance suite | Skips name what is missing (`-ra` prints the reason); never needs the user's running services |
| UI | `ui` (+ `functional`) | The web UI in headless Firefox via Selenium; Vitest for frontend components from Stage 3 | Same server rules as functional |

* **As designed and planned:** each "Done when" bullet of a task or stage maps to at least one
  functional test, and every new or changed module gets unit tests. The task report has a table
  *criterion → test id → result*.
* **Tools:** pytest, pytest-cov, Hypothesis (property tests for the log format, bitvector and
  qiradb queries, from Stage 1), pytest-benchmark (1C), Selenium, httpx and Starlette's
  `TestClient` (Stage 2), Vitest (Stage 3). A new test dependency goes into the uv `dev` group.
* **Commands:** `uv run pytest` (everything), `uv run pytest -m unit` (quick), `-m functional`,
  `-m ui`, `--cov` (coverage of `qira`).
* **Layout:** tests live in `tests/{unit,functional,ui}/` by level (Task 8), with the shared
  fixtures (`conftest.py`) and the `compare_traces.py` tool at `tests/`, sample binaries in
  `tests/fixtures/bin/`, and golden fixtures (Task 9) under `tests/fixtures/golden/`. `tests/` is on
  `pythonpath` so the level subdirs can `from conftest import …`. Task 6 deletes the tests that only
  cover legacy code; the `cleanup-steward` agent finds tests that point at code that no longer exists.
* **CI** (Stage 0): unit and functional tests on every push, ui where Firefox is available, a
  coverage threshold for `src/qira`, and `docker/test.sh` for the images.

## Task queue (Debian 13 track)

Each task is written so that it can be handed to Claude with a one-line prompt, for example
**"Do Task 5 in UPGRADE.md"**, and finished without anyone at the keyboard. Completed tasks are
removed from this list; their reports stay in `docs/tasks/`.

| # | Task | Branch | Needs in `develop` | Needs from the user first |
|---|------|--------|--------------------|---------------------------|
| 18 | [x] Stage 2 settings + CLI package: pydantic-settings `Settings` replacing `QiraConfig` (A3 names kept), `src/qira/cli/`, `qira-core clean`/`config show` ([report](docs/tasks/18-server-config-cli.md)) | `feature/server-config-cli` | Task 16, `feature/trace-env` | — |
| 22 | [x] Stage 2 run manager + network services: async runs with stdin/stdout, `core/runs.py`, asyncio socat server (socat + fork port), `qira-core trace --server`, the `interact` fixture ([report](docs/tasks/22-server-socat.md)) | `feature/server-socat` | Tasks 15, 18 | — |
| 19 | [x] Stage 2 REST API part 1: FastAPI `create_app`, `/api/v1` read endpoints (+ `threads`, `tid`), OpenAPI; never serves `env` (A10) ([report](docs/tasks/19-server-rest.md)) | `feature/server-rest` | Tasks 16, 18 | — |
| 27 | [x] Stage 2 REST API part 2: `POST /runs`, fork, delete, navigate, slice, analysis, static endpoints ([report](docs/tasks/27-server-rest-actions.md)) | `feature/server-rest-actions` | Tasks 19, 22 | — |
| 20 | [x] Stage 2 WebSocket `/api/v1/ws`: envelope, `TraceWatcher` (replaces `mwpoll`), `run.stdin/stdout/exited` ([report](docs/tasks/20-server-ws.md)) | `feature/server-ws` | Tasks 19, 22 | — |
| 21 | [x] Stage 2 Socket.IO adapter: every event `web/` uses, on the core; `web/` via `StaticFiles`; `qira-core serve`; `test_ui.py` against it ([report](docs/tasks/21-server-socketio-adapter.md)) | `feature/server-socketio-adapter` | Tasks 20, 27 | — |
| 28 | [x] Stage 2 cut-over: one click CLI (`qira run/serve/trace/fork/…`), `qira` and `./qira` on the new server, tests ported ([report](docs/tasks/28-server-cutover.md)) | `feature/server-cutover` | Tasks 21, 22 | — |
| 23 | [ ] Stage 2 Docker deployment: runtime image serves the stack, `compose.yaml` (`qira` + `test` profile with Selenium Firefox), healthcheck, `docs/deploy.md` operating guide incl. supporting systems | `feature/server-docker` | Task 28 | Build the current images once (`docker/test.sh`, I5); after the task: build and run the stack and its `test` profile and send the output (Claude cannot run docker); open question 6 |
| 29 | [ ] Stage 2 interactive user-perspective test: `docs/interactive-test.md` (manual procedure), automated session + UI tests over the socat path | `feature/interactive-test` | Tasks 22, 23 | — |
| U1 | [ ] **User step:** run `docs/interactive-test.md` on the compose stack and send the filled result table; it closes Stage 2 | — | Task 29 | (the user runs it) |
| 7 | [ ] Python 2 residue part 1: inventory, `angr`/`bap` extras, `manual` group, angr tracer as a `TracerBackend` | `feature/py3-residual` | Task 28 | — |
| 25 | [ ] Python 2 residue part 2: concrete executor on claripy (`core/validate/`, `qira check-trace`), delete `bitvector.py` | `feature/py3-validate` | Task 7 | Enter the devenv shell once if `devenv.nix` gains `bap` |
| 26 | [ ] Python 2 residue part 3: IDA plugin (`websockets`, `qira-ida` package), CTF scripts (pwntools), `autogen.py` | `feature/py3-ida-scripts` | Tasks 7, 28 | — |
| 6 | [ ] Remove the legacy code (everything but `web/` and the adapter); first move `tests/compare_traces.py`/`conftest.py` off `qira.legacy` (I14) | `feature/remove-legacy` | Tasks 18–29, 7, 25, 26 | — |
| 4 | [ ] Install on Debian 13: `install.sh` as a user install of the modern stack (uv tool + QEMU + plugin) | `feature/install-debian13` | Task 6 | — |
| 30 | [ ] Stage 3 frontend scaffold + trace views (Vite/React/TS, OpenAPI types, panes, Docker `frontend-build`) | `feature/ui-scaffold` | Tasks 6, 4 | Node.js in `devenv.nix` + one shell entry; `registry.npmjs.org` allowed (open question 7) |
| 31 | [ ] Stage 3 live data, run console (xterm.js), fork menu, thread lanes, static tab | `feature/ui-live` | Task 30 | — |
| 32 | [ ] Stage 3 user test rounds (**U2**: the interactive test on the new UI, sign-off), then remove `web/` and the adapter | `feature/ui-signoff` | Task 31 | The user's test rounds and sign-off (U2) |
| 17 | [ ] **Deferred.** Stage 1B Windows pt 1 — Wine-under-QEMU spike (go/no-go) + a minimal `wine` tracer backend | `feature/wine-spike` | Tasks 12, 14, 16 (+ `feature/trace-env`) | The user resumes Windows; Wine in `devenv.nix` + one shell entry (open question 4) |
| 24 | [ ] **Deferred.** Stage 1B Windows pt 2 — PE module tracking, main-module filtering, `meta.json` `os`/`image_base`/modules (**only on a go** from Task 17) | `feature/wine-pe-modules` | Task 17 (go) | — |

The rows are in the order the tasks run ([Order of the task sections](#order-of-the-task-sections)).
**Stage 1** is done for Linux (Tasks 10–16; done tasks are removed from this table, their reports
stay in `docs/tasks/` and their results are in "Done so far"). **Stage 2** (§4) is split into
Tasks 18–23 and 27–29 plus user step U1; **Stage 3** (§5) into Tasks 30–32 plus U2. Windows
(Tasks 17, 24) is deferred. Rows marked **U** are user steps, not tasks for Claude. Dependencies
are in the "Needs in `develop`" column. Run one task per session.

### Rules for every task

1. **Branch.** Start from the local `develop`: `git switch develop && git switch -c <branch>`.
   Use the branch name from the table. If the branch already exists, continue on it.
   If a task listed under "Needs in `develop`" is not merged into `develop`, stop and say so in the
   final message. Do not branch off another task's branch.
2. **Commit, don't push.** Commit in small steps on the task branch. The user pushes and merges.
   The last commit ticks the task's box in the table above and links the task report.
3. **No root.** No `sudo`, no `apt-get install`, nothing written outside the repo, `$TMPDIR` and the
   tracer's `/tmp/qira_logs` and `/tmp/qira_asm`.
   If a system package is missing, list the exact `sudo apt-get install …` line in the report and
   carry on with whatever does not need it.
4. **Python.** Python 3 only (Debian 13 ships 3.13), managed with **uv** since Task 1:
   `uv sync` creates `.venv/`, `uv run pytest`, `uv run qira …` (or `./qira`). Dependencies live in
   `pyproject.toml` + `uv.lock`; there is no `requirements.txt` any more. The shell (Python 3.13, uv,
   compiler) is defined in `devenv.nix` and entered with direnv (`.envrc`), which also loads the
   `QIRA_*` settings from `.env` (template: `.env.example`). Claude's commands do not go through
   direnv; start them with
   `export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_TOOL_DIR=$TMPDIR/uv-tools UV_PYTHON_DOWNLOADS=never`
   and use `uv run --env-file .env …` (`UV_TOOL_DIR` lets `uvx` run linters such as hadolint and
   shellcheck from PyPI). The Selenium UI test uses the system Firefox and the `geckodriver` from
   the devenv shell (nixpkgs); Selenium finds it on `PATH`, so nothing is downloaded at test time.
   Claude cannot change the devenv shell itself (the Nix cache
   is not reachable from the sandbox): edit `devenv.nix` and ask the user to enter the shell once.
   Do not run the old `install.sh` (it targets Ubuntu 16.04 and calls sudo).
5. **Legacy reference.** Do not run podman. Never modify or delete anything in `samples/legacy/`;
   it is the reference capture. Put new captures in other folders under `samples/` (the whole
   `samples/` folder is excluded from git via `.git/info/exclude`, so nothing there is committed).
6. **Ports.** The user may have the legacy UI running on port 3002. Use `--web-port 3012` (and
   `--socat-port 4010`) for anything this task starts, and stop every process it started before
   finishing.
7. **Report.** Write `docs/tasks/<n>-<short-name>.md` with: what was done, how it was verified
   (commands and results), what could not be verified and why, open questions for the user, and
   anything the next task needs to know. If the task is blocked, still commit the report with the
   blocker and the exact command the user has to run.
8. **Stay in scope.** Do not start later parts of the staged plan (FastAPI, React, …) inside a task
   that does not plan them. (Packaging with `pyproject.toml`/uv was pulled into Task 1 on request.) If the
   work shows that part of this plan is wrong, note it in the report and update the relevant section
   of this file (including [Status, open issues and assumptions](#status-open-issues-and-assumptions-updated-2026-12-12))
   in the same branch.
9. **Sandbox.** Each command runs in its own network namespace: start a server and its client in
   the **same** command, e.g. `./qira … & SRV=$!; trap 'kill $SRV' EXIT; …`, and never leave a
   process running. Only `pypi.org`, `files.pythonhosted.org` and `github.com` are reachable; if a
   task needs another host, stop and ask the user to add it to `sandbox.network.allowedDomains` in
   `~/.claude/settings.json` (the project's `.claude/settings.json` is not used for this) and to
   start a new session.
10. **Tests.** Follow the [Testing strategy](#testing-strategy): unit tests for new or changed
    code, a functional test for each "Done when" bullet, every test marked `unit`, `functional` or
    `ui`. The report maps the criteria to tests and lists skips with their reason.
11. **Shelf-ware.** Use established, maintained tools and libraries. Write custom code or a
    library only when nothing maintained fits, and give the reason in the report. Do not keep a
    downloaded tool in the repo when a package (uv, nixpkgs, Debian) provides it.

### Legacy reference (podman image `qira-legacy`)

The legacy build (Ubuntu 16.04, Python 2.7, geohot QEMU fork) runs in podman. Only the user runs it.

* While it runs, the UI is at <http://devserver-01:3002>.
* `samples/legacy/` is mounted over the container's trace folder (`/tmp/qira_logs`). QIRA normally
  wipes that folder on start and cannot delete a mount point, so it is started with
  `--no-delete-runs`.
* QIRA treats every file in the trace folder as a numbered trace, so nothing else may live there.
  The console log of a capture is kept next to it, e.g. `samples/loop-console.log`.
* The user clears old runs between captures with `rm -rf ~/src/qira/samples/legacy/*`.
  Claude never runs this.
* Current capture: `samples/legacy/{0,0_base,0_env,0_strace}` from `qira tests/fixtures/bin/loop`
  (paths inside the container start with `/qira/`, libc is Ubuntu 16.04's `ld-2.23.so`), console
  output in `samples/loop-console.log`.
* If a task needs another legacy capture, it stops and lists exactly what to capture (binary,
  arguments, which files to copy where).

---

### Order of the task sections

**Linux first** (the user's decision of 2026-12-11: finish Linux and QIRA fully before other
functions). The sections below are in the order the tasks run:

1. **Stage 2, server** (§4): 18 → 22 → 19 → 27 → 20 → 21 → 28.
2. **Stage 2, deployment and the interactive test**: 23 → 29 → user step **U1** (the user runs the
   interactive test on the Docker stack).
3. **Python 2 residue**: 7 → 25 → 26.
4. **Task 6** (remove the legacy code), then **Task 4** (`install.sh`).
5. **Stage 3, UI** (§5): 30 → 31 → 32, with user step **U2** (the interactive test on the new UI;
   the user's sign-off). After U2, QIRA on Linux is complete.
6. **Deferred: Windows under Wine** (§3 1B): 17 → 24. Not started until the user resumes Windows.

Stage 1 is done for Linux (Tasks 10–16; results in [Done so far](#done-so-far), reports in
`docs/tasks/`: [10](docs/tasks/10-core-foundation.md), [11b](docs/tasks/11b-tracer-registers.md)
(Task 11 has no report of its own; see "Done so far"), [12](docs/tasks/12-tracer-multiarch.md),
[13](docs/tasks/13-qiradb-conformance.md), [14](docs/tasks/14-core-rest.md),
[15](docs/tasks/15-tracer-fork.md), [16](docs/tasks/16-threads.md)).

**Port rule for the server tasks:** in the sandbox the web/API port is 3012, the socat port 4010
and the fork port 4011 (rule 6); tests that start a server use these or an ephemeral port, in one
command or one pytest process (rule 9). `FastAPI`'s `TestClient` runs the app in-process and needs
no port.

### Task 18 — Stage 2: settings and the CLI package — **done**

Done on `feature/server-config-cli`; see the [report](docs/tasks/18-server-config-cli.md). The
settings model is flat (see §4 "Configuration"; approved by the user on 2026-12-11). The steps below are kept until the branch is merged.

**Branch:** `feature/server-config-cli` · **Report:** `docs/tasks/18-server-config-cli.md` · **§4:** Configuration, CLI

**When:** first Stage 2 task, after `chore/docs-update` (Task 16, the minimal trace environment,
the docstring gates) is merged into `develop`.

**Checked against the code (2026-12-11):** `src/qira/config.py` is a frozen dataclass
`QiraConfig.from_env()` with `trace_file_base`, `asm_file`, `tracer_dir`, `qemu_plugin`,
`libs_dir`, `static_cache_dir`, `trace_libraries`, `trace_env`, `web_port`, `socat_port`;
`src/qira/cli.py` is one click module (`qira-core trace/fork/info/show`); `pydantic-settings` is
not a dependency; the `qira` script is still the legacy launcher (`qira.legacy.qira:main`). The
plugin still takes `asm=` from `QIRA_ASM_FILE`'s directory (`core/tracers/qemu_plugin.py`).

**Goal:** one typed, immutable settings object for the core, the server and the CLI, and a CLI
package the server commands can join.

**Steps**
1. Add `pydantic-settings`. Replace `QiraConfig` with a `Settings` model as in §4 "Configuration"
   (prefix `QIRA_`, `.env`, nested delimiter `__`, frozen). Every name in A3 keeps working (field
   name or alias). Keep today's defaults (`/tmp/qira_logs/`, the checkout/XDG tracer lookup in
   `config.py`); the `/var/lib/qira/...` paths of §4 are set by the Docker image (Task 23) through
   the environment, not as code defaults. `QIRA_ASM_FILE` stays as long as the plugin uses it.
2. Add the fields the server needs: `host` (default `127.0.0.1`), `port` (alias of the current
   `web_port`, 3002), `socat_port` (4000; the fork port is `socat_port + 1`), `with_static`,
   `cors_origins`, `log_level`, `max_runs` (concurrent traced runs, used by Task 22). Ports and
   addresses are validated by pydantic types.
3. Migrate every caller of `QiraConfig` (core, CLI, tests) in the same branch; no compatibility
   alias is left unless the report says why.
4. `src/qira/cli.py` → package `src/qira/cli/` (`main.py` plus one module per command group); the
   `qira-core` entry point moves to `qira.cli.main:main`. New commands: `qira-core clean`
   (replaces the legacy `--flush-cache`: empties the trace dir and the static cache but never
   deletes the directories, which can be mount points) and `qira-core config show` (the effective
   settings and where each value came from). `run`/`serve` are added by Tasks 21 and 28; the
   `qira` script stays the legacy launcher until Task 28.
5. Extend `.env.example` with the new names; add a `docs/reference/` page for `qira.cli` if the
   package needs one.

**Verification**
* Unit: precedence (CLI option > environment > `.env` > default); each A3 name; invalid ports and
  hosts rejected; `config show` output; `clean` on `tmp_path` (keeps the directory, empties it).
* Functional: `qira-core trace tests/fixtures/bin/loop` with the settings from `--env-file .env`;
  the existing CLI and core tests pass unchanged in what they assert.

**Done when:** the settings load with every old name, `qira-core config show` and `clean` work,
no `QiraConfig` is left, and the whole suite is green.

### Task 22 — Stage 2: run manager and network services (the socat successor)

**Branch:** `feature/server-socat` · **Report:** `docs/tasks/22-server-socat.md` · **§4:** Network services; WebSocket `run.*`

**When:** after Task 18 (and Task 15 in `develop`). It comes before Tasks 19/27 (`POST /runs` uses
it) and 20 (`run.stdin`/`run.stdout`).

**Checked against the code (2026-12-11):** `QemuPluginBackend._run` runs the tracer with a
blocking `subprocess.run(cmd, stdin=…)`; `trace(…, stdin=)` and `fork_at(…, stdin=)` exist. The
legacy `qira_socat.start_bindserver` listens on the socat port (each client gets a new traced run
with the socket as stdin/stdout/stderr) and, after a `forkat`, on the fork port (socat port + 1)
for one client.

**Goal:** traced runs that start asynchronously, with their stdin and stdout reachable from Python,
from a TCP port and (Task 20) from the WebSocket. This is the path by which a user types input
into a traced program.

**Steps**
1. **Async start.** `QemuPluginBackend.start(binary, args, …)` and `start_fork(run, clnum, mods, …)`
   return a `RunHandle` (run id, process, stdin writer, stdout reader, `wait()`), built on
   `asyncio.create_subprocess_exec` (§1D). `trace()`/`fork_at()` keep their blocking behaviour on
   top of it; `meta.json`, the `R` records and `<id>_asm` are still finished after the exit.
2. **`core/runs.py` `RunManager`:** start, list, write stdin, subscribe to stdout (several
   listeners, for the WebSocket later), exit code, kill; at most `max_runs` at a time; kills its
   runs on shutdown.
3. **`core/tracers/socat.py`:** an asyncio TCP server on `host:socat_port`. Each connection starts
   a traced run of the configured binary with stdin/stdout/stderr on the socket (the legacy
   `--server` loop mode). The fork port (`socat_port + 1`) serves queued forks
   (`parent, clnum, mods`), one connection per fork. Closing the socket ends the run's input.
4. **CLI hook** until Task 28: `qira-core trace --server [--socat-port N] BINARY [ARGS]` listens
   until Ctrl-C and prints each run id. Task 28 moves it to `qira run --server`.
5. **Fixture for interactive tests** (used by Tasks 20, 29, 31): `tests/fixtures/src/interact.c`,
   built by `build.sh` for x86_64 and aarch64 into `tests/fixtures/bin/<arch>/interact` (static
   musl, like `loop`). It prints a prompt, reads a name line and echoes it, reads a number and
   takes one of two branches (`n == 42` prints a fixed "secret" line, otherwise "wrong"), and loops
   until it reads `quit` or EOF. The branch compares a register, so a fork at that clnum with an
   edited register takes the other branch.

**Verification**
* Unit: `RunManager` bookkeeping with a fake process (no subprocess); the fork queue; settings
  wiring.
* Functional (server and client in one pytest process, ephemeral ports or 4010/4011): two clients
  connect to the socat port at once, each types different input into `interact` and gets its own
  output and its own trace (the typed bytes are in that trace's `read` syscall and `S` records); a
  connection to the fork port feeds a fork of the first run at the compare clnum with an edited
  register and gets the other branch's output; closing the socket ends the run with EOF.
  `trace()`/`fork_at()` results are unchanged (the existing suite).

**Done when:** these functional tests pass, `qira-core trace --server` works by hand on port 4010
(report: the session), and the suite is green.

### Task 19 — Stage 2: REST API, part 1 — reading traces

**Branch:** `feature/server-rest` · **Report:** `docs/tasks/19-server-rest.md` · **§4:** REST API

**When:** after Task 18 (and Task 16 in `develop`). It does not need Task 22.

**Goal:** a FastAPI app on `qira.core` that answers every read query the UI makes, with an
OpenAPI spec.

**Steps**
1. Add `fastapi` and `uvicorn` (main dependencies) and `httpx` (dev group, for `TestClient`).
   `src/qira/server/app.py`: `create_app(settings)` with a lifespan that opens the `Program` and
   its `TraceStore`; no module globals.
2. Endpoints from the §4 table that only read: `GET /health`, `/program`, `/arch`, `/traces` (each
   trace with its fork parent, min/max clnum and thread count), `/traces/{fork}/registers`,
   `/memory`, `/instructions`, `/clnums`, `/changes`, `/strace`, `/timeline`, `/threads` (1E), and
   `/pmaps`; a `tid` query parameter on the history endpoints (1E). Response models from
   `core/models.py`; addresses as hex strings; 404 for an unknown fork, 422 for bad parameters.
3. **Never serve a trace's `env`** (A10): the response models exclude it, and a test proves it.
4. OpenAPI at `/api/v1/openapi.json`; a `docs/reference/` page for `qira.server`.

**Verification**
* Unit (`TestClient`, in-process, golden fixtures `loop` and `threads`): each endpoint's answer
  equals what `qira.core` returns for the same query (`golden/loop/queries.json`); parameter
  validation; `env` absent everywhere.
* Functional: trace `loop` with the plugin, serve it, and compare `/registers`, `/memory` and
  `/instructions` at several clnums with `Trace`; the OpenAPI document validates with
  `openapi-spec-validator` (dev group).

**Done when:** every read endpoint answers on `loop` and `threads` as `qira.core` does, the spec
validates, and no response carries `env`.

### Task 27 — Stage 2: REST API, part 2 — runs, forks, analysis and static

**Branch:** `feature/server-rest-actions` · **Report:** `docs/tasks/27-server-rest-actions.md` · **§4:** REST API

**When:** after Tasks 19 and 22.

**Goal:** everything the UI can *do* is an endpoint: start a run, fork, delete a fork, slice,
analyse, navigate, and the static views.

**Steps**
1. Runs: `POST /runs` (binary, args, options; through `RunManager`), `GET /runs`, `GET /runs/{id}`
   (state, exit code).
2. Forks: `POST /traces/{fork}/fork` (`clnum` plus `pending` edits in the legacy `forkat` shape
   `{daddr, ddata}`, converted with `mods_for`; optional `stdin` mode: from the fork port or empty),
   `DELETE /traces/{fork}`.
3. `GET /traces/{fork}/navigate`, `GET /traces/{fork}/slice`, `POST /traces/{fork}/analysis`.
4. Static (only when `with_static`): `/static/names`, `/static/goto`, `GET/POST /static/tags`,
   `/static/view`, `/static/function/{addr}`, `/static/graph/{addr}`, `POST /static/make`,
   `PUT /static/function/{addr}/args`. The legacy `/dot` ran Graphviz's `dot` through files in
   `/tmp`; use a temporary directory, and if Graphviz is not installed, return 503 with a reason
   and list the package in the report (rule 3).

**Verification**
* Unit (`TestClient`, `RunManager` stubbed): request/response models, errors, the `pending` →
  mods conversion.
* Functional: `POST /runs` on `loop` creates a trace that `GET /traces` lists; `POST …/fork` on
  `forktest` with a register edit gives the child trace `test_fork_replay.py` expects; `DELETE`
  removes it; static names and the function view on `hello_trace`.

**Done when:** every row of the §4 REST table answers, and a run and a fork made over REST show up
in `GET /traces`.

### Task 20 — Stage 2: WebSocket streaming

**Branch:** `feature/server-ws` · **Report:** `docs/tasks/20-server-ws.md` · **§4:** WebSocket

**When:** after Tasks 19 and 22 (Task 27 is not needed).

**Goal:** live data over `/api/v1/ws`: a client can start a run, type into it, read its output and
watch the trace grow.

**Steps**
1. Envelope `{"type", "payload"}` as a pydantic discriminated union, in `src/qira/server/ws.py`.
2. `TraceWatcher` (FastAPI lifespan task) polls `did_update()` per open trace and pushes
   `trace.added`, `trace.updated`, `timeline.updated`, `strace.append`, `pmaps.updated`,
   `thread.spawned`/`thread.exited` (1E) and `analysis.ready`; it replaces `mwpoll`/`mwpoller`.
3. `subscribe`/`unsubscribe` per fork; `run.stdin` → `RunManager`; `run.stdout`/`run.exited` from
   `RunManager` subscriptions.

**Verification**
* Unit: the envelope models (round-trips, unknown types rejected).
* Functional (`TestClient` WebSocket): start `interact` with `POST /runs`, send `run.stdin`, receive
  its `run.stdout`, `trace.updated` with a growing max clnum, and `run.exited` with code 0; a second
  subscriber sees the same events.

**Done when:** the functional test passes and `mwpoll` has no counterpart left in the core.

### Task 21 — Stage 2: Socket.IO adapter for the legacy `web/` UI

**Branch:** `feature/server-socketio-adapter` · **Report:** `docs/tasks/21-server-socketio-adapter.md` · **§4:** Socket.IO adapter

**When:** after Tasks 20 and 27.

**Checked against the code (2026-12-11):** `web/client` emits `getchanges`, `getclnum`,
`getinstructions`, `getmemory`, `getregisters`, `navigatefunction`, `navigateiaddr`,
`setfunctionargswrap`, `deletefork`, `getnames`, `gotoname`, `settags`, `getstaticview` and `make`,
and listens for `arch`, `names`, `changes`, `clnum`, `flat`, `function`, `instructions`,
`maxclnum`, `memory`, `pmaps`, `registers`, `setclnum`, `setiaddr`, `setpicture` and `strace`; it
uses `/hasstatic`, `/gettagsa`, `/gettagss` and `/dot` over HTTP. **No `web/` code emits
`forkat`, `doslice` or `doanalysis`**, and the legacy server has **no `navigateiaddr` handler**
(I16).

**Goal:** the current `web/` UI works unchanged on the new server, so the legacy middleware is no
longer needed to view traces.

**Steps**
1. `src/qira/server/legacy_socketio.py`: python-socketio's ASGI server next to FastAPI, namespace
   `/qira`, one handler per event above, each calling the same service functions as the REST
   endpoints (no logic of its own). Pushes (`maxclnum`, `setpicture`, `strace`, `pmaps`) come from
   the `TraceWatcher`.
2. `forkat`, `doslice`, `doanalysis`: implement them on the services anyway (they are in the §1
   surface and cheap), but note that `web/` cannot trigger them. `navigateiaddr`: find out what
   `web/client/controls.js` expects; implement it if it is a small query, otherwise log and ignore
   it, and say which in the report.
3. Serve `web/` with `StaticFiles` (it replaces the legacy Flask `serve()` and the `send_file`
   patch), from where the package installs it today (`qira.legacy.web`; Task 6 remaps it).
4. `qira-core serve [--port] [--host]` runs uvicorn with the app on existing traces.

**Verification**
* Unit: each handler against a stub service (argument parsing, reply event names).
* Functional (server and client in one command or pytest process, port 3012): a python-socketio
  client walks the events on a plugin trace of `loop` (`tests/smoke_socketio.py` ported to the new
  server).
* UI: `tests/ui/test_ui.py` passes against `qira-core serve` on the synthetic trace and on a live
  plugin trace.

**Done when:** every event `web/` emits has a handler, and `test_ui.py` passes against the adapter.

### Task 28 — Stage 2: cut over `qira` to the new server

**Branch:** `feature/server-cutover` · **Report:** `docs/tasks/28-server-cutover.md` · **§4:** CLI

**When:** after Tasks 21 and 22.

**Goal:** `qira` and `./qira` run on the new stack. The legacy middleware is on no user path any
more (it is deleted in Task 6).

**Steps**
1. `qira run BINARY [ARGS]` with the §4 options (`-s/--server`, `--gate-trace`,
   `--trace-libraries`, `--static`, `--no-run`, `--keep-runs`, `--host`, `--port`,
   `--socat-port`): starts the server, traces the binary (with `--server`, through the Task 22 TCP
   server), and serves the UI. Without `--server` the program's stdin/stdout are the terminal of
   `qira run`, as in the legacy launcher.
2. One CLI: `run`, `serve`, `trace`, `fork`, `info`, `show`, `clean`, `config`;
   `[project.scripts] qira = "qira.cli.main:main"`. `qira BINARY [ARGS]` without a command keeps
   working as `qira run` (say in the report how). `qira-core` stays as an alias until Task 6; the
   legacy launcher is only reachable as `python -m qira.legacy.qira` (for comparisons).
3. Port the tests that start `./qira` (`test_startup.py`, `test_webserver.py`, `test_ui.py`,
   `test_cli.py`) to the new CLI, or mark the legacy-only ones for Task 6 in its list.
4. README "Using it" and the status section of this file.

**Verification**
* Unit: the CLI options map onto `Settings` and `RunManager` calls; the no-command form.
* Functional (one command, port 3012/4010): `./qira run tests/fixtures/bin/loop` serves
  `/api/v1/traces` with run 0; `./qira run --server --socat-port 4010 tests/fixtures/bin/x86_64/interact`
  plus a socket client gives a trace per connection.
* UI: `test_ui.py` against `./qira run`.

**Done when:** `./qira BINARY` does what the legacy launcher did (UI on the port, live trace,
`--server`), on the new stack, and nothing under `src/qira` imports `qira.legacy` except the
launcher shim listed in the report.

### Task 23 — Stage 2: Docker deployment of QIRA and its attached systems

**Branch:** `feature/server-docker` · **Report:** `docs/tasks/23-server-docker.md` · **§4:** Docker

**When:** after Task 28. **User steps:** Claude cannot run podman or docker (rule 3): the user
builds the images and runs the compose stack and its test profile, and sends the output; Claude
then records it in the report. Before this task the user should also have built the current images
once (Tasks 12/13 stages, I5).

**Checked against the code (2026-12-12, after Task 28):** `qira serve [BINARY]` and
`qira run [--server] BINARY` exist (`src/qira/cli/serve.py`, `run.py`) and serve the whole app
(`qira.server.create_asgi_app`: REST, WebSocket, the Socket.IO adapter, `web/`). `QIRA_CACHE_DIR`
is the new name of `QIRA_STATIC_CACHE_DIR` (both work). `create_app(socat=…)` serves the socat
and fork ports for `qira run --server`. `tests/functional/test_qira_run.py` shows how to drive
`qira run` and the socat path from a test.

**Goal** (the user's decision of 2026-12-11): Docker deploys QIRA and every attached system that
can run in a container; every supporting system that cannot is described with how to operate it.

**Steps**
1. **Image (`docker/Dockerfile` runtime stage):** `ENTRYPOINT ["qira"]`, default `CMD ["serve"]`;
   `QIRA_HOST=0.0.0.0`, `QIRA_TRACE_DIR=/var/lib/qira/traces`,
   `QIRA_STATIC_CACHE_DIR=/var/lib/qira/cache` (owned by the non-root `qira` user); a
   `HEALTHCHECK` on `/api/v1/health` with the image's Python (no curl in the image); `graphviz`
   (Task 27: `/static/graph` and the UI's `/dot` answer 503 without it); the `interact` fixture next to `loop` in
   `/opt/qira/examples/`. Drop the planned `WITH_WINE` argument (Windows is deferred).
2. **`compose.yaml`** (repo root, so `docker compose` finds it):
   * service `qira`: the runtime image. It contains the server/API, the UI (`web/` through the
     adapter; the Stage 3 frontend later), the tracer (QEMU 11.1 + `libqira.so`, started by the
     server as subprocesses), qiradb (a library in the server process) and the static analysis (in
     process, `QIRA_WITH_STATIC=1`). Ports 3002 (UI/API), 4000 (socat), 4001 (fork) published on
     `127.0.0.1` only (A10); named volumes for traces and cache; a read-only bind mount
     `./work:/work` for the binaries to trace; `env_file: .env` (optional); the healthcheck.
   * profile `test`: service `tests` (the `test` stage image) runs the session tests of Task 29
     against `http://qira:3002` and `qira:4000`; service `firefox` (`selenium/standalone-firefox`,
     a pinned tag) is the remote WebDriver for the `ui` tests. The tests take the target and the
     WebDriver URL from environment variables (`QIRA_TEST_URL`, `QIRA_TEST_SOCAT`,
     `SELENIUM_REMOTE_URL`) and keep their local defaults.
   * Why one `qira` service and not one container per part: qiradb and the static analysis are
     libraries inside the server process, and the tracer is a subprocess that writes into the
     server's trace directory. Separate containers would need an IPC layer QIRA does not have
     (open question 6).
3. `docker/build.sh` and `docker/test.sh` gain the compose steps: `docker compose up -d --wait`,
   the health check, `docker compose exec qira qira trace /opt/qira/examples/loop`,
   `docker compose --profile test run --rm tests`, `docker compose down`.
4. **Operating guide `docs/deploy.md`:** prerequisites; start, stop, logs, update, reset
   (`qira clean`); ports and volumes; tracing your own binary (put it in `./work`, then
   `docker compose exec qira qira run --server /work/prog`, or with a terminal:
   `docker compose run --rm -it --service-ports qira run /work/prog`); security notes (A10: bound
   to localhost, no authentication, traced binaries run inside the container). **Supporting systems
   outside the stack**, each with what it is for, how to start and stop it, its ports and how it
   connects: the browser (host); IDA Pro with the QIRA IDA plugin (host; WebSocket on 3003, I11;
   ported in Task 26); the legacy reference image `qira-legacy` (podman, user only, port 3002 — run
   the stack on another port while it runs); GitHub Actions CI; the devenv dev shell; Wine
   (deferred, Tasks 17/24). Link it from README and `docs/index.md`.
5. Lint the Dockerfile with hadolint (`uvx`, rule 4) and the shell scripts with shellcheck if
   available.

**Verification**
* Unit: a test parses `compose.yaml` (PyYAML from the dev group if it is not already locked) and
  checks the services, the ports bound to `127.0.0.1`, the volumes and the healthcheck URL.
* Functional (Claude, sandbox): `qira serve` with the environment the image sets (trace dir in
  `$TMPDIR`) answers the healthcheck command.
* User (Docker): `docker/test.sh` for both bases, including the compose steps and the `test`
  profile; the output goes into the report.

**Done when:** the user's `docker compose up` gives a healthy `qira` service with API and UI;
`docker compose exec qira qira trace /opt/qira/examples/loop` creates a trace that
`/api/v1/traces` lists; the `test` profile passes; `docs/deploy.md` covers every service and every
supporting system.

### Task 29 — Stage 2: the interactive user-perspective test

**Branch:** `feature/interactive-test` · **Report:** `docs/tasks/29-interactive-test.md`

**When:** after Task 23 (the `interact` fixture is from Task 22). **Followed by user step U1.**

**Goal:** a documented, repeatable test in which a person runs a real program under the deployed
QIRA, types input into it and inspects the trace in the UI, plus automated tests that drive the
same path.

**Steps**
1. **Manual procedure `docs/interactive-test.md`**, with the expected result of every step and a
   result table (date, image tag and base, pass/fail per step, notes):
   1. Start the stack (`docker compose up -d --wait`) and open `http://localhost:3002`.
   2. `docker compose exec qira qira run --server /opt/qira/examples/interact` (or a binary of
      your own from `./work`).
   3. In a host terminal: `nc 127.0.0.1 4000` (or `socat - TCP:127.0.0.1:4000`); type a name, a
      wrong number, `42`, `quit`; check the program's replies.
   4. In the UI: the run appears as a fork and the timeline grows while you type; the strace pane
      shows each `read` with the typed bytes; the memory pane at the read buffer shows the text
      after the `read`'s clnum and not before; stepping with up/down changes the registers; `j`/`k`
      jump between passes of an instruction; `shift-j`/`shift-k` between touches of the buffer.
   5. A second connection to port 4000 with other input gives a second fork; left/right switch.
   6. **Fork:** at the compare clnum, `docker compose exec qira qira fork RUN CLNUM --reg NAME=VALUE`
      (or `POST /api/v1/traces/RUN/fork`; the legacy UI has no control to create a fork, I16), then
      `nc 127.0.0.1 4001` and type the rest of the input: the other branch's output appears, and
      the fork shows up in the UI. Delete it with a right-click on the timeline.
   7. The terminal path: `docker compose run --rm -it --service-ports qira run /opt/qira/examples/interact`,
      type into the terminal, check the trace in the UI.
2. **Automated session test** `tests/functional/test_interactive_session.py`: the same steps 2–6
   through code (a socket client types the same input with short pauses; checks through REST:
   trace per connection, the typed bytes in the `read` syscalls and in memory after them, the
   registers at the compare, the fork's other-branch output and its trace). It runs locally
   (`qira run --server` on 3012/4010/4011, one pytest process) and, with `QIRA_TEST_URL`/
   `QIRA_TEST_SOCAT` set, against the compose stack (`test` profile).
3. **UI session test** `tests/ui/test_interactive_ui.py`: after the scripted session, Selenium sees
   both forks, the strace entries with the typed text, the memory pane with the text after the
   `read`, and register changes when stepping. Local headless Firefox, or the compose `firefox`
   service through `SELENIUM_REMOTE_URL`.
4. The report has an empty "User run (U1)" section for the result table.

**Verification**
* Functional: `test_interactive_session.py` locally. UI: `test_interactive_ui.py` locally.
* User: the `test` profile on the compose stack (Task 23's command) and the manual procedure (U1).

**Done when:** both automated tests pass locally and the manual procedure is in `docs/`. Stage 2 is
complete only after **U1**: the user has run the manual procedure on the compose stack and the
result table is recorded in the report (by the plan-steward from the user's notes).

### Task 7 — Python 2 residue, part 1: inventory, extras and the angr tracer

**Branch:** `feature/py3-residual` · **Report:** `docs/tasks/7-py3-residual.md`

**When:** after Stage 2 (Task 28: the click CLI is `qira`; Task 29 is not needed). Before Task 6,
which requires that `git ls-files` shows no Python 2. Rule 8 does not apply to the `qira.core`/click
work this task needs.

**Goal:** the inventory is current, the optional extras resolve, and the angr tracer works again as
a `TracerBackend` in `qira.core`.

**Inventory** (re-checked 2026-12-11: `python3 -m py_compile` over the tracked `.py` files outside
`src/`, `middleware/`, `static2/` and `extra/`; the files that fail are the Python 2 ones below plus
`tracers/pin/strace/*.py`, which Task 6 removes):

| File(s) | State | Action |
|---|---|---|
| `tracers/angr/angr_trace.py` | Python 2 syntax and the angr 7 API (`path_group`, `state.se.any_int`). Broken upstream too (commit "add broken angr tracer"): uses `data` before it is set, and treats angr's VEX register offsets as QIRA register indices. | Rewrite as `src/qira/core/tracers/angr.py` (this task) |
| `tracers/concrete_executor/concrete_execution.py`, `bitvector.py` | Python 2 (`print`, `iteritems`, `map` used as a list, memory as `chr` strings). Needs BAP and `static2.model.BapInsn`, which uses `bap`, `asm` and `hexlify` without importing them. Nothing calls `validate_bil`. | Task 25 |
| `ida/python/qira.py` | Compiles, but Python 2 semantics: `has_key`, `except e:`, `str` frames in the embedded WebSocket server | Task 26 |
| `tests_manual/ctf/justify_exploit.py`, `stkof_exploit.py`, `exploits/ezhp.py`, `exploits/ezhp_live.py` | Python 2; `telnetlib` (removed in Python 3.13); `str` sockets; hardcoded ports | Task 26 |
| `tests_auto/autogen.py` | Parses, but has not been run since Task 1; Stage 0 uses the binaries it builds | Task 26 |
| `extra/**`, `tracers/pin/strace/*.py`, `middleware/`, `static2/` (including `BapInsn`) | Python 2 or legacy | Do not port: Task 6 removes them |

**Steps**
1. **Inventory.** Repeat the check (`python3 -m py_compile`, plus
   `uvx ruff check --select E9,F,UP --target-version py313` on the files to port). A file in none
   of the groups goes into the report; port it only if it is clearly needed, otherwise list it as
   an open question.
2. **Dependencies.** Optional extras in `pyproject.toml`: `angr` (angr 9) and `bap` (the `bap`
   Python bindings); a dependency group `manual` with `pwntools` for the CTF scripts (Task 26). The
   concrete executor (Task 25) uses **claripy**, which the `angr` extra installs. A plain `uv sync`
   stays as small as it is now; tests that need an extra skip without it. If angr's pins conflict
   with the project's (capstone, pyelftools, …) or nothing resolves on Python 3.13, stop: put the
   resolver output in the report and propose a fix; do not loosen the project's pins silently.
3. **angr tracer** (`core/tracers/angr.py`). `git mv` the old file first so its history follows,
   then rewrite it for angr 9:
   * `Project`, `factory.entry_state` (argv, env through `guest_env` as for the plugin, a concrete
     stdin from the CLI) and `factory.simulation_manager`. Record events with `state.inspect`
     breakpoints (`instruction`, `mem_read`, `mem_write`, `reg_read`, `reg_write`); do not walk
     `history.actions`.
   * One clnum per executed instruction. Register records use the `core/arch.py` index
     (`address = index * regsize`): map angr's register offsets to QIRA's registers by name and
     drop the ones QIRA does not track (flags, temporaries).
   * Concrete values only (`state.solver.eval`). If the path forks (more than one active state),
     stop, keep what has been traced and print a warning.
   * Write the log with `core/log.py` and `meta.json` with `tracer: "angr"` (format 2, one thread).
   * A `TracerBackend`, so that `qira trace --tracer angr BINARY` works; angr runs in-process and
     is not live, so the backend writes the whole log at the end.
   * The architectures both `core/arch.py` and angr have; test on x86_64, and on i386 if a test
     binary exists.

**Verification**
* Unit: the register-offset mapping, the event-to-record conversion on hand-made events.
* Functional (skip without the `angr` extra): `qira trace --tracer angr tests/fixtures/bin/loop`,
  compared with the plugin's trace of `loop` using `tests/compare_traces.py` on the main binary's
  instructions only (angr replaces libc with SimProcedures): the pc sequence, and register values
  and memory writes at matching instructions; the differences are listed. `qira.core` opens the
  trace and `qira serve --port 3012` shows it (`test_ui.py`-style check).
* `uv run pytest` passes with and without the extra.

**Done when:** these checks pass and `tracers/angr/` is gone (moved into `src/qira/core/`).

### Task 25 — Python 2 residue, part 2: the concrete executor on claripy

**Branch:** `feature/py3-validate` · **Report:** `docs/tasks/25-py3-validate.md`

**When:** after Task 7 (the `angr` extra brings claripy).

**Goal:** `qira check-trace TRACE` re-runs each traced instruction's semantics and reports where
the trace disagrees, so it can check the tracer (Stage 1A).

**Steps**
1. **Replace `bitvector.py` with claripy** (`BVV` and its bit-vector operations); do not port the
   custom `ConcreteBitVector`, delete the file. Property-test claripy against the old semantics
   (widths, signed ops, shifts, concat/extract) with Hypothesis.
2. Port `concrete_execution.py` to `src/qira/core/validate/` on claripy: memory as `bytes`,
   `items()`, real lists, `logging` instead of `print`, results returned instead of printed.
3. Replace `program.static[addr]['instruction']`: lift the instruction bytes read from the trace at
   that clnum with `bap.disasm`. Replace the `libraries` argument with module ranges from the
   trace (`_base`/pmaps).
4. `qira check-trace TRACE`: errors and warnings as a table, non-zero exit on errors.
5. **BAP:** the Python bindings call the `bap` OCaml executable, which Debian 13 does not package.
   If nixpkgs builds it, add it to `devenv.nix` and ask the user to enter the shell once. If not,
   port and unit-test everything except the lift, skip the BAP test, and say so. The report weighs
   lifting with pyvex/angr instead (the `angr` extra installs them) and proposes one.

**Verification**
* Unit: the claripy property tests; the executor on hand-made states (no BAP).
* Functional (skip without BAP or its replacement): `check-trace` on a plugin trace of `loop` is
  clean, and on a copy with one register record changed it reports that clnum.

**Done when:** these checks pass and `tracers/concrete_executor/` is gone.

### Task 26 — Python 2 residue, part 3: IDA plugin, CTF scripts and autogen

**Branch:** `feature/py3-ida-scripts` · **Report:** `docs/tasks/26-py3-ida-scripts.md`

**When:** after Task 7 (the `manual` group) and Task 28 (`qira run --server` for the CTF scripts).

**Goal:** the last kept Python 2 files run on Python 3.13.

**Steps**
1. **IDA plugin** (`ida/python/qira.py`). Port to Python 3 for IDA 7.4 and later: `bytes`/`str` in
   the WebSocket handshake and framing, `in` instead of `has_key`, real `except` clauses. Moving to
   the IDA 9 API stays in TODO.md. Rule 11: **replace the embedded `SimpleWebSocketServer` with the
   `websockets` library** (delete the ~640-line vendored server; no fallback). Package the plugin
   as a small installable distribution (`ida/pyproject.toml`, e.g. `qira-ida`) that depends on
   `websockets`; it is installed into IDA's bundled Python (`"$IDADIR"/python3 -m pip install ida/`
   or `uv pip install --python "$IDADIR"/python3 ./ida`), separate from the main `.venv`. Add the
   install steps to `docs/deploy.md` (supporting systems).
2. **CTF scripts** (`tests_manual/ctf/*.py`): Python 3 with `bytes`; pwntools
   (`remote(...).interactive()`) where they used `telnetlib`; host and port become arguments with
   the current defaults (4000, or 2323 for `ezhp_live.py`).
3. **`tests_auto/autogen.py`:** run it with `--dwarf` on loop, forktest, heaptest, test64 and echo
   (output in the git-ignored `tests_auto/binary-autogen/`) and fix what breaks. If it builds
   `heaptest/test64/echo`, say whether they can replace the Stage 0 gaps (see "Carried over").
4. **Plan:** update §1D, Task 6's remove and keep lists, and the status section.

**Verification**
* Unit: the IDA WebSocket server with stub `idaapi`/`idc` modules and the `websockets` client: the
  handshake, a `setaddress` message, and a message from the plugin to the client.
* Functional: each CTF script compiles and imports; if `qira run --server --socat-port 4010` can
  start `tests_manual/ctf/hitcon/*-stkof`, run `stkof_exploit.py --port 4010` against it, otherwise
  give the reason. The inventory check finds no Python 2 file outside Task 6's removal list.

**Done when:** these checks pass and the report lists every file with its result.

### Task 6 — Remove the legacy code

**Branch:** `feature/remove-legacy` · **Report:** `docs/tasks/6-remove-legacy.md`

**When:** after Stage 2 (Tasks 18–29) and Tasks 7, 25 and 26: the click CLI and the FastAPI server
do everything the legacy middleware did (Task 28), the Socket.IO adapter serves `web/` from the core
(Task 21), and no Python 2 file is left outside the removal list.

**Goal:** the repository contains only the modernized code (plus `web/` and the adapter, which
Stage 3 replaces). No Python 2 code, no QEMU fork, no `qira.legacy`.

**Remove**

* `middleware/` (the `qira.legacy` package) and `static2/`, their mapping in `pyproject.toml`, the
  `qira-core` alias (Task 28) and the legacy-only dependencies (`flask`, `flask-socketio`,
  `simple-websocket`; Pillow stays, `core/analysis.py` uses it). `web/` is remapped from
  `qira.legacy.web` to a package under `qira.server`.
* The legacy tracer: `tracers/qemu_build.sh`, `tracers/qemu/`, `extra/qemu_mods/`, `tracers/pin/`
  and `tracers/pin_build.sh` (PIN is not carried over).
* `extra/` (old experiments, meteor server, CDA, website), `ida/bin` and `ida/libs` (prebuilt
  plugins; see TODO.md), `fetchlibs.sh` (replaced by the `ld_prefix` setting), `run_tests.sh` (its
  integration step runs a path that does not exist), `run_tests_static.sh` (runs
  `static2/testing.py`), `tests/testvm/` (legacy Vagrant harness) and the old `install.sh` (Task 4
  writes a new one). (`.travis.yml`, `requirements.txt` and the root `setup.py` are already gone.)
* Tests that only test removed code (today: `tests/unit/test_qira_log.py`, `test_qira_program.py`,
  `test_static2.py`, `tests/functional/test_qira_program_runs.py`, and, marked by Task 28 as
  legacy-only: `tests/unit/test_cli.py` (the legacy launcher's `qira_is_running`/`--server` check;
  `tests/unit/test_cli_run.py` covers the new one), `tests/functional/test_webserver.py` (the Flask
  server; `tests/unit/test_server_legacy_socketio.py` covers the adapter),
  `tests/functional/test_startup.py::test_legacy_launcher_is_still_reachable` and
  `::test_legacy_is_under_qira_legacy`); keep fixtures that the new tests use.
* Mentions in `README.md`, `CLAUDE.md` and this file that describe removed code as current (the
  `cleanup-steward` agent finds them).

**Keep:** `web/` and the Socket.IO adapter (until Stage 3), `samples/` (local only), the golden
fixtures, `tests_manual/windows/` (deferred Stage 1B), and what Tasks 7/25/26 ported.

**Steps:** first move the test tooling off `qira.legacy` (I14): `tests/compare_traces.py` and
`tests/conftest.py` import `qira_log` and `qira_config`; switch them to `qira.core.log` and
`qira.config`. Then list every file to delete with the reason in the report, and delete in small
commits (one area each); after each, `uv sync`, `uv run pytest`, `./qira run tests/fixtures/bin/loop`
(port 3012) and `test_ui.py` must still pass.
`grep -rn "qira.legacy\|middleware/\|static2" --include=*.py --include=*.toml --include=*.nix`
must find nothing outside docs history.

**Verification:** unit and functional: the whole suite after each deletion commit; ui:
`test_ui.py` and `test_interactive_ui.py` against `./qira run`.

**Done when:** the checks above pass, `git ls-files` shows no Python 2 or legacy-tracer files, and
the report lists what was removed and anything kept on purpose.

### Task 4 — Install on Debian 13 (changed after Task 1)

**Branch:** `feature/install-debian13` · **Report:** `docs/tasks/4-install-debian13.md`

**When:** after Task 6.

**Why it changed:** development uses devenv + uv (`devenv.nix`, `.envrc`, `.env`), so `install.sh`
no longer has to build a Python environment. It runs **after Task 6**, so it installs the modern
stack (the click CLI from Stage 2, the plugin tracer) and never the legacy code. The Docker
deployment (Task 23) is the other install path.

**Goal:** on a fresh Debian 13 checkout, `./install.sh` installs a working `qira` command
(including the tracer) as a normal user, and the devenv shell can trace as well.

**Requirements**

* `#!/usr/bin/env bash`, `set -euo pipefail`, `--help`, idempotent (a second run is quick and safe).
* **No sudo inside.** Check system packages with `dpkg-query -W`. If any are missing, print one
  line `sudo apt-get install -y …` with exactly the missing packages and exit non-zero. For the
  tracer build: `build-essential git meson ninja-build pkg-config libglib2.0-dev python3-venv flex bison`
  (docs/tracer-assessment.md, section 6).
* Python: require `uv` on `PATH` (from the devenv shell or the official installer into
  `~/.local/bin`; print how and exit non-zero if missing), then `uv tool install --force .`.
* Tracer: the step in `docs/tracer-assessment.md` ("Exact `install.sh` step for Task 4"): build
  QEMU v11.1.x `*-linux-user --enable-plugins` from the GitHub sources and the plugin from
  `tracers/qemu-plugin/` (Meson), install into `${XDG_DATA_HOME:-$HOME/.local/share}/qira/tracers/`,
  behind `--with-tracer` (default on). Never fails the install when the tracer is skipped, but says
  so. The devenv shell already has `qemu-user` (Task 5).
* An installed copy already looks for the tracer in that folder (`qira.config`, since the Task 1
  follow-ups; `QIRA_TRACER_DIR` stays an override).
* Write it from scratch (Task 6 deleted the old one); on anything other than Debian/Ubuntu, print
  what is needed and exit.
* `--skip-tests` turns off a final `uv run pytest` (run from the checkout).
* Update the install section of `README.md` (development: devenv; usage: `./install.sh`; Docker:
  `docs/deploy.md`).
* **Decision point: devenv.** The report compares keeping devenv + direnv for development with
  plain Debian 13 + uv + `./install.sh --with-tracer`, or the Docker image as the dev environment:
  setup time, update path (`devenv.lock` vs. pinned tags), what Claude's sandbox can do with each
  (I3), and the Nix-Python issue (I10). The user decides. Until then devenv stays: it is the only
  packaged source of a plugin-enabled QEMU 11.1.x on this host.

**Verification**

* Unit: none (a shell script); `shellcheck install.sh` if available (the user can add it to
  `devenv.nix`; otherwise say so).
* Functional, in a fresh clone with uv's tool folders in `$TMPDIR`:
  `git clone -b feature/install-debian13 . $TMPDIR/qira-install && cd $TMPDIR/qira-install && UV_TOOL_DIR=$TMPDIR/uv-tools UV_TOOL_BIN_DIR=$TMPDIR/uv-bin XDG_DATA_HOME=$TMPDIR/share ./install.sh`.
  Run it twice. Then `$TMPDIR/uv-bin/qira --help`, and `qira config show` from the installed tool
  shows the tracer in `$TMPDIR/share/qira/tracers/`. Downloading the QEMU sources from github.com
  works in the sandbox; if the build is too slow for one session, say so and test `--with-tracer`
  off.
* Missing-package path: the script appends `$QIRA_EXTRA_PKGS` to its package list, so
  `QIRA_EXTRA_PKGS=does-not-exist ./install.sh` must print the apt line and exit non-zero.

**Done when:** both runs finish without a sudo prompt, the installed `qira` finds its tracer
without `QIRA_TRACER_DIR`, the tests pass, and the report shows the output.

### Task 30 — Stage 3: frontend scaffold and the trace views

**Branch:** `feature/ui-scaffold` · **Report:** `docs/tasks/30-ui-scaffold.md` · **§5**

**When:** after Task 6 (and Task 4). **Needs from the user first:** Node.js (LTS) in `devenv.nix`
and one shell entry, and `registry.npmjs.org` in the sandbox's allowed domains (I3); without them
the task stops at step 1 and says so (open question 7).

**Goal:** a React app on the v1 API that shows a trace: timeline, controls, instructions,
registers, memory, data changes and strace.

**Steps**
1. `frontend/`: Vite + React + TypeScript (strict), `npm ci` from a committed lockfile; types from
   the OpenAPI spec (`openapi-typescript`, `npm run gen:api`) and a small typed fetch client;
   TanStack Query; Zustand for `forknum`, `clnum`, `iaddr`, `daddr`, `cview`.
2. The §5 layout with `react-resizable-panels` (saved in localStorage); the read-only panes, with
   the colour semantics and keyboard shortcuts of README "UI"/`web/client/controls.js`.
3. Served by FastAPI `StaticFiles` at `/`; `web/` moves to `/legacy/` until Task 32. Docker:
   the `frontend-build` stage (`npm ci && npm run build`) copied into the runtime image.

**Verification**
* Unit: Vitest for the store, the fetch client and each pane with mocked API data.
* UI: a Selenium smoke test (pytest, headless Firefox): open `/`, see the `loop` trace, step clnum
  with the keyboard, registers and memory update.

**Done when:** the smoke test passes locally and `npm run test` is green.

### Task 31 — Stage 3: live data, run console, forks and threads

**Branch:** `feature/ui-live` · **Report:** `docs/tasks/31-ui-live.md` · **§5**

**When:** after Task 30.

**Goal:** the new UI does what the interactive test needs without a terminal or the CLI.

**Steps**
1. `useQiraSocket`: one WebSocket per tab with reconnect; streamed messages (Task 20) update the
   Query cache and the store.
2. Run panel and console (xterm.js): start or re-run the binary with arguments; stdin/stdout over
   `run.stdin`/`run.stdout`.
3. Forks: a timeline context menu creates a fork at the selected clnum with the pending register and
   memory edits (`POST …/fork`) and deletes forks.
4. Threads (1E): one timeline lane per thread with spawn/exit markers, a thread selector, next/previous
   instruction in this thread, registers of the selected thread.
5. Static/graph tab (when `with_static`).
6. Update `docs/interactive-test.md`: the same steps through the run console and the fork menu,
   with the terminal/`nc` path kept as an alternative.

**Verification**
* Unit: Vitest for the socket hook (mock server), the console and the fork menu.
* UI: `test_interactive_ui.py` extended to drive the session through the run console and the fork
  menu; the thread lanes for `threads`; also against the compose stack (`test` profile, user run).

**Done when:** these tests pass locally and §3 1E's UI part shows the threads of `threads.c`.

### Task 32 — Stage 3: user test rounds and removing `web/`

**Branch:** `feature/ui-signoff` · **Report:** `docs/tasks/32-ui-signoff.md` · **§5**

**When:** after Task 31. **User step U2:** the user runs `docs/interactive-test.md` on the new UI in
the compose stack (as often as needed) and lists what to change.

**Goal:** the user signs off the new UI; the legacy UI and the adapter are gone.

**Steps**
1. Fix what the user's rounds find (one commit per item; the report keeps the list).
2. After the sign-off: delete `web/`, `src/qira/server/legacy_socketio.py`, the `/legacy/` mount,
   `python-socketio` and the tests that only cover the adapter; `cleanup-steward` for stale mentions.

**Verification:** the whole suite, Vitest, the Selenium smoke and interactive tests against the
compose stack (user run).

**Done when:** §5 "Done when" holds: the smoke test passes in CI against the Docker image, the user
has signed off (U2), and `web/` and the adapter are removed. **QIRA on Linux is then complete.**

### Deferred: Windows under Wine (Stage 1B)

The user decided on 2026-12-11 to finish Linux and QIRA fully first; Tasks 17 and 24 wait until
the user resumes Windows work. Their plans are kept as written. When they resume, re-check them
against the code (the CLI is `qira trace` after Task 28, the settings are pydantic-settings after
Task 18, and the Docker image would need a Wine build argument).

### Task 17 — Stage 1B: Windows part 1 — Wine under the QEMU plugin (spike) — **deferred**

**Branch:** `feature/wine-spike` · **Report:** `docs/tasks/17-wine-spike.md` · **§3:** 1B (step 1)

**When:** deferred until the user resumes Windows (after Stage 3). Technically it needs Tasks 12,
14 and 16 in `develop` (Wine starts several threads, so the tracer must handle them) and
`feature/trace-env` (a traced program gets a minimal environment, so Wine's variables must be passed
through explicitly). **Needs from the user first:** Wine in the devenv shell (open question 4) and
one shell entry; without it the task stops at step 1 and says so. Rule 8 is relaxed for the
`core/tracers/wine.py` backend this task adds.

**Goal:** a **time-boxed go/no-go** (one session) on tracing Windows binaries by running them under
Wine inside `qemu-x86_64` with the plugin, with the evidence in the report. PE module tracking and
filtering are Task 24 and only happen on a go.

**Steps**
1. **Environment.** Check `wine --version` (and `wine64`, if the package has it) in the devenv
   shell. Use a throw-away prefix: `WINEPREFIX=$TMPDIR/wineprefix`, `WINEDEBUG=-all`, no display
   (`$HOME` is read-only, I3). Run `wineboot -i` natively once to create the prefix; record the
   time it takes. Run `tests_manual/windows/fibonacci64.exe`, `fibonacci32.exe` and `paris.exe`
   **natively** under Wine first: this is the baseline output each traced run must match.
2. **Under QEMU, no plugin.** Run the same three under `qemu-x86_64 <wine loader> <exe>`. Known
   risks to check and record: Wine's loader `exec`s its preloader and `wineserver`, and an `exec`
   under qemu-user runs the new program natively, outside QEMU (find out which process the PE
   code runs in, and whether `WINELOADERNOEXEC` or starting the preloader directly keeps it under
   QEMU); the preloader's address-space reservations; signals. 32-bit PE: check whether the
   package's WoW64 mode runs it in the 64-bit process (then `qemu-x86_64` suffices) or needs
   `qemu-i386`.
3. **Under QEMU with the plugin.** Same runs with `-plugin libqira.so,dir=…,run=…,asm=…`, libraries
   traced (`tracelibs=on`) and not. Record clnum counts, thread counts (`_threads.jsonl`), run time,
   trace size, and whether instructions in the PE image range (LIEF `imagebase` + sections) appear
   in the log.
4. **Minimal backend** (on go, or as far as it gets): `core/tracers/wine.py`, a `TracerBackend`
   that wraps the `qemu_plugin` backend: `qira-core trace` sends a binary that
   `core/binary.identify` reports as `os="windows"` to it. It runs the Wine loader under
   `qemu-x86_64`, passes `WINEPREFIX`/`WINEDEBUG` through the guest environment (`guest_env`
   extra variables, recorded in `meta.json`), and records `os: "windows"` in `meta.json` if the
   model allows it without a format change (otherwise leave it to Task 24). Settings: a
   `QIRA_WINE` path (default: `wine` on `PATH`) and `QIRA_WINE_PREFIX`; add both to
   `.env.example`. Fork/replay of a Wine trace is out of scope (say what happens if it is tried).
5. **Decision.** **Go** if `fibonacci64.exe` (at least) runs to completion under the plugin with the
   native output, and the core can open the trace and finds instructions in the PE image.
   **No-go** otherwise: keep PE view-only, record the evidence (commands, output, the failing
   step), drop Task 24 from the queue and route Windows tracing to Stage 5 (DynamoRIO).
6. **Plan.** Update §3 1B, the order table, the queue (Task 24 kept or dropped), the open issues
   and README.md's Windows section in the same branch (rule 8).

**Verification**
* Unit: the `wine` backend's command line and environment (Wine variables passed through, nothing
  else from the caller's shell), the `os="windows"` dispatch in `qira-core trace`, the new settings
  in `qira.config`. No Wine or QEMU needed.
* Functional (skip with a reason when Wine is missing, `-ra`): `qira-core trace
  tests_manual/windows/fibonacci64.exe` exits 0, its stdout equals the native Wine run's, the
  trace opens through `qira.core` and has at least one `I` record inside the PE image range.
  Same for `fibonacci32.exe`/`paris.exe` where they run; the report lists each result.
* The whole suite stays green without Wine (`uv run pytest`).

**Done when:** either `qira-core trace tests_manual/windows/fibonacci64.exe` produces a trace whose
instructions include the PE image and the functional test passes, or the report records a no-go
with evidence, Task 24 is dropped and Windows is routed to Stage 5.

### Task 24 — Stage 1B: Windows part 2 — PE modules, filtering, `meta.json` (only on a go) — **deferred**

**Branch:** `feature/wine-pe-modules` · **Report:** `docs/tasks/24-wine-pe-modules.md` · **§3:** 1B (steps 2–5)

**When:** deferred with Task 17; after Task 17 is in `develop` **with a go**. On a no-go this task
is dropped.

**Goal:** a Wine trace that shows the program, not Wine: the main PE module is traced by default,
its modules are known, and `meta.json` says it is Windows.

**Steps** (implements §3 1B steps 2–5)
1. **Module tracking:** from the plugin's openat/mmap tracking (Task 11), detect the mappings of
   the PE image and its DLLs; parse each with LIEF (sections, entry point, exports). Store the
   module list in a sidecar or in `meta.json` (decide in the report; a `meta.json` change gets
   `format_version` 3 and `core/db.py` accepts it).
2. **Filtering:** trace only the main PE module by default: the plugin's existing `gate=` at the PE
   entry point, plus a new `filter=<ranges>` plugin argument for the image ranges (§3 1A; the plugin
   has no `filter=` yet). `QIRA_TRACE_LIBRARIES` (and a new `qira-core trace --trace-libraries`
   option) includes DLLs. Wine's loader and the Unix side are never traced.
3. **meta.json:** `os: "windows"`, `image_base`, the module list (`core/models.py`, `TraceMeta`).
4. **Static and strace:** `core/static` loads the PE (names from exports); `_syscalls.jsonl`
   entries stay Linux syscalls, marked by the trace's `os`.

**Verification**
* Unit: module detection from synthetic mmap records + a LIEF-parsed PE from `tests_manual/windows/`;
  the `meta.json` model round-trip (old formats still load); the filter ranges.
* Functional (skip without Wine): `qira-core trace tests_manual/windows/fibonacci64.exe` gives a
  trace whose `I` records are **all** in the PE image by default, and DLL ones too with
  `--trace-libraries`;
  `meta.json` has `os`, `image_base` and the modules; export names resolve in `core/static`.

**Done when:** the functional tests pass on `fibonacci64.exe` (and on the 32-bit binary if Task 17
found it runs), and §3 1B's "Done when" holds.

---

## 1. Current-state assessment

### Components

| Component | Location | State |
|-----------|----------|-------|
| Tracer | `tracers/qemu_build.sh` → `geohot/qemu@qira`; patches in `extra/qemu_mods/{tci.c,main.c,strace.c,disas.c}` | QEMU 2.x fork using the TCG interpreter (TCI). Does not build on modern toolchains (README notes 18.04 already fails). `tracers/qemu/qira-*` are symlinks into the `qemu/` clone, so they are broken until it is built; on Debian 13 the only build is in the `qira-legacy` podman image (see Task 2). Task 3 decided to replace it with a QEMU 11.1 plugin ([assessment](docs/tracer-assessment.md)); Task 5 builds the first version. |
| Alternative tracer | `tracers/pin/qirapin.cpp`, `tracers/pin_build.sh` | Intel PIN tool, used on macOS / optional on Linux. Tied to an old PIN release. |
| Trace database | `qiradb/src/qiradb/` (`Trace/Trace.{h,cpp}`, `qiradb.pyx`; was `middleware/qiradb/`) | C++ reader of the mmap'd change log. Since Task 1: Cython 3, C++17, `std::unordered_map` on every compiler. Since Task 13: its own distribution (uv workspace member) with a reproducible wheel and the conformance suite `qiradb/tests/`. Memory history is a `std::map<Clnum,uint8_t>` **per byte**, which uses a lot of RAM. |
| Middleware | `middleware/*.py` | Since Task 1: Python 3.13, Flask 3 + Flask-SocketIO 5 (threading mode), installed as package `qira.legacy` (since the Task 1 follow-ups). The tracer is started with `subprocess` (the socat bind server in a thread); `os.execvp` only when another QIRA already runs. Still: argparse CLI, global mutable config in `qira_config.py` (paths overridable with `QIRA_*` variables / `.env`). |
| Static analysis | `static2/` | Ported to Python 3 in Task 1 (capstone 5, pyelftools 0.33). Pickle-based cache in `/tmp/qira_static_cache/`. |
| Frontend | `web/` | jQuery 2, a Meteor shim (`fakemeteor.js`), wcDocker, socket.io client 4.8 (updated in Task 1) with one shared connection (`early.js`). Checked by `tests/ui/test_ui.py` (Selenium, headless Firefox). |
| Dependencies / dev env | `pyproject.toml`, `uv.lock`, `devenv.nix`, `.envrc`, `.env.example` | Since Task 1: current versions locked by uv; devenv + direnv dev shell; `requirements.txt` removed. |
| Install / CI | `install.sh`, `docker/Dockerfile`, `.github/workflows/ci.yml`, `run_tests.sh` | `install.sh` installs `python` (2) and builds the QEMU fork. Since Task 1 the Python side is a uv project (`pyproject.toml`, `uv.lock`, `uv run pytest`); Task 8 replaced the dead `.travis.yml` with GitHub Actions (`.github/workflows/ci.yml`). `docker/Dockerfile` builds the port with upstream QEMU + plugin on `debian:13`/`ubuntu:26.04`; the `qira-legacy` image is built from a commit before Task 1 (e.g. `862c3aa`), where the Dockerfile was still ubuntu:16.04. |

### Trace format (must be preserved or versioned)

* **Change log** `TRACE_FILE_BASE/<id>`: array of 24-byte records `struct change { u64 address; u64 data; u32 clnum; u32 flags; }`
  (`middleware/qira_log.py`, `Trace.h`). Record 0 is a `logstate` header
  (`change_count`, `changelist_number`, `is_filtered`, `first_changelist_number`, `parent_id`, `this_pid`).
* **Flags**: `IS_VALID 0x80000000`, `IS_WRITE 0x40000000`, `IS_MEM 0x20000000`, `IS_START 0x10000000`,
  `IS_SYSCALL 0x08000000`, `SIZE_MASK 0xFF` (size in bits).
  Types: `I` instruction start, `L`/`S` memory load/store, `R`/`W` register read/write.
* **Register addressing**: a register change's `address` is its byte offset into the guest
  `CPUArchState` (`track_read`/`track_write` in `tci.c`). qiradb maps it as
  `registers_[address / register_size]` for `address < register_size * register_count`
  (`Trace.cpp:212`). The register name lists in `middleware/arch.py` (with `None` padding) mirror that
  layout. **A new tracer must emit `index_in_arch_list * regsize` as the address.**
* **Kernel writes**: bytes the kernel writes into guest memory during syscalls are recorded as
  1-byte `S` changes (`track_kernel_write`).
* **Sidecar files**: `<id>_strace` (`"<clnum> <pid> <syscall text>"`), `<id>_base` (`/proc/maps`-like
  lines, used by `Trace.load_base_memory`), `<id>_mods` (memory/register edits injected at fork time),
  `<id>_images/` (PIN image dumps), and a **global** `/tmp/qira_asm` disassembly file.

### Fork / replay protocol

The `forkat` handler (`middleware/qira_webserver.py`) writes `<next_id>_mods` and re-executes the
tracer with `-qirachild "<parent> <clnum> <id>"`. The patched QEMU replays the parent log
(`run_QIRA_log_from_fd` in `tci.c`) up to `clnum`, applies the mods, and continues tracing as a new fork.
`qira_socat.py` gives the same behaviour for network services (`--server`, ports 4000/4001).

### Socket.IO surface (namespace `/qira`)

Client → server: `forkat`, `deletefork`, `doslice`, `doanalysis`, `getclnum`, `getchanges`,
`navigatefunction`, `getinstructions`, `getmemory`, `getregisters`, `setfunctionargswrap`,
`getnames`, `gotoname`, `settags`, `getstaticview`, `make`.
Server → client: `pmaps`, `maxclnum`, `arch`, `setpicture`, `strace`, `slice`, `clnum`, `changes`,
`setclnum`, `instructions`, `memory`, `registers`, `names`, `setiaddr`, `flat`, `function`.
HTTP: `/hasstatic`, `/gettagsa`, `/gettagss`, `/dot`, static files.

### Windows support today

`qira_program.py:identify_program` detects PE32/PE32+ but only "runs the server". Windows binaries
can be viewed only from a trace produced elsewhere (e.g. `tests_manual/windows/fibonacci64/`).

### Legacy to retire

Clean break: everything legacy is deleted in **Task 6** (after Stage 2 and Tasks 7, 25, 26): `middleware/`
(`qira.legacy`), `static2/`, the QEMU fork and its patches, PIN, `extra/`, `ida/bin` + `ida/libs`,
`fetchlibs.sh`, `run_tests.sh`, `run_tests_static.sh` and the old `install.sh` (`.travis.yml` was
already removed in Task 8). `web/` goes in **Stage 3** (Task 32), together with Stage 2's Socket.IO adapter.

### Key risks

| Risk | Mitigation |
|------|------------|
| Fork-at-clnum replay needs register/memory **write** APIs (QEMU 10.1) and the syscall filter (11.0); the plugin API also changes between releases (API 7 changed every callback signature). | Pin QEMU 11.1.x, build the plugin against that header, check the API version at load; document a degraded mode (fork = fresh re-run without injected mods) if replay proves unreliable. |
| Per-instruction register diffing through the plugin API is slow. | Cache register handles, only read the registers listed in the arch descriptor, use per-vCPU scoreboards, and benchmark against the old tracer. |
| Wine under `qemu-user` is fragile (preloader, address-space reservations, signals). | Stage 1B starts with a time-boxed spike that has an explicit go/no-go. Stage 5 (DynamoRIO) is the fallback and long-term path. |
| qiradb memory use on long traces. | Out of scope for the upgrade (see TODO.md "qiradb C++ modernization"); Stage 4 Rust rewrite addresses it. |

---

## 2. Stage 0 — Baseline and repo hygiene — **done**

**Goal (met):** be able to prove that the new stack produces the same results as the old one.

Done in **Task 8** ([report](docs/tasks/8-stage0-ci.md)) and **Task 9**
([report](docs/tasks/9-stage0-golden.md)); see also "Done so far" above:

* **CI and packaging** — ruff (lint+format) + mypy + pre-commit gates, GitHub Actions
  (`.github/workflows/ci.yml`) replacing Travis, and the suite moved to `tests/{unit,functional,ui}/`.
* **Golden fixtures** — `tests/compare_traces.py export` plus committed fixtures for `loop`
  (plugin capture) and `hello_trace` (i386) under `tests/fixtures/golden/`, checked by
  `tests/functional/test_golden.py`.

Still open (not blockers, picked up later): the libc-matched **legacy** golden captures and the
autogen binaries `heaptest/test64/echo` need Task 26 (`autogen.py`) or a user podman capture (see
[Legacy reference](#legacy-reference-podman-image-qira-legacy)); `forktest` is built from
`tests/fixtures/src/` since Task 15. The orphan PhantomJS script `tests/load_page.js` was dropped
(commit 75d0961 on `chore/docs-update`).

The target package tree the remaining stages fill in (legacy modules are deleted as their
replacements land, Task 6):

   ```
   src/qira/core/        # tracer drivers, log I/O, qiradb wrapper, analysis, static
   src/qira/server/      # FastAPI app (Stage 2)
   src/qira/cli/         # click CLI
   src/qira/config.py    # pydantic-settings (Stage 2, stub in Stage 1)
   qiradb/               # native extension
   tracers/qemu-plugin/  # QEMU TCG plugin (Stage 1A)
   frontend/             # React app (Stage 3)
   tests/                # pytest suites + fixtures
   docker/               # Dockerfile, compose
   ```

---

## 3. Stage 1 — Core

**Goal:** a modern tracer and a Python 3 core library that can trace a binary and answer queries,
with no web stack involved.

> This section is the **design reference**. The actionable, one-session units are **Tasks 10–17
> and 24** in the [Task queue](#task-queue-debian-13-track): 1D → Tasks 10 (foundation) + 14 (rest);
> 1A → Tasks 11 + 11b (x86_64 fidelity) + 12 (multi-arch) + 15 (fork); 1C → Task 13; 1E → Task 16;
> 1B → Task 17 (spike) + 24 (PE modules, on a go). 1A, 1C, 1D and 1E are done (
> 1A lacks only a legacy-tracer throughput figure, see its "Done when"), so Stage 1 is complete for
> Linux. **1B is deferred** (the user's decision of 2026-12-11: Linux first).

### 1A. QEMU TCG plugin tracer (`tracers/qemu-plugin/`)

Replace the QEMU fork with a plugin (`qira.c` → `libqira.so`) that loads into **unmodified upstream
QEMU** `*-linux-user` builds via `-plugin`. **Pin QEMU 11.1.x** (plugin API 7: register/memory write
APIs since 10.1, syscall filter since 11.0, `userdata` in every callback since 11.1; see
[docs/tracer-assessment.md](docs/tracer-assessment.md)). Check the plugin API version at load time.
Task 5 delivers the first slice (x86_64, no fork); this section is the rest.

| Old (`tci.c` patch) | New (plugin API) |
|---|---|
| `IS_START` per instruction | `qemu_plugin_register_vcpu_tb_trans_cb` → per-insn `register_vcpu_insn_exec_cb`; increments clnum, records pc and size |
| `track_load`/`track_store` | `qemu_plugin_register_vcpu_mem_cb` + `qemu_plugin_mem_get_value` (value of the access) |
| `track_read`/`track_write` (registers) | `qemu_plugin_get_registers` once per vCPU, then `qemu_plugin_read_register` at instruction boundaries; diff against the previous values and emit `W` records. The API cannot see register **reads**: derive `R` records from capstone (`regs_access`) if the UI needs them. Map plugin register names (gdb names: `rax rbx rcx …`) → `arch` descriptor index so `address = index * regsize`. |
| `track_kernel_write` | `vcpu_syscall_ret` callback: for syscalls known to write user buffers (`read`, `pread64`, `recvfrom`, `recvmsg`, `readv`, `getdents64`, `fstat`/`newfstatat`, …), read the buffer with `qemu_plugin_read_memory_vaddr` and emit byte `S` records |
| `-strace` text + `strace.c` | `vcpu_syscall`/`vcpu_syscall_ret` callbacks write `<id>_strace` (`clnum pid name(args) = ret`) and a structured `<id>_syscalls.jsonl`. Track `open/openat/mmap/mmap2` directly instead of parsing text in `read_strace_file`. |
| `target_disas` → `/tmp/qira_asm` | `qemu_plugin_insn_disas` → per-run `<id>_asm` (no global file, no `flock`) |
| `write_out_base` | Write `<id>_base` at the first instruction from the ELF program headers, the interpreter and tracked mmaps; validate against `-d page` output in tests |
| `-gatetrace`, `-tracelibraries`, `is_filtered_address` heuristic | Plugin args: `gate=0x…`, `tracelibs=on`, `filter=<ranges>`. Filtering uses real module ranges (from mmap tracking) instead of the hardcoded address heuristic. |
| `-qirachild "parent clnum id"` + `run_QIRA_log_from_fd` | Plugin args `parent=`, `start_clnum=`, `id=`. Replay as a deterministic re-run: until `start_clnum` the plugin returns the parent's syscall results through the syscall filter (QEMU ≥ 11.0) and writes the kernel-written buffers, then applies `<id>_mods` with the write APIs (≥ 10.1). The legacy approach (writing the parent's bytes without re-running) breaks for memory the child has not mapped yet. |
| guest `fork()` | On `clone`/`fork` returning 0 in the child, open a new log with `parent_id` set, same as today |

**Log format:** keep the 24-byte `struct change` and the `logstate` header unchanged so the existing
reader keeps working. Add a sidecar **`<id>.meta.json`** (pydantic model in the core):
`format_version`, `tracer` (`qemu-plugin`/`dynamorio`/…), `arch`, `register_names`, `register_size`,
`big_endian`, `binary_path`, `binary_sha1`, `parent_id`, `start_clnum`, `qemu_version`.

**Architectures:** i386, x86_64, arm (armel/armhf), aarch64, mips, mipsel, ppc. riscv64 is a cheap
extra once the arch descriptors are data-driven.

**Build:** Meson (`tracers/qemu-plugin/meson.build`, Task 12) against the pinned `qemu-plugin.h`:
`meson setup tracers/qemu-plugin/build tracers/qemu-plugin && meson compile -C tracers/qemu-plugin/build`.
The Docker builder stage compiles QEMU with
`--target-list=<arch>-linux-user,… --enable-plugins` and the plugin.

**Done when:**
* plugin traces of the golden binaries give the same instruction sequence (pc per clnum), memory
  writes and register values as the Stage 0 fixtures (allowing documented differences such as
  ASLR/base addresses) (**done in Tasks 11b and 12**, golden fixtures per arch);
* fork-at-clnum works on `forktest` / a modified register case (**done in Task 15**);
* throughput is measured and recorded (instructions/s vs. the legacy tracer) (**partly**: the
  plugin's rate is in the Task 5 and Task 16 reports; no legacy-tracer figure, since the legacy
  tracer only runs in the user's podman image).

### 1B. Windows, part 1 — Wine under the QEMU plugin — **deferred**

> Deferred until QIRA on Linux is complete (after Stage 3); Tasks 17 and 24 are kept at the end of
> the queue.

1. **Spike (time-boxed):** run `qemu-x86_64 -plugin libqira.so,… /usr/lib/wine/wine64 fibonacci64.exe`
   (and `qemu-i386` + `wine` for 32-bit) on the chosen base image. **Go** if
   `tests_manual/windows/fibonacci{32,64}.exe` and `paris.exe` run to completion with output.
   **No-go** → skip to Stage 5 for Windows and keep only trace viewing for PE files.
2. **Module tracking:** detect the PE image and DLL mappings from the openat/mmap tracking in 1A;
   parse PE headers with LIEF (or `pefile`) for section ranges, entry point and exports.
3. **Filtering:** trace only the main PE module by default (`gate` at the PE entry point, `filter`
   = image ranges). `--trace-libraries` includes DLLs; Wine's own loader and the Unix side are never traced.
4. **Arch/OS info:** `meta.json` gets `os: "windows"`, `image_base`, and a module list; static
   analysis loads the PE (names from exports, later PDB — see TODO.md).
5. **Syscalls:** under Wine the guest makes Linux syscalls; record them as-is but mark `os=windows`
   so the frontend can label the strace panel accordingly.

Step 1 is Task 17 (with a minimal `wine` backend); steps 2–5 are Task 24, only on a go.

**Done when:** `qira-core trace tests_manual/windows/fibonacci64.exe` produces a trace that the core
can query, and the instructions shown are in the PE image; or Task 17 records a no-go and Windows
tracing moves to Stage 5.

### 1C. qiradb — build fix and conformance suite (required minimum)

> **Done in Task 13** ([report](docs/tasks/13-qiradb-conformance.md)): `qiradb/` is a standalone
> setuptools + Cython distribution (uv workspace member) with a reproducible wheel built in the
> Docker `qiradb-build` stage and the CI `qiradb-wheel` job; the conformance suite and the C++
> benchmark baseline are in `qiradb/tests/` and `qiradb/benchmarks/`.

The full C++20/nanobind modernization has been moved to [TODO.md](TODO.md). The upgrade only needs:

1. **Build on modern Python** (done in Task 1 with `setup.py` + Cython 3 + setuptools; only the
   Docker/CI wheel build remains): replace `pyximport` / `qiradb.pyxbld` with a proper build
   (`pyproject.toml` + Cython 3 + setuptools/scikit-build-core) so `qiradb` is built as a wheel in
   Docker and CI. Fix compile errors on current GCC/Clang (C++17 flag, `std::unordered_map` with a
   hash for `pair<Address,char>` instead of the `__cplusplus == 201103L` check, Python 3 `str`/`bytes`
   in `qiradb.pyx`).
2. **Read `meta.json`:** the Python wrapper in `src/qira/core/db.py` takes register size/count and
   endianness from `meta.json` instead of constructor arguments derived from `arch.py`.
3. **Conformance suite** (`qiradb/tests/`): pytest tests on the golden logs and on small synthetic
   logs written with `core/log.py`, covering `get_maxclnum`/`get_minclnum`, `did_update` while a log
   is growing, `get_pmaps`, `fetch_registers`, `fetch_memory` (valid mask), `fetch_changes_by_clnum`,
   `fetch_clnums_by_address_and_type` (limits, ranges). Plus benchmarks with pytest-benchmark.
   This suite is the contract that any later backend (TODO C++ modernization, Stage 4 Rust) must pass.

**Done when:** the wheel builds in Docker/CI on Python 3.12+ and the conformance suite passes.

### 1D. Python core package (`src/qira/core`)

| Legacy | New | Notes |
|---|---|---|
| `middleware/arch.py` | `core/arch.py` | Arch descriptors as frozen dataclasses/pydantic models (`name`, `register_names`, `register_size`, `big_endian`, `call_mnemonics`, `qemu_target`, `capstone_mode`). Remove list mutation such as `arch.MIPSREGS[2:-1] = …`. |
| `qira_program.identify_program` | `core/binary.py` | Detect ELF / PE / Mach-O with pyelftools + LIEF; return a `BinaryInfo` model. |
| `qira_program.Program` / `Trace` | `core/program.py`, `core/trace.py` | No global `/tmp/qira_binary` symlink; no threads started from constructors; explicit `TraceStore(path)`. |
| `qira_program.execqira`, `qira_socat` | `core/tracers/{base,qemu_plugin,wine,pin}.py` | `TracerBackend` interface (`build_command`, `start`, `fork_at`); driven by `asyncio.create_subprocess_exec`, not `os.fork`. PIN is not carried over (removed in Task 6). |
| `qira_log.py` | `core/log.py` | Reader/writer for change logs + `meta.json` + `_mods`; fixes the Python 2 `write_log`. |
| `qira_analysis.py` | `core/analysis.py` | Port to Python 3; pure functions over a trace; keep `get_instruction_flow`, `get_hacked_depth_map`, `analyse_calls`, `get_vtimeline_picture`, `slice`. |
| `static2/` | `core/static/` | Port to Python 3, capstone 5, current pyelftools; replace pickle cache with JSON/SQLite under the configured cache dir. |
| `qira_config.py` | `qira/config.py` (stub) | Plain settings object passed in; filled by pydantic-settings in Stage 2. |
| `tracers/angr/angr_trace.py` | `core/tracers/angr.py` | **Task 7.** Rewritten for angr 9 as a `TracerBackend` (`qira trace --tracer angr`); writes the log with `core/log.py`. |
| `tracers/concrete_executor/` | `core/validate/` | **Task 25.** BIL concrete executor that checks a trace against the instruction semantics (`qira check-trace`); no `static2` dependency. |
| — | `core/models.py` | pydantic models shared with the API: `Change`, `RegisterSnapshot`, `MemoryBlock`, `Syscall`, `PageMap`, `Instruction`, `TraceInfo`, `ArchInfo`, `BinaryInfo`, `TraceMeta`. |

Also add a minimal click entry point (`qira trace BINARY [ARGS]...`) so the core can be used without
the server.

**Done when:** `qira trace tests/fixtures/bin/loop` produces a trace and a Python REPL can open it with
`qira.core` and get registers, memory, instructions and strace; unit tests for arch detection,
analysis and static pass on the golden fixtures (**done in Tasks 10 and 14**; the command is
`qira-core trace` until Stage 2 merges the CLIs).

### 1E. Multithreaded programs

**Goal:** a trace of a multithreaded program shows which thread ran each instruction, when each
thread was created (and by which thread) and when it exited, and the UI can follow one thread at
a time. A `fork()` stays a separate trace (as today); a thread is part of its process's trace.

| Layer | Change |
|---|---|
| Tracer (1A) | QEMU linux-user runs each guest thread on its own vCPU, in parallel. The plugin today assumes one vCPU (a global `clnum`, one syscall in flight). Move per-thread state into per-vCPU scoreboards; hand out `clnum` atomically and write records under one lock so the log stays ordered; map vCPU → guest TID from the `clone`/`clone3` return value and `vcpu_init`. Register diffs are per thread. |
| Format | The 24-byte `struct change` stays. New sidecars: `<id>_threads.jsonl` (`spawn`: tid, parent tid, clnum, start pc; `exit`: tid, clnum) and `<id>_tidmap` (sorted `u32 start_clnum, u32 tid` pairs, one per thread switch). `meta.json`: `format_version` 2, `threads: true`. Readers of version 1 treat the whole trace as one thread. In format 2 a record carries its own thread's clnum, so records can follow a later clnum's `I` record (Task 16; qiradb indexes them by clnum). |
| qiradb (1C, Stage 4) | Register history per thread (memory stays shared); `get_threads()`, `fetch_tid(clnum)`, and an optional `tid` filter on `fetch_registers`, `fetch_changes_by_clnum`, `fetch_clnums_by_address_and_type`. Conformance tests with a synthetic two-thread log. |
| Core (1D) | `core/models.py`: `ThreadInfo`; `core/trace.py` lists the threads; `get_instruction_flow` and the analyses accept a `tid`. |
| API (Stage 2) | `GET /api/v1/traces/{id}/threads`; a `tid` query parameter on the history endpoints; a WebSocket event when a thread spawns or exits in a live trace. |
| UI (Stage 3) | One lane per thread in the timeline with spawn/exit markers and a colour per thread; a thread selector; "next/previous instruction in this thread" keys; registers shown for the selected thread. The legacy `web/` UI is not extended. |
| Windows (1B, Stage 5) | Same model: Wine threads come through the QEMU plugin; DynamoRIO reports thread init/exit events. |

**Tests:** unit tests for the `_tidmap`/`_threads.jsonl` reader and writer (Hypothesis
round-trips) and the per-thread qiradb queries; a functional test that traces a new
`tests_auto/source-autogen/threads.c` (bounded loops in 2–3 pthreads; `tests_manual/thread_test.c`
loops forever) and checks the thread count, that each spawn clnum matches a `clone` return in
`_strace`, and per-thread register values; a UI test (Stage 3) for the lanes.

**Done when:** the functional test passes on x86_64 (**done in Task 16**), and the API (Stage 2) and UI (Stage 3)
show the threads of `threads.c`.

---

## 4. Stage 2 — Server (FastAPI)

**Goal:** a FastAPI service with a typed, versioned API, live streaming over WebSockets, and easy
Docker deployment. The legacy `web/` frontend is not ported to the new API; instead a thin,
temporary **Socket.IO adapter** keeps it working (see below), so there is a usable UI after Task 6
removes the legacy backend and until Stage 3 replaces `web/`.

> This section is the **design reference**. The actionable one-session units are in the
> [Task queue](#task-queue-debian-13-track), in this order: config + CLI package → Task 18; run
> manager + `--server`/socat → Task 22; REST read endpoints → Task 19; REST actions (runs, forks,
> analysis, static) → Task 27; WebSocket streaming → Task 20; Socket.IO adapter (serves `web/`
> properly, retiring the legacy Flask `serve()` + the `send_file` patch) → Task 21; `qira` cut-over
> → Task 28; Docker deployment + operating guide → Task 23; interactive user test → Task 29, then
> user step U1. It builds on `qira.core` (Stage 1D, Tasks 10/14) and reuses `core/models.py`.

### Configuration (`src/qira/config.py`)

`pydantic-settings` `BaseSettings`, env prefix `QIRA_`, `.env` file support, frozen. Built in
Task 18 as a **flat** model, one variable per field (approved by the user on 2026-12-11): the A3 names are flat, and pydantic-settings
cannot alias a flat variable to a nested field (a nested `tracer:` model would have needed a
custom settings source). Fields as built:

```python
class Settings(BaseSettings):   # src/qira/config.py, abridged
    trace_dir: Path = Path("/tmp/qira_logs")       # QIRA_TRACE_DIR
    asm_file: Path = Path("/tmp/qira_asm")         # QIRA_ASM_FILE (while the plugin takes asm=)
    cache_dir: Path = Path("/tmp/qira_static_cache")  # QIRA_CACHE_DIR or QIRA_STATIC_CACHE_DIR
    tracer_dir: Path                               # QIRA_TRACER_DIR; checkout tracers/ or XDG
    qemu_plugin: Path | None                       # QIRA_QEMU_PLUGIN; resolved: .plugin
    libs_dir: Path                                 # QIRA_LIBS_DIR (fetchlibs.sh; Task 6 decides)
    trace_libraries: bool = False                  # QIRA_TRACE_LIBRARIES
    trace_env: tuple[str, ...] = ()                # QIRA_TRACE_ENV, comma-separated (A10)
    host: Host = "127.0.0.1"                       # QIRA_HOST: IP address or host name
    port: Port = 3002                              # QIRA_PORT or QIRA_WEB_PORT
    socat_port: int = 4000                         # QIRA_SOCAT_PORT, <= 65534; .fork_port = +1
    with_static: bool = False                      # QIRA_WITH_STATIC
    cors_origins: tuple[str, ...] = ()             # QIRA_CORS_ORIGINS, comma-separated
    log_level: LogLevel = "INFO"                   # QIRA_LOG_LEVEL
    max_runs: PositiveInt = 4                      # QIRA_MAX_RUNS (Task 22)
```

The `/var/lib/qira/...` paths are set by the Docker image (Task 23) through the environment, not
as code defaults; a Wine path is added when Windows resumes. `.env.example` documents every
field (a test keeps it complete). Precedence: CLI options > environment > `.env` > defaults;
`qira-core config show` prints each value and its source.

### CLI (`src/qira/cli/`, click only; the package since Task 18, `qira-core` until Task 28)

```
qira run BINARY [ARGS]...   [-s/--server] [--gate-trace ADDR] [--trace-libraries]
                            [--static] [--no-run] [--keep-runs] [--host] [--port] [--socat-port]
qira serve                  # API + frontend only, open traces from the UI or API
qira trace BINARY [ARGS]... # Stage 1 command, no server
qira clean                  # replaces --flush-cache
qira config show            # print effective settings
```

`ipaddr` validation is replaced by pydantic types: port ranges, and `Host` for `--host`, which
accepts an IP address or an RFC 1123 host name (the user's decision of 2026-12-11; not resolved
until the server binds).

### REST API (`/api/v1`, pydantic request/response models, OpenAPI at `/api/v1/openapi.json`)

| Endpoint | Replaces |
|---|---|
| `GET /health` | — |
| `GET /program`, `GET /arch` | `arch` push, program info |
| `POST /runs` (binary, args, options) | `qira run`, re-run from UI |
| `GET /traces` | `maxclnum` push (per fork) |
| `DELETE /traces/{fork}` | `deletefork` |
| `POST /traces/{fork}/fork` (`clnum`, `pending` mods) | `forkat` |
| `GET /traces/{fork}/registers?clnum=` | `getregisters` |
| `GET /traces/{fork}/memory?clnum=&address=&length=` | `getmemory` |
| `GET /traces/{fork}/instructions?clnum=&before=&after=` | `getinstructions` |
| `GET /traces/{fork}/clnums?clnum=&types=&limit=` | `getclnum` |
| `GET /traces/{fork}/changes?address=&type=&start=&end=&cscale=&clnum=` | `getchanges` |
| `GET /traces/{fork}/navigate?clnum=&direction=` | `navigatefunction` |
| `GET /traces/{fork}/strace` | `strace` push (initial state) |
| `GET /traces/{fork}/slice?clnum=` | `doslice` |
| `POST /traces/{fork}/analysis` | `doanalysis` |
| `GET /traces/{fork}/timeline` | `setpicture` (initial state) |
| `GET /pmaps` | `pmaps` |
| `GET /static/names?addrs=`, `GET /static/goto?name=` | `getnames`, `gotoname` (names and tags need only a program; the views and edits need `QIRA_WITH_STATIC`, Task 21) |
| `GET/POST /static/tags` | `gettagsa`, `gettagss`, `settags` |
| `GET /static/view?address=&flat=&range=`, `GET /static/function/{addr}`, `GET /static/graph/{addr}` | `getstaticview`, `/dot` |
| `POST /static/make` | `make` |
| `PUT /static/function/{addr}/args` | `setfunctionargswrap` |

Addresses are sent as hex strings in JSON (64-bit values do not fit in JS numbers).

### WebSocket (`/api/v1/ws`)

* Envelope `{"type": str, "payload": …}`, validated with a pydantic discriminated union on both sides.
* Client → server: `subscribe {forks}`, `unsubscribe`, `run.stdin {run_id, data, eof}` (as built in Task 20;
  also server → client `trace.removed`, `run.started`, `error`, and `run.stdout` carries `raw` base64 bytes).
* Server → client (streamed): `trace.added`, `trace.updated {fork, minclnum, maxclnum}`,
  `timeline.updated {fork, picture}`, `strace.append {fork, entries}`, `pmaps.updated`,
  `analysis.ready {fork}`, `run.stdout {run_id, data}`, `run.exited {run_id, code}`.
* A background `TraceWatcher` task (FastAPI lifespan) polls `did_update()` per trace and pushes
  deltas, replacing `mwpoll`/`mwpoller` and the gevent loop. Analysis runs in a worker thread pool
  per trace and is incremental where possible.
* Point lookups (registers, memory, instructions) stay on REST; only live data is streamed.

### Socket.IO adapter for `web/` (temporary)

`src/qira/server/legacy_socketio.py`: python-socketio's ASGI app mounted next to FastAPI, namespace
`/qira`, implementing the events listed in §1 ("Socket.IO surface") on top of `qira.core`, and
serving `web/` as static files. It contains no logic of its own (each handler calls the core or the
same functions as the REST endpoints). `tests/ui/test_ui.py` runs against it. Deleted in Stage 3
together with `web/`.

### Network services (`--server`)

`qira_socat.py` becomes an asyncio TCP server (`core/tracers/socat.py`): each connection starts a
traced run with stdio piped to the socket; the fork port starts fork-at-clnum runs. It is started by
`qira run --server` and configured with `QIRA_SOCAT_PORT`.

### Docker

Scope (the user's decision of 2026-12-11): Docker deploys QIRA and every attached system that can
run in a container; every supporting system that cannot is described with how to operate it; and
an interactive user-perspective test runs against the deployed stack.

* `docker/Dockerfile`, multi-stage on `ARG BASE` (`debian:13` default, `ubuntu:26.04`). Already
  there: `qemu-build` (QEMU v11.1.3 with plugins + `libqira.so`, all eight `QEMU_TARGETS` since
  Task 12, Meson build), `qiradb-build` (the qiradb wheel, Task 13), `app-build` (the uv project in
  `/opt/qira/venv`), `test` (`pytest -m "not ui"`), `runtime` (non-root, `ENTRYPOINT qira`); built
  by `docker/build.sh`, checked by `docker/test.sh`. Task 23 makes `runtime` serve the stack
  (`qira serve`, trace and cache dirs under `/var/lib/qira`, healthcheck) and adds the `interact`
  example; Stage 3 adds `frontend-build` (`npm ci && npm run build`). A Wine build argument waits
  for the deferred Stage 1B.
* `compose.yaml` (Task 23): service `qira` = server/API + UI + tracer (subprocesses) + qiradb and
  static analysis (in-process); ports 3002, 4000, 4001 on `127.0.0.1`; volumes for traces and
  cache; a read-only bind mount for the binaries to trace; `env_file: .env`; healthcheck on
  `/api/v1/health`. Profile `test`: the test runner and `selenium/standalone-firefox`.
* `docs/deploy.md` (Task 23): operating the stack, and the supporting systems outside it (browser,
  IDA Pro + plugin, the `qira-legacy` reference image, CI, the devenv shell, Wine when it resumes).
* `docs/interactive-test.md` (Task 29): the interactive user test.
* Runs as a non-root user.

### Tests

pytest + `TestClient`/`httpx` against the app with the golden traces; WebSocket tests with
`starlette.testclient`; socket clients for the socat path; Selenium (local headless Firefox or the
compose `firefox` service) for `web/` through the adapter; the compose `test` profile runs the
interactive session tests against the deployed stack. `run_tests.sh` and nose are removed (Task 6).

**Done when:** `docker compose up` serves the API and the UI; `qira run`/`qira trace` in the
container creates a trace; every legacy Socket.IO event `web/` uses has a working REST/WS
replacement; the OpenAPI spec is published and covered by tests; `docs/deploy.md` covers every
service and supporting system; the automated interactive session tests pass; and the user has run
the interactive test on the compose stack (**U1**).

---

## 5. Stage 3 — Update the UI (React frontend)

**Goal:** a simple, fast, intuitive UI on top of the v1 API. This is the last step of QIRA on Linux
(Stage 4 is optional; Windows, Stages 1B and 5, follows when the user resumes it): it comes after
Task 6 and Task 4, and is built and refined while the user tests the modernized QIRA, so expect
several rounds of changes driven by that testing. Tasks 30 (scaffold, trace views), 31 (live data,
run console, forks, threads) and 32 (user test rounds U2, removing `web/`).

### Stack

* `frontend/`: Vite + React + TypeScript (strict).
* Types generated from the OpenAPI spec with `openapi-typescript` (`npm run gen:api`), plus a small
  typed fetch client.
* TanStack Query for REST data and caching; Zustand for the shared selection state
  (`forknum`, `clnum`, `iaddr`, `daddr`, `cview`).
* `useQiraSocket` hook: one WebSocket per tab with reconnect; streamed messages update the Query
  cache and the store.

### Layout (fixed, resizable panels — no docking framework)

```
+---------+-----------------------------------------+------------------+
|         | Controls: [clnum] [fork] [iaddr] [daddr]| Registers        |
| Time-   +-----------------------------------------+------------------+
| line    | Instructions (idump)  | Static / Graph  | Memory (hexdump) |
| (canvas,|                       |   (tab)         +------------------+
|  forks) |                       |                 | Data changes     |
|         +-----------------------------------------+------------------+
|         | Run console (xterm.js, stdin/stdout)    | Strace           |
+---------+-----------------------------------------+------------------+
```

* `react-resizable-panels`; layout saved in localStorage.
* Same colour semantics as today: blue = clnum, grey = fork, red = iaddr, yellow = daddr
  (bright yellow write, dark yellow read).
* Keyboard shortcuts from `web/client/controls.js` and the mouse actions in README are kept;
  fork creation/deletion move into a context menu on the timeline.
* Run panel: start or re-run the binary with arguments; program I/O over the WebSocket.
* Light/dark theme follows the OS.

### Live data

Streamed over the WebSocket: trace growth (`maxclnum`), timeline picture, strace, pmaps, analysis
status, run stdout. Everything else is fetched over REST on selection change.

### Serving and tests

* Production build served by FastAPI `StaticFiles` at `/`; Vite dev server proxies `/api` and the WebSocket.
* Vitest for components and hooks; a Selenium smoke test (pytest, headless Firefox, the same
  tooling as `tests/ui/test_ui.py`) against the Docker image: open the app, see the `loop` trace,
  step clnum with the keyboard, and check that registers and memory update. (Selenium rather than
  Playwright: it is already in use, works with the system Firefox and needs no browser download,
  which the sandbox cannot do.)

**Done when:** the Selenium smoke test passes in CI against the Docker image, the interactive test
(`docs/interactive-test.md`, updated for the new UI) passes in the user's run, the user has signed
off the UI after testing (U2), and `web/` and the Socket.IO adapter are removed (the rest of the
legacy code went in Task 6).

---

## 6. Stage 4 — qiradb rewrite in Rust

**Goal:** a memory-safe, faster trace database with the same Python API.

* `qiradb-rs/`: PyO3 + maturin, `memmap2` for the log, `parking_lot::RwLock`, a background ingest
  thread that follows the growing log.
* Memory history stored per page with sorted `(clnum, value)` runs instead of per-byte maps.
* Same Python API as the current `PyTrace` (names and return types), so `core/db.py` can switch
  backends with `QIRA_DB_BACKEND=cpp|rust`.
* **Acceptance:** passes the Stage 1C conformance suite and matches or beats the recorded benchmarks
  (ingest speed, query latency, peak RSS). After that, the Rust backend becomes the default and the
  C++ backend is removed.

---

## 7. Stage 5 — Windows, part 2: native DynamoRIO tracer

**Goal:** faithful tracing of Windows binaries that do not work under Wine.

* `tracers/dynamorio/`: a DynamoRIO client built with CMake/MSVC on Windows (CI: GitHub Actions
  `windows-latest`).
* Emits the same change records, `meta.json` (`tracer: "dynamorio"`, `os: "windows"`), `_strace`
  (NT syscalls by name), `_base` and `_images` (already supported by `load_base_memory`).
* Two delivery modes: write a trace bundle that is uploaded via `POST /api/v1/traces/import`, or
  stream it live over a `/api/v1/ingest` WebSocket to a QIRA server on another host.
* Fixtures: `tests_manual/windows/*.exe`, compared with the Wine traces from Stage 1B where both work.

---

## 8. Verification checklist per stage

| Stage | Commands / checks |
|---|---|
| every | `uv run pytest -m unit`, `-m functional`, `-m ui`; the report maps each "Done when" bullet to tests ([Testing strategy](#testing-strategy)) |
| 0 | `uv run pytest` runs; golden fixtures present under `tests/fixtures/golden/`; CI green; `docker/test.sh` passes for both bases |
| 1 | `docker/build.sh` (user; `qemu-build` + `qiradb-build` stages); `uv run qira-core trace tests/fixtures/bin/loop`; `uv run pytest tests qiradb/tests`; golden comparison tests pass; the `threads.c` test passes (1E). Deferred 1B: Wine spike result recorded (Task 17); `qira trace tests_manual/windows/fibonacci64.exe` (if go, Tasks 17/24) |
| 2 | Claude: `uv run pytest -m unit`, `-m functional` (REST, WS, socat, `test_interactive_session.py`), `-m ui` (`test_ui.py`, `test_interactive_ui.py` against `./qira run` on port 3012). User: `docker/test.sh`; `docker compose up -d --wait`; `curl 127.0.0.1:3002/api/v1/health`; `docker compose exec qira qira trace /opt/qira/examples/loop`; `curl 127.0.0.1:3002/api/v1/traces`; `docker compose --profile test run --rm tests`; `docs/interactive-test.md` by hand (U1) |
| 3 | `npm --prefix frontend run test`; `uv run pytest -m ui` (Selenium) locally and against the compose stack (`test` profile, user); `docs/interactive-test.md` on the new UI by hand (U2) |
| 4 | `QIRA_DB_BACKEND=rust uv run pytest qiradb/tests`; benchmark report vs. C++ |
| 5 | Windows CI builds the client; imported DynamoRIO trace of `fibonacci64.exe` opens in the UI |
