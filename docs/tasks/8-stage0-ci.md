# Task 8 — Stage 0: CI and packaging

**Branch:** `feature/stage0-ci` · **Date:** 2026-11-19

## Goal

Lint, type-check and format gates run locally and in CI, and the test tree is in its Stage 0 layout
(`tests/{unit,functional,ui}/` + `tests/fixtures/`).

## What was done

### 1. Lint / type / format (`eb9a590`)
* Added **ruff** (lint + format), **mypy**, and **pre-commit** to the uv `dev` group; configured in
  `pyproject.toml`.
* **ruff** is scoped to the modern code (`src/`, `tests/`). The legacy packages
  (`middleware`/`qira.legacy`, `static2`, `web`, `extra`, `ida`, `tracers`, `tests_manual`,
  `tests_auto`) are `force-exclude`d — they keep their own style and are removed in Task 6, so they
  are not reformatted. `indent-width = 2` keeps the house style (ruff format would otherwise impose
  4-space). `UP031` (percent-format) and `E501` (long lines) are ignored.
* **mypy** checks `src/qira` only (the clean-break core); the gate starts lenient and tightens as
  the core grows.
* **pre-commit** (`.pre-commit-config.yaml`): `local` hooks that call the pinned `ruff`/`mypy` via
  `uv` (nothing fetched, versions match `uv.lock`), plus the standard hygiene hooks. `devenv`'s
  `enterShell` installs the hook.
* Fix: `qira_program.which()` now raises `FileNotFoundError` instead of a bare `Exception`, so the
  test asserts a specific type (ruff `B017`). `src/qira` + `tests` normalised with `ruff format`.

### 2. GitHub Actions CI (`ec0548c`)
* `.github/workflows/ci.yml` replaces the dead `.travis.yml` (removed). Jobs:
  * **lint** (blocking): `ruff check`, `ruff format --check`, `mypy`.
  * **test** (blocking): `uv sync` (builds qiradb), `pytest -m "unit or functional"` with coverage
    and `--cov-fail-under=35`; uploads `coverage.xml`.
  * **ui** and **docker** (best-effort, `continue-on-error`): the ui job needs Firefox/geckodriver,
    the docker job builds QEMU 11.1.x from source in the image — both run locally today, wiring them
    as hard gates in CI is a follow-up.
* Triggers: push to `develop`/`master` and pull requests.

### 3. Test-tree move (`6ebf631`)
* `git mv qira_tests/ → tests/`, modules split by level into `tests/{unit,functional,ui}/` (markers
  unchanged). Shared fixtures (`conftest.py`) and the `compare_traces.py` tool stay at `tests/`;
  sample binaries moved to `tests/fixtures/bin/`; `tests/fixtures/` is reserved for the Task 9
  golden fixtures.
* `pytest`: `testpaths=["tests"]`, `pythonpath=["tests"]` so the level subdirs keep `from conftest
  import …` / `import compare_traces`.
* Updated references: `conftest` paths, `docker/Dockerfile` (`COPY tests/fixtures/bin/`), CI lint
  scope, `pyproject`/`devenv` comments, and the `UPGRADE.md` / `CLAUDE.md` / `tracer-assessment.md`
  docs.

## How it was verified

| "Done when" criterion | Command | Result |
|---|---|---|
| ruff clean (or documented ignores) | `uv run ruff check src tests` | All checks passed |
| format consistent | `uv run ruff format --check src tests` | 19 files already formatted |
| mypy clean | `uv run mypy` | Success, no issues (src/qira) |
| pre-commit config valid, local hooks work | `uv run pre-commit validate-config` + direct ruff/mypy | CONFIG OK; hooks run the pinned tools |
| tests live under `tests/` and pass at every marker | `uv run pytest` / `-m unit` / `-m functional` / `-m ui` | 57 passed (unit 36, functional 21 incl. ui 1) |
| coverage recorded, threshold set | `uv run pytest --cov` | 49% full / 39% unit-only; CI gate `--cov-fail-under=35` |
| Actions workflow committed | `.github/workflows/ci.yml` | committed; YAML validated |

## Not verified

* **CI "green".** GitHub Actions does not run in this environment, so the first real run happens on
  push. The workflow's blocking steps are the exact commands verified locally above; the ui/docker
  jobs are `continue-on-error` and may need refinement on the runner (Firefox/geckodriver setup; the
  QEMU-from-source Docker build is slow and was not built here — Claude cannot run podman/docker).
* The remote **pre-commit hygiene hooks** (`pre-commit-hooks` repo) could not be fetched in the
  sandbox (proxy blocks the git clone); they install on first run in a normal environment. The
  `ruff`/`mypy` `local` hooks need no network and were exercised.

## Open questions / follow-ups

1. The coverage threshold is conservative (below the 39% unit floor) so CI stays green while
   tracer-dependent functional tests skip on the runner. It should rise as `src/qira/core` grows and
   the legacy code is removed (Task 6).
2. `.claude/agents/*.md` still mention `qira_tests/` in prose; those files are read-only in Claude's
   sandbox, so the path update there is left for the user (trivial find-replace).
3. Task 6's remove list still names `.travis.yml`; it is already deleted here, so that line can be
   dropped when Task 6 runs.

## What the next task needs

* **Task 9** (golden fixtures) now has its home: `tests/fixtures/golden/<name>/`, with `tests/` on
  `pythonpath` and `compare_traces.py` importable for the comparison test. It still needs Task 8's
  layout (done) and the user's podman reference capture.
