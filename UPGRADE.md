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
| 4 | Stage 1 | **Core**: full QEMU plugin tracer (1A), Wine path for Windows (1B), qiradb build + conformance suite (1C), Python 3 core package (1D), multithreaded programs (1E) — **split into Tasks 10–17 and 24**; 1A, 1C, 1D, 1E **done** (Tasks 10–16; Task 16 not merged yet; 1A has no legacy throughput figure), 1B next (Tasks 17, 24) | 0 |
| 5 | Task 7 | Port the remaining Python 2 code that is kept: angr tracer, concrete executor (on `qira.core`), IDA plugin, test scripts | Stage 1 |
| 6 | Stage 2 | **Server**: FastAPI + pydantic, click CLI, pydantic-settings/.env, WebSocket streaming, Docker; a temporary Socket.IO adapter keeps the current `web/` UI working — **split into Tasks 18–23** | 1 |
| 7 | Task 6 | **Remove the legacy code** (everything but `web/`) | Stage 2, Task 7 |
| 8 | Task 4 | Install on Debian 13 (`install.sh`: uv tool + QEMU + plugin) for the modern stack | Task 6 |
| 9 | Stage 3 | **Update the UI**: React + TypeScript on the v1 API, built and refined while the user tests; removes `web/` and the Socket.IO adapter | 2, Task 6 |
| 10 | Stage 4 | qiradb rewrite in Rust (PyO3) | 1C (conformance suite) |
| 11 | Stage 5 | Windows-native tracer (DynamoRIO) | 1, 2 |

**Shelf-ware first.** Development, testing and the product itself use established, maintained
tools and libraries (PyPI, Debian 13, nixpkgs, GitHub Actions) wherever one does the job. Custom
code or libraries are written only when nothing maintained fits, and the task report says why.
The `shelfware-auditor` agent (`.claude/agents/`) checks the repo for custom code that should move
to such tools; [docs/ai-tooling.md](docs/ai-tooling.md) lists the agents and AI tooling for the repo.

Optional improvements that are not required for the upgrade (AI assistance, the C++/nanobind
modernization of qiradb, debugger integrations, other tracers and reverse-engineering toolkits, …)
are listed in [TODO.md](TODO.md).

Tasks are listed in the [Task queue](#task-queue-debian-13-track); stages have their own sections
(§2–§7). Tasks 1–3, 5 and 8–15 are done and merged; Task 16 is done but not merged yet.
**Stage 0 is complete**; **Stage 1** is in progress, with **Task 17** (Wine spike) next.

---

## Status, open issues and assumptions (updated 2026-12-11)

### Done so far

All merged into `develop` unless a row says **(not merged yet)**: those are on `chore/docs-update`
(the user merges it). Details and verification are in the task reports.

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
| Task 16: multithreaded programs (Stage 1E) **(not merged yet)** | `feature/threads` | The plugin keeps per-thread state in a per-vCPU scoreboard and serializes record writes under one lock; every record carries its own thread's clnum (so a threaded log has late, out-of-order records). New sidecars `<id>_tidmap` (thread per clnum) and `<id>_threads.jsonl` (spawn/fork/exit); `meta.json` `format_version` 2. qiradb: per-thread register history, `fetch_tid`, `get_threads`, `tid` filters, late records indexed by clnum (+ conformance). Core: `ThreadInfo`, `Trace.threads()`, `tid` on queries and `analyse`, per-thread `R` records. A guest fork child now copies exactly the history up to the fork. API/UI parts are Stages 2/3. [Report](docs/tasks/16-threads.md). |
| Dependabot | `chore/dependabot` | `.github/dependabot.yml`: weekly version-update PRs against `develop` for uv (the workspace `uv.lock`), docker (`docker/`), github-actions and pre-commit. GitHub reads it from the default branch, so it takes effect once merged into `master`. |
| Minimal trace environment **(not merged yet)** | `feature/trace-env` | The user's decision on the Task 15 question: a traced program gets only the system's variables (`core/tracers/guest_env.py`: `PATH`, `HOME`, `USER`, `LANG`, `LC_*`, `TERM`, `TZ`, `TMPDIR`, …), plus the names in `QIRA_TRACE_ENV` and `qira-core trace --env NAME=VALUE`, so shell secrets never reach `meta.json` or `_env` (A10). [Task 15 report, question 1](docs/tasks/15-tracer-fork.md#open-questions-for-the-user). |
| Cleanup and docs **(not merged yet)** | `chore/docs-update` | Dropped the orphan PhantomJS script `tests/load_page.js` and the unused `plugin_so` fixture; fixed stale notes in `.env.example`, `qiradb/README.md` and the golden-fixture README; docstrings in `src/qira` at 100% (interrogate) and one API reference page per package (`docs/api.md` → `docs/reference/*.md`). |

Tests (on `chore/docs-update`): `uv run --env-file .env pytest -q --benchmark-disable` → **290
passed** (`tests/` and `qiradb/tests/`; 1 `ui`). Build the plugin in the devenv shell with
`meson setup tracers/qemu-plugin/build tracers/qemu-plugin && meson compile -C tracers/qemu-plugin/build`.
`./qira` traces live with the plugin on every arch that has a layout (i386, x86_64, arm, aarch64,
mips, mipsel, ppc, riscv64; Task 12), but its UI cannot fork. The new core traces with
`qira-core trace BINARY`, forks with `qira-core fork RUN CLNUM`, identifies and inspects with
`qira-core info`/`show`, and opens a trace for queries and analyses (including per-thread ones)
through `qira.core` (`Program`/`Trace`).

### What is next

The order is the table at the top of this file. Done: Tasks 1–3, 5, **Stage 0** (8–9) and, in
Stage 1, **Tasks 10–15** (core foundation, x86_64 fidelity 11 + 11b, multi-arch tracer, qiradb
wheel + conformance, core package, fork/replay) and **Task 16** (threads; on `feature/threads`,
**not merged into `develop` yet**, like `feature/trace-env`). The Docker stages (Task 13's
`qiradb-build`, Task 12's widened `QEMU_TARGETS`/Meson build) still have to be built by the user.
Next:

1. **Task 17** (Wine spike, Stage 1B): a go/no-go on tracing PE binaries under Wine inside
   `qemu-x86_64` with the plugin. It needs Wine in the devenv shell first (see its queue row).
2. **Task 24** (PE modules, Stage 1B), only on a **go** from Task 17: module tracking, main-module
   filtering and `meta.json` `os`/`image_base`/modules. On a no-go, Task 17 routes Windows to
   Stage 5 and Task 24 is dropped. Either way Stage 1 is then complete.
3. **Task 7** ports the kept Python 2 code; then **Stage 2** (§4) moves the server to FastAPI
   (**Tasks 18–23**), then **Task 6** removes the legacy code.

Carried over from finished tasks (not blockers):

* **Task 16:** fork-at-clnum replay of a multithreaded trace is not deterministic (thread scheduling
  is not recorded); the replay stops at the first syscall mismatch and continues live.
* **Task 15:** the legacy UI's `forkat` still raises `NotImplementedError` (no new features on
  `qira.legacy`); Task 21 wires it to `QemuPluginBackend.fork_at`. The report's environment
  question is decided (A10, `feature/trace-env`); the Stage 2 API (Task 19) must still not serve
  a trace's `env`.
* **Task 12:** capstone's `regs_access` covers x86/arm/aarch64 only, so mips/ppc/riscv64 get no `R`
  records; the QEMU mips target exposes no registers through the plugin API, so mips records
  I/L/S and the pc only (see the Task 12 report).
* **Task 11b:** `EFLAGS` arithmetic condition codes are not observable through the QEMU 11.1
  plugin register API. Revisit only if the UI needs them.
* **Stage 0:** the libc-matched **legacy** golden captures and the autogen binaries
  `heaptest/test64/echo` need Task 7 (`autogen.py`) or a user podman capture (`loop`, `forktest`
  and `threads` are built from `tests/fixtures/src/` since Tasks 12–16). The orphan
  `tests/load_page.js` was dropped on `chore/docs-update`.

The tracer decision (QEMU TCG plugin, QEMU 11.1.x) was signed off by the user on 2026-11-15.

### Open issues

Fixed issues (I1, I6, I7, I8, and most of I4) were removed from this table; see "Done so far".
I1 (tracers hardcoding `/tmp/qira_logs/` and `/tmp/qira_asm`) is gone since the plugin takes `dir=`/`asm=` on every arch (Tasks 5, 12); the legacy `qira-<arch>` binaries that still hardcode them do not exist on the host (I2) and go in Task 6.

| # | Issue | Effect | Handled in |
|---|-------|--------|------------|
| I2 | The legacy tracer does not exist on the host: `tracers/qemu/qira-*` are broken symlinks; the only build is the Ubuntu 16.04 binary in `qira-legacy`. | The plugin traces i386/x86_64/arm/aarch64/mips/mipsel/ppc/riscv64 (Tasks 5, 12) and forks in the core (Task 15), but `--server`/socat are untested against a real tracer and the legacy UI's `forkat` does not work. An installed copy has no tracer (I4). | Task 4 (install QEMU + plugin), Task 21 (UI `forkat` on the core), Task 22 (socat). |
| I3 | Claude's sandbox: every command has its own network and PID namespace (a server and its client must run in one command, with a `trap` that stops the server); only `pypi.org`, `files.pythonhosted.org` and `github.com` are reachable (no `cache.nixos.org`, `gitlab.com`, `download.qemu.org`, `deb.debian.org`, `raw.githubusercontent.com`); `$HOME` is read-only; sandbox setting changes need a new session; the `/tmp` paths must exist before the session starts. | Claude cannot change the devenv shell (new Nix packages), or download QEMU tarballs or Debian packages (geckodriver comes from the devenv shell). | Rules 4 and 9. The user adds domains to `~/.claude/settings.json` if a task needs them. |
| I4 | Nothing installs a tracer into `${XDG_DATA_HOME:-~/.local/share}/qira/tracers/`, where an installed copy now looks for it. | `uv tool install .` gives a `qira` that can only open existing traces (`--no-run`). | Task 4 (after Task 6). |
| I5 | `install.sh` still uses Python 2 and `requirements.txt`. `docker/Dockerfile` was rewritten for the port (Debian 13 / Ubuntu 26.04); the user built it after `fix/build-ci`, but not since Task 13's `qiradb-build` stage and Task 12's widened `QEMU_TARGETS`. | The `qira-legacy` image must be built from a commit before Task 1 (e.g. `862c3aa`). The user runs `docker/test.sh` once more and reports the result. | Task 4 (`install.sh`), Task 23 (compose, frontend, Wine). |
| I9 | Claude's commands do not go through direnv, so `uv` and the `.env` settings are not loaded automatically. | Commands must set them explicitly. | Rule 4. |
| I10 | `.venv/` is built against the Nix Python (`/nix/store/…`), which does not search Debian's library paths. | After `devenv update` the next shell entry re-syncs `.venv`; do not mix with a Debian-Python `.venv`. Wheels that link system libraries need care (Pillow → `libz.so.1`, handled in `qira_analysis.py`, checked by `test_startup.py`). | Rule 4. |
| I11 | The legacy UI hardcodes the IDA plugin bridge at `ws://localhost:3003`. When the UI is viewed from another machine (e.g. browsing `devserver-01:3002` from a laptop) `localhost` is the viewer's machine, so it always fails; with no IDA it fails anyway. | Harmless console noise, no IDA data (the main socket.io uses the page origin, so trace data still loads); `ui_check.py` ignores it. | Stage 3 frontend makes the bridge host configurable / optional; TODO.md (IDA integration). |
| I12 | Every pytest run tries to reach `raw.githubusercontent.com` (the sandbox blocks it, so the suite still passes). Which test, fixture or plugin does it is not known yet. | Breaks A8 ("nothing is downloaded at test time"); a run outside the sandbox may depend on the network without anyone noticing. | Open: find the source (e.g. run once with the network blocked and a traceback on connect) and stop it; the next task that touches the test setup. |
| I13 | A `PytestUnhandledThreadExceptionWarning` shows up in the suite: an exception in a thread that a test started is swallowed. | A test can pass while its background thread failed. | Open: find the test and make the thread's error fail it (or join the thread); no task yet. |
| I14 | `tests/compare_traces.py` and `tests/conftest.py` still import `qira.legacy` (`qira_log`, `qira_config`). | Task 6 cannot delete `middleware/` until they move to `qira.core.log` and `qira.config`. | Task 6 (step 0, see its section). |
| I15 | mkdocs-material reaches end of life on **2027-05-05**; its successor is Zensical. The API reference (`mkdocs.yml`, `docs-author`) is built on it. | No fixes after that date; the docs build has to move. | Open: decide before 2027-05 (TODO.md "Documentation site"); question 3 below. |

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
* A7 — Windows binaries remain view-only until Stage 1B.
* A8 — Browser checks use Selenium with the system Firefox and the devenv shell's `geckodriver`
  (standard tooling, works in the sandbox); nothing is downloaded at test time (currently broken
  by I12).
* A9 — Container images are built for `debian:13` (default) and `ubuntu:26.04`; QEMU is built
  from source in the image because neither distribution's `qemu-user` can load plugins.
* A10 — QIRA is a single-user tool on local or central hardware with tightly limited access, to be
  deployed in Docker; it is not a shared, multi-user service. Traces still keep secrets out: a
  traced program, and so its `meta.json` and `_env`, gets only the system's environment variables
  (`core/tracers/guest_env.py`), plus `QIRA_TRACE_ENV` names and `qira-core trace --env`.

### Open questions for the user

1. **Docker deployment scope** (A10: the end goal is a Docker deployment). What should it cover?
   The question was cut off and is **not decided**. Until it is, Task 23 plans the §4 "Docker"
   list (compose, healthcheck, qiradb wheel, `WITH_WINE`, non-root).
2. **Docstring gates** (proposed by `docs-author` after taking `src/qira` to 100%): raise
   interrogate `fail-under` from 0 to 95 and enable ruff `D` (google convention, ignoring
   D105/D107/D403) for `src/`. Needs your approval; `pyproject.toml` is unchanged.
3. **mkdocs-material end of life** (I15): move the API reference to Zensical, and when?
4. **Wine for Task 17:** add Wine to `devenv.nix` (e.g. nixpkgs `wineWow64Packages.stable`, which
   runs 32- and 64-bit PE in one 64-bit prefix) and enter the shell once? Claude cannot change the
   shell itself (I3).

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
| 16 | [x] Stage 1E multithreaded programs: per-vCPU plugin, `_threads.jsonl`/`_tidmap`, per-thread qiradb, core `ThreadInfo` ([report](docs/tasks/16-threads.md)) **(not merged yet)** | `feature/threads` | Tasks 11, 13, 14 | Merge `feature/threads` (via `chore/docs-update`) into `develop` |
| 17 | [ ] Stage 1B Windows pt 1 — Wine-under-QEMU spike (go/no-go) + a minimal `wine` tracer backend | `feature/wine-spike` | Tasks 12, 14, 16 (+ `feature/trace-env`) | Add Wine to `devenv.nix` and enter the shell once (open question 4); merge `chore/docs-update` |
| 24 | [ ] Stage 1B Windows pt 2 — PE module tracking, main-module filtering, `meta.json` `os`/`image_base`/modules (**only on a go** from Task 17) | `feature/wine-pe-modules` | Task 17 (go) | — |
| 7 | [ ] Port the remaining Python 2 code that is kept (angr tracer, concrete executor, IDA plugin, test scripts) to Python 3 | `feature/py3-residual` | Stage 1 | Enter the devenv shell once if `devenv.nix` gains `bap` (step 4) |
| 18 | [ ] Stage 2 config + CLI: pydantic-settings `Settings` (upgrades the Task 10 `config.py` stub), click `qira run/serve/trace/clean/config`, extend `.env.example` | `feature/server-config-cli` | Stage 1 | — |
| 19 | [ ] Stage 2 REST API: FastAPI `/api/v1` on `qira.core`, pydantic models (reuse `core/models.py`), the §4 endpoint table (+ `threads`, `tid` from Task 16), OpenAPI; never serves a trace's `env` (A10) | `feature/server-rest` | Tasks 14, 16, 18 | — |
| 20 | [ ] Stage 2 WebSocket streaming: `/api/v1/ws` (pydantic discriminated-union envelope), `TraceWatcher` lifespan task (replaces `mwpoll`), `run.stdin/stdout/exited` | `feature/server-ws` | Task 19 | — |
| 21 | [ ] Stage 2 Socket.IO adapter for `web/`: `server/legacy_socketio.py` implementing the §1 events on the core + serving `web/` statics (FastAPI `StaticFiles`, subsumes the `send_file` patch); `test_ui.py` runs against it | `feature/server-socketio-adapter` | Tasks 19, 20 | — |
| 22 | [ ] Stage 2 network services: `core/tracers/socat.py` asyncio TCP server (`qira run --server`, fork port) | `feature/server-socat` | Tasks 15, 18 | — |
| 23 | [ ] Stage 2 Docker + compose + API tests: `docker-compose.yml`, healthcheck, `qiradb-build` wheel stage, httpx/Starlette tests | `feature/server-docker` | Tasks 13, 19–22 | — |
| 6 | [ ] Remove the legacy code (everything but `web/`); first move `tests/compare_traces.py`/`conftest.py` off `qira.legacy` (I14) | `feature/remove-legacy` | Stage 2, Task 7 | — |
| 4 | [ ] Install on Debian 13: `install.sh` as a user install of the modern stack (uv tool + QEMU + plugin) | `feature/install-debian13` | Task 6 | — |

**Stage 1** (§3) is split into Tasks 10–17 and 24. Tasks 10–15 are done and removed from this
table (reports in `docs/tasks/`, results in "Done so far"); Task 16 is done but not merged yet, so
**Task 17** (Wine spike) is next, then Task 24 on a go. **Stage 2** (§4, the FastAPI server) is
split into **Tasks 18–23** and runs after Task 7. Dependencies are in the "Needs
in `develop`" column; done tasks keep their reports in `docs/tasks/`. Run one task per session.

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
   of this file (including [Status, open issues and assumptions](#status-open-issues-and-assumptions-updated-2026-12-11))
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

### Stage 1 tasks (10–17, 24)

Stage 1 (§3) is split into the tasks below. The §3 sub-sections (1A–1E) remain the **design
reference**; each task implements a slice of them and is sized for one session. Order:
10 → 11 → 13 → 14 → 12 → 15 → 16 → 17 → 24. Tasks 10–15 are done: their results are in
[Done so far](#done-so-far) and their reports in `docs/tasks/` ([10](docs/tasks/10-core-foundation.md),
[11b](docs/tasks/11b-tracer-registers.md) (Task 11 has no report of its own; see "Done so far"),
[12](docs/tasks/12-tracer-multiarch.md), [13](docs/tasks/13-qiradb-conformance.md),
[14](docs/tasks/14-core-rest.md), [15](docs/tasks/15-tracer-fork.md)).

### Task 16 — Stage 1E: multithreaded programs — **done (not merged yet)**

**Branch:** `feature/threads` · **Report:** [`docs/tasks/16-threads.md`](docs/tasks/16-threads.md) · **§3:** 1E

Per-vCPU plugin state with one write lock; records carry their own thread's clnum; `<id>_tidmap` +
`<id>_threads.jsonl`, `meta.json` `format_version` 2; per-thread qiradb register history,
`fetch_tid`/`get_threads`/`tid` filters (+ conformance); core `ThreadInfo`, `Trace.threads()`,
`tid` on queries and analyses. Tested on x86_64 and aarch64 (`tests/fixtures/src/threads.c`).
Remove this section once `feature/threads` is in `develop`.

### Task 17 — Stage 1B: Windows part 1 — Wine under the QEMU plugin (spike)

**Branch:** `feature/wine-spike` · **Report:** `docs/tasks/17-wine-spike.md` · **§3:** 1B (step 1)

**When:** after Tasks 12, 14 and 16 are in `develop` (Wine starts several threads, so the tracer
must handle them), and after `feature/trace-env` (a traced program gets a minimal environment, so
Wine's variables must be passed through explicitly). **Needs from the user first:** Wine in the
devenv shell (open question 4) and one shell entry; without it the task stops at step 1 and says
so. Rule 8 is relaxed for the `core/tracers/wine.py` backend this task adds.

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

### Task 24 — Stage 1B: Windows part 2 — PE modules, filtering, `meta.json` (only on a go)

**Branch:** `feature/wine-pe-modules` · **Report:** `docs/tasks/24-wine-pe-modules.md` · **§3:** 1B (steps 2–5)

**When:** after Task 17 is in `develop` **with a go**. On a no-go this task is dropped.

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

### Task 7 — Port the remaining Python 2 code (angr tracer, concrete executor, IDA plugin, test scripts)

**Branch:** `feature/py3-residual` · **Report:** `docs/tasks/7-py3-residual.md`

**When:** after Stage 1. The task builds on `core/log.py`, `core/trace.py`, `core/arch.py`, the
`TracerBackend` interface and the `qira trace` click command from 1D. It must come before Task 6,
which requires that `git ls-files` shows no Python 2. It does not need Stage 2, so it can run
before, during or after it. Rule 8 does not apply to the `qira.core`/click work this task needs.

**Goal:** every Python file that Task 6 keeps runs on Python 3.13. The angr tracer and the concrete
executor work again as part of `qira.core`, built on the new core and not on `qira.legacy`.

**Inventory** (2026-11-18: `python3 -m py_compile` over `git ls-files '*.py'`, then a read for
Python 2 semantics in the files that compile):

| File(s) | State | Action |
|---|---|---|
| `tracers/angr/angr_trace.py` | Python 2 syntax and the angr 7 API (`path_group`, `state.se.any_int`). Broken upstream too (commit "add broken angr tracer"): uses `data` before it is set, and treats angr's VEX register offsets as QIRA register indices. | Rewrite as `src/qira/core/tracers/angr.py` (step 3) |
| `tracers/concrete_executor/concrete_execution.py`, `bitvector.py` | Python 2 (`print`, `iteritems`, `map` used as a list, memory as `chr` strings). Needs BAP and `static2.model.BapInsn`, which uses `bap`, `asm` and `hexlify` without importing them. Nothing calls `validate_bil`. | Port `concrete_execution.py` to `src/qira/core/validate/` on **claripy**; **delete `bitvector.py`** (replaced by claripy `BVV`) (step 4) |
| `ida/python/qira.py` | Compiles, but Python 2 semantics: `has_key`, `except e:`, `str` frames in the embedded WebSocket server | Port to Python 3 as a small **installable project**; **replace the vendored `SimpleWebSocketServer` with the `websockets` library** (step 5) |
| `tests_manual/ctf/justify_exploit.py`, `stkof_exploit.py`, `exploits/ezhp.py`, `exploits/ezhp_live.py` | Python 2; `telnetlib` (removed in Python 3.13); `str` sockets; hardcoded ports | Port in place (step 6) |
| `tests_auto/autogen.py` | Parses, but has not been run since Task 1; Stage 0 uses the binaries it builds | Run it and fix what breaks (step 6) |
| `extra/**`, `tracers/pin/strace/*.py`, `middleware/`, `static2/` (including `BapInsn`) | Python 2 or legacy | Do not port: Task 6 removes them |

**Steps**

1. **Inventory.** Repeat the check: `python3 -m py_compile` on every tracked `.py` outside `src/`,
   plus `uvx ruff check --select E9,F,UP --target-version py313` on the files to port. If a file
   is in none of the groups above, put it in the report. Port it only if it is clearly needed;
   otherwise list it as an open question.
2. **Dependencies.** Add optional extras to `pyproject.toml`: `angr` (angr 9) and `bap` (the `bap`
   Python bindings). The concrete executor (step 4) uses **claripy**, which the `angr` extra already
   installs — no separate dependency. Add a dependency group `manual` with `pwntools` for the CTF
   scripts. A plain `uv sync` must stay as small as it is now, and tests that need an extra are
   skipped when it is missing. If angr's pins conflict with the project's (capstone, pyelftools, …),
   or nothing resolves on Python 3.13, stop there. Put the resolver output in the report and propose
   a fix; do not loosen the project's own pins without saying so.
3. **angr tracer** (`core/tracers/angr.py`). Move the old file with `git mv` first so its history
   follows it, then rewrite it for angr 9:
   * Start from `Project`, `factory.entry_state` (argv, env and a concrete stdin from the CLI) and
     `factory.simulation_manager`. Record events with `state.inspect` breakpoints (`instruction`,
     `mem_read`, `mem_write`, `reg_read`, `reg_write`); do not walk `history.actions`.
   * Use one clnum per executed instruction. Register records use the `core/arch.py` index
     (`address = index * regsize`): map angr's register offsets to QIRA's registers by name, and
     drop the ones QIRA does not track (flags, temporaries).
   * Record concrete values only (`state.solver.eval`). If the path forks (more than one active
     state), stop, keep what has been traced so far, and print a warning.
   * Write the log with `core/log.py`, and `meta.json` with `tracer: "angr"`.
   * Add it as a `TracerBackend` so that `qira trace --tracer angr BINARY` works. angr runs in the
     same process and is not live, so the backend writes the whole log when it finishes.
   * Support the architectures that both `core/arch.py` and angr have. Test on x86_64, and on
     i386 if a test binary exists.
4. **Concrete executor** (`core/validate/`). The executor runs each traced instruction's BIL again
   and compares the registers and memory with the trace, so it can check the tracer (Stage 1A).
   * **Replace `bitvector.py` with claripy** (`BVV` and its bit-vector operations) everywhere; do
     not port the custom `ConcreteBitVector` — delete the file. Property-test the claripy
     replacement against the old semantics (widths, signed ops, shifts, concat/extract) with
     Hypothesis. Port `concrete_execution.py` to Python 3 on top of claripy: memory as `bytes`,
     `items()`, real lists, `logging` instead of `print`, and results returned instead of printed.
   * Replace `program.static[addr]['instruction']`: lift the instruction bytes read from the trace
     at that clnum with `bap.disasm`. Replace the `libraries` argument with module ranges from the
     trace (`_base`/pmaps).
   * Add the command `qira check-trace TRACE`. It prints the errors and warnings as a table and
     exits non-zero if there are errors.
   * BAP: the Python bindings call the `bap` OCaml executable, and Debian 13 does not package it.
     If nixpkgs builds it, add it to `devenv.nix` and ask the user to enter the shell once. If it
     is not available, port and unit-test everything except the lift, skip the BAP test, and say
     so in the report. The report should also weigh lifting with pyvex/angr instead, since the
     `angr` extra already installs them.
5. **IDA plugin** (`ida/python/qira.py`). Port it to Python 3 for IDA 7.4 and later: `bytes`/`str`
   in the WebSocket handshake and framing, `in` instead of `has_key`, and real `except` clauses.
   Moving to the IDA 9 API stays in TODO.md. Rule 11: **replace the embedded `SimpleWebSocketServer`
   outright with the `websockets` library** — delete the ~640-line vendored server; there is no
   fallback. To supply `websockets` to IDA's interpreter, **package the plugin as a small installable
   distribution** (`ida/pyproject.toml`, e.g. `qira-ida`) that declares `websockets` as a dependency;
   install it into IDA's bundled Python with that Python's pip (`"$IDADIR"/python3 -m pip install
   ida/` or `uv pip install --python "$IDADIR"/python3 ./ida`). `websockets` is pure-Python, so no
   build step. This install target is separate from the main `qira` `.venv`. IDA is not available
   here, so test the WebSocket server with stub `idaapi`/`idc` modules and the `websockets` client
   library: the handshake, a `setaddress` message, and a message from the plugin to the client.
6. **Test scripts.**
   * `tests_manual/ctf/*.py`: port to Python 3 with `bytes`. Use pwntools
     (`remote(...).interactive()`) where they used `telnetlib`. Host and port become arguments; the
     default stays the current one (4000, or 2323 for `ezhp_live.py`). Here, test on port 4010
     (rule 6).
   * `tests_auto/autogen.py`: run it with `--dwarf` on loop, forktest, heaptest, test64 and echo
     (the output goes to `tests_auto/binary-autogen/`, which is git-ignored) and fix what breaks.
7. **Plan.** Update the §1D table, Task 6's remove and keep lists, and the status section.

**Verification** (unit: the claripy bit-vector ops and the executor on hand-made states, the IDA
stub test; functional: the angr trace, `check-trace`, the CTF run)

* **angr:** after `uv sync --extra angr`, run `qira trace --tracer angr tests/fixtures/bin/loop`, then
  compare it with the plugin's trace of `loop` using `tests/compare_traces.py` (Task 2).
  angr replaces libc with SimProcedures, so compare only the main binary's instructions: the pc
  sequence, and the register values and memory writes at the instructions that match. List the
  differences. Then check that `qira.core` can open the trace and that the UI shows it
  (`--web-port 3012`).
* **check-trace:** run it on a plugin trace of `loop`, and on a copy with one register record
  changed; it must report that clnum. Property tests for the claripy bit-vector ops (widths, signed
  operations, shifts, concat/extract) do not need BAP.
* **IDA plugin and CTF scripts:** the stub test from step 5. Each CTF script must compile and
  import without errors. If `qira --socat-port 4010` can start `tests_manual/ctf/hitcon/*-stkof`,
  run `stkof_exploit.py --port 4010` against it; otherwise give the reason in the report.
* `uv run pytest` passes both with and without the extras. The inventory check finds no Python 2
  file outside Task 6's removal list.

**Done when:** these checks pass, `tracers/angr/` and `tracers/concrete_executor/` are gone (moved
into `src/qira/core/`), and the report lists every file with its result.

### Task 6 — Remove the legacy code

**Branch:** `feature/remove-legacy` · **Report:** `docs/tasks/6-remove-legacy.md`

**When:** after Stage 2 and Task 7, once `src/qira/core` (Stage 1D) and the FastAPI server and
click CLI (Stage 2) do everything the legacy middleware did, Stage 2's Socket.IO adapter serves the
current `web/` UI from the new core, and Task 7 has ported the Python 2 code that is kept.

**Goal:** the repository contains only the modernized code (plus `web/`, which Stage 3 replaces).
No Python 2 code, no QEMU fork, no `qira.legacy`.

**Remove**

* `middleware/` (the `qira.legacy` package) and `static2/`, and their mapping in `pyproject.toml`;
  the `qira` launcher script (the root `setup.py` already went in Task 13, when qiradb moved to
  `qiradb/`).
* The legacy tracer: `tracers/qemu_build.sh`, `tracers/qemu/qira-*`, `extra/qemu_mods/`,
  `tracers/pin/` and `tracers/pin_build.sh` (PIN is not carried over). (The Task 3 spike,
  `tracers/qemu-plugin/spike/`, was never tracked.)
* `extra/` (old experiments, meteor server, CDA, website), `ida/bin` and `ida/libs` (prebuilt
  plugins; see TODO.md), `fetchlibs.sh` (replaced by the `ld_prefix` setting), `run_tests.sh`
  (its integration step runs `./qira qira_tests/bin/loop`, a path that does not exist, behind a
  check for the legacy `qira-x86_64`), `run_tests_static.sh` (runs `static2/testing.py`, which
  needs `pycallgraph`, not a dependency), `tests/testvm/` (legacy Vagrant harness), the old `install.sh` (Task 4
  writes a new one), `requirements.txt` leftovers. (`.travis.yml` was already removed in Task 8.)
* Legacy tests in `tests/` that only test removed code; keep fixtures that the new tests
  use (move them to `tests/fixtures/`).
* Mentions in `README.md`, `CLAUDE.md` and this file that describe removed code as current.

**Keep:** `web/` and the Socket.IO adapter (until Stage 3), `samples/` (local only), the golden
fixtures, `tests_manual/windows/` binaries used by Stage 1B, and what Task 7 ported:
`ida/python/qira.py`, `tests_manual/ctf/*.py`, `tests_auto/autogen.py` (the angr tracer and the
concrete executor already live in `src/qira/core/`).

**Steps:** first move the test tooling off `qira.legacy` (I14): `tests/compare_traces.py` and
`tests/conftest.py` still import `qira_log` and `qira_config`; switch them to `qira.core.log` and
`qira.config`. Then list every file to delete with the reason in the report; delete in small commits
(one area each); after each, `uv sync`, `uv run pytest`, `uv run qira run tests/fixtures/bin/loop` and
the UI check (`test_ui.py` against the adapter) must still pass. `grep -rn "qira.legacy\|middleware/\|static2" --include=*.py --include=*.toml --include=*.nix`
must find nothing outside docs history.

**Done when:** the checks above pass, `git ls-files` shows no Python 2 or legacy-tracer files, and
the report lists what was removed and anything kept on purpose.

### Task 4 — Install on Debian 13 (changed after Task 1)

**Branch:** `feature/install-debian13` · **Report:** `docs/tasks/4-install-debian13.md`

**Why it changed:** development uses devenv + uv (`devenv.nix`, `.envrc`, `.env`), so `install.sh`
no longer has to build a Python environment. It runs **after Task 6**, so it installs the modern
stack (the click CLI from Stage 2, the plugin tracer) and never the legacy code. Stage 2's Docker
image is the other install path.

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
  `tracers/qemu-plugin/`, install into `${XDG_DATA_HOME:-$HOME/.local/share}/qira/tracers/qemu/`,
  behind `--with-tracer` (default on). Never fails the install when the tracer is skipped, but says
  so. The devenv shell already has `qemu-user` (Task 5).
* Code change: **done** on `feature/task1-followups`. `qira_config.default_dir()` uses that data
  folder for installed copies (the package is not mapped from a checkout's `middleware/`), and
  `qira.config` does the same, so an installed copy needs no `QIRA_TRACER_DIR` (it stays an
  override); `.env.example` documents it, `test_default_tracer_dir` covers it.
* Write it from scratch (Task 6 deleted the old one); on anything other than Debian/Ubuntu, print
  what is needed and exit.
* `--skip-tests` turns off a final `uv run pytest` (run from the checkout).
* Update the install section of `README.md` (development: devenv; usage: `./install.sh`).
* **Decision point: devenv.** The report compares keeping devenv + direnv for development with
  plain Debian 13 + uv + `./install.sh --with-tracer`, or the Docker image as the dev environment:
  setup time, update path (`devenv.lock` vs. pinned tags), what Claude's sandbox can do with each
  (I3), and the Nix-Python issue (I10). The user decides. Until then devenv stays: it is the only
  packaged source of a plugin-enabled QEMU 11.1.x on this host.

**Verification**

* `shellcheck install.sh` if available (it can be added to `devenv.nix` by the user; otherwise say so).
* In a fresh clone, with uv's tool folders in `$TMPDIR`:
  `git clone -b feature/install-debian13 . $TMPDIR/qira-install && cd $TMPDIR/qira-install && UV_TOOL_DIR=$TMPDIR/uv-tools UV_TOOL_BIN_DIR=$TMPDIR/uv-bin XDG_DATA_HOME=$TMPDIR/share ./install.sh`.
  Run it twice. Then check `$TMPDIR/uv-bin/qira --help` and that the installed tool finds the tracer
  (`python -c` on `qira_config.TRACER_DIR` inside the tool environment).
* Missing-package path: the script appends `$QIRA_EXTRA_PKGS` to its package list, so
  `QIRA_EXTRA_PKGS=does-not-exist ./install.sh` must print the apt line and exit non-zero.

**Done when:** both runs finish without a sudo prompt, the installed `qira` finds its tracer
without `QIRA_TRACER_DIR`, the tests pass, and the report shows the output.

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

Clean break: everything legacy is deleted in **Task 6** (after Stage 2): `middleware/`
(`qira.legacy`), `static2/`, the QEMU fork and its patches, PIN, `extra/`, `ida/bin` + `ida/libs`,
`fetchlibs.sh`, `run_tests.sh`, `run_tests_static.sh` and the old `install.sh` (`.travis.yml` was
already removed in Task 8). `web/` goes in **Stage 3**, together with Stage 2's Socket.IO adapter.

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
autogen binaries `heaptest/test64/echo` need Task 7 (`autogen.py`) or a user podman capture (see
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
> 1B → Task 17 (spike) + 24 (PE modules, on a go). 1A, 1C, 1D and 1E are done (1E not merged yet;
> 1A lacks only a legacy-tracer throughput figure, see its "Done when").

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

### 1B. Windows, part 1 — Wine under the QEMU plugin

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
| `tracers/concrete_executor/` | `core/validate/` | **Task 7.** BIL concrete executor that checks a trace against the instruction semantics (`qira check-trace`); no `static2` dependency. |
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

> This section is the **design reference**. The actionable one-session units are **Tasks 18–23** in
> the [Task queue](#task-queue-debian-13-track): config+CLI → Task 18; REST API → Task 19; WebSocket
> streaming → Task 20; Socket.IO adapter (serves `web/` properly, retiring the legacy Flask
> `serve()` + the `send_file` patch) → Task 21; `--server`/socat → Task 22; Docker/compose/API
> tests → Task 23. It builds on `qira.core` (Stage 1D, Tasks 10/14) and reuses `core/models.py`.

### Configuration (`src/qira/config.py`)

`pydantic-settings` `BaseSettings`, env prefix `QIRA_`, `.env` file support, nested delimiter `__`:

```python
class TracerSettings(BaseModel):
    qemu_dir: Path = Path("/opt/qira/qemu/bin")
    plugin_path: Path = Path("/opt/qira/lib/libqira.so")
    wine_path: Path | None = None
    ld_prefix: Path | None = None          # replaces fetchlibs.sh / QEMU_LD_PREFIX
    trace_libraries: bool = False

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QIRA_", env_file=".env", env_nested_delimiter="__")
    host: str = "127.0.0.1"
    port: int = 3002
    socat_port: int = 4000
    trace_dir: Path = Path("/var/lib/qira/traces")
    cache_dir: Path = Path("/var/lib/qira/cache")
    with_static: bool = False
    cors_origins: list[str] = []
    log_level: str = "INFO"
    tracer: TracerSettings = TracerSettings()
```

Ship `.env.example` (it exists since Task 1; extend it). Precedence: CLI options > environment >
`.env` > defaults. Keep the variable names already in use as aliases (assumption A3):
`QIRA_STATIC_CACHE_DIR` → `cache_dir`, `QIRA_TRACER_DIR` → `tracer.qemu_dir`/`plugin_path`,
`QIRA_QEMU_PLUGIN` → `tracer.plugin_path`, `QIRA_TRACE_LIBRARIES` → `tracer.trace_libraries`,
`QIRA_LIBS_DIR` → `tracer.ld_prefix`, `QIRA_TRACE_ENV` → a `trace_env` field (A10); `QIRA_ASM_FILE` goes away with the per-run `<id>_asm`.

### CLI (`src/qira/cli/main.py`, click only)

```
qira run BINARY [ARGS]...   [-s/--server] [--gate-trace ADDR] [--trace-libraries]
                            [--static] [--no-run] [--keep-runs] [--host] [--port] [--socat-port]
qira serve                  # API + frontend only, open traces from the UI or API
qira trace BINARY [ARGS]... # Stage 1 command, no server
qira clean                  # replaces --flush-cache
qira config show            # print effective settings
```

`ipaddr` validation is replaced by pydantic types (`IPvAnyAddress`, port ranges).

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
| `GET /traces/{fork}/clnums?address=&types=&limit=` | `getclnum` |
| `GET /traces/{fork}/changes?address=&type=&cview=&cscale=` | `getchanges` |
| `GET /traces/{fork}/navigate?clnum=&direction=` | `navigatefunction` |
| `GET /traces/{fork}/strace` | `strace` push (initial state) |
| `GET /traces/{fork}/slice?clnum=` | `doslice` |
| `POST /traces/{fork}/analysis` | `doanalysis` |
| `GET /traces/{fork}/timeline` | `setpicture` (initial state) |
| `GET /pmaps` | `pmaps` |
| `GET /static/names?addrs=`, `GET /static/goto?name=` | `getnames`, `gotoname` |
| `GET/POST /static/tags` | `gettagsa`, `gettagss`, `settags` |
| `GET /static/view?address=&flat=&range=`, `GET /static/function/{addr}`, `GET /static/graph/{addr}` | `getstaticview`, `/dot` |
| `POST /static/make` | `make` |
| `PUT /static/function/{addr}/args` | `setfunctionargswrap` |

Addresses are sent as hex strings in JSON (64-bit values do not fit in JS numbers).

### WebSocket (`/api/v1/ws`)

* Envelope `{"type": str, "payload": …}`, validated with a pydantic discriminated union on both sides.
* Client → server: `subscribe {forks}`, `unsubscribe`, `run.stdin {run_id, data}`.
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

* `docker/Dockerfile`, multi-stage on `ARG BASE` (`debian:13` default, `ubuntu:26.04`). Already
  there (`feature/testing-and-tooling`): `qemu-build` (QEMU v11.1.3 with plugins + `libqira.so`),
  `app-build` (the uv project in `/opt/qira/venv`), `test` (`pytest -m "not ui"`), `runtime`
  (non-root, `ENTRYPOINT qira`); built by `docker/build.sh`, checked by `docker/test.sh`.
  Stage 2 adds:
  1. more `QEMU_TARGETS` as Stage 1A supports them (**widened to all eight arches in Task 12**);
  2. `qiradb-build`: qiradb wheel (**added in Task 13**; `app-build` installs it);
  3. `frontend-build`: `npm ci && npm run build` (Stage 3; empty before then);
  4. `ARG WITH_WINE=0` in `runtime` adds Wine (i386 + amd64).
* `docker-compose.yml`: `qira` service, port 3002 (+4000/4001), volume for `QIRA_TRACE_DIR`,
  `env_file: .env`, a bind mount for binaries to trace, healthcheck on `/api/v1/health`.
* Runs as a non-root user.

### Tests

pytest + `httpx.AsyncClient` against the app with the golden traces; WebSocket tests with
`starlette.testclient`; a test that runs `qira run tests/fixtures/bin/loop` in the container and checks
`/api/v1/traces`. `run_tests.sh` and nose are removed.

**Done when:** `docker compose up` serves the API; `qira run tests/fixtures/bin/loop` in the container
creates a trace; every legacy Socket.IO event has a working REST/WS replacement; the OpenAPI spec is
published and covered by tests.

---

## 5. Stage 3 — Update the UI (React frontend)

**Goal:** a simple, fast, intuitive UI on top of the v1 API. This is the last step of the
upgrade proper (Stages 4 and 5 are optional and follow it): it comes after Task 6 and Task 4, and is
built and refined while the user tests the modernized QIRA, so expect several rounds of changes
driven by that testing.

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

**Done when:** the Selenium smoke test passes in CI against the Docker image, the user has signed
off the UI after testing, and `web/` and the Socket.IO adapter are removed (the rest of the legacy
code went in Task 6).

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
| 1 | `docker/build.sh` (user; `qemu-build` + `qiradb-build` stages); `uv run qira-core trace tests/fixtures/bin/loop`; `uv run pytest tests qiradb/tests`; golden comparison tests pass; the `threads.c` test passes (1E); Wine spike result recorded (Task 17); `qira-core trace tests_manual/windows/fibonacci64.exe` (if go, Tasks 17/24) |
| 2 | `docker compose up -d`; `curl localhost:3002/api/v1/health`; `docker compose exec qira qira run tests/fixtures/bin/loop`; `curl localhost:3002/api/v1/traces`; `uv run pytest tests/server` (REST + WS) |
| 3 | `npm --prefix frontend run test`; `uv run pytest tests/ui` (Selenium) against the compose stack; manual check in a browser |
| 4 | `QIRA_DB_BACKEND=rust uv run pytest qiradb/tests`; benchmark report vs. C++ |
| 5 | Windows CI builds the client; imported DynamoRIO trace of `fibonacci64.exe` opens in the UI |
