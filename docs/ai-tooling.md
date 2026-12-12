# AI tooling and agents for the QIRA repo

How Claude Code and other tooling manage this repo, during the port (UPGRADE.md) and afterwards.
Each item is **in place**, or **proposed** with who applies it. Claude cannot write
`~/.claude/settings.json`, `.claude/settings.json`, `.claude/skills/` or `.claude/hooks/` (managed
settings and its sandbox protect them), so the user applies those, e.g. with `/update-config`.
Hooks and CI call `uv`, never `devenv`, so they keep working if the devenv decision in Task 4 goes
the other way.

## During the port

| What | Status | Notes |
|---|---|---|
| Task queue: "Do Task N in UPGRADE.md" | in place | One task per session, rules 1–11 in UPGRADE.md, report in `docs/tasks/`. |
| `shelfware-auditor` agent | in place | Finds custom code that should move to maintained tools; writes `docs/assessments/shelfware-<date>.md`. Run before planning a stage and when a task adds custom code. |
| `cleanup-steward` agent | in place | Removes unused or deprecated code, unused features and dependencies (vulture, ruff, deptry), and tests that point at code that is gone; fixes READMEs about removed functionality. Follows the removal order (Task 6, Stage 3). |
| `test-author` agent | in place | Writes unit/functional/ui tests from a task's "Done when" bullets; returns the criterion → test table for the report. |
| `trace-verifier` agent | in place | Captures traces and compares them with `samples/legacy/`, golden fixtures or another tracer; classifies differences. |
| `plan-steward` agent | in place | Removes fulfilled tasks, plans the next ones in the queue format, keeps UPGRADE.md/TODO.md/CLAUDE.md consistent with git, and updates README.md for what is implemented and ported. Run after each merge. |
| `docs-author` agent | in place | Writes/updates docstrings in the modern tree and autogenerates the API reference (Zensical + mkdocstrings), reporting docstring coverage (interrogate). Scope is code that survives Task 6; edits docstrings only. The reference (`zensical.toml`, `docs/api.md` indexing one page per package in `docs/reference/`: `qira` + `config`/`cli`, `qira.core`, `.static`, `.tracers`, and `qiradb` from its type stub; opt-in `docs` dep group) gains a page when `qira.server` lands (replaces the "Zensical + mkdocstrings" long-term row below). Run after a module lands in `src/qira` or before a stage review. |
| `/code-review` | in place (built in) | On each task branch before the user merges. |
| `/security-review` | in place (built in) | Stage 2 (network surface of the server, `--server`/socat) and changes to the plugin's C code. |
| `/simplify` | in place (built in) | Quality pass on large diffs. |
| `/code-review ultra` | in place (user-triggered, billed) | Multi-agent cloud review for big branches: Stage 1A, Stage 2, Task 6. |
| Project skill `/task <n>` | proposed (user creates `.claude/skills/task/`) | Holds rules 1–11 and the report template, so CLAUDE.md stays short and every task starts the same way. |
| Hook: format on edit | proposed (user, after Stage 0 adds ruff) | PostToolUse on Edit/Write of `*.py`: `uv run ruff format` + `uv run ruff check --fix` on the file. |
| Hook: quick tests at the end of a turn | proposed (user) | Stop hook: `uv run pytest -m unit -q`, so failures show up before a commit. |
| devenv `git-hooks` / pre-commit | in place (Task 8) | ruff (lint+format) and mypy on commit via `.pre-commit-config.yaml`; the same checks run in CI. shellcheck/hadolint/codespell/nixfmt remain optional add-ons. |

Typical flow for one task: `plan-steward` (task is ready) → "Do Task N" (with `test-author` and
`trace-verifier` as needed) → `/code-review` → user merges → `plan-steward` (removes the task,
updates README) → `cleanup-steward` (what the task made obsolete) → `docs-author` (docstrings + API
reference for what the task added to `src/qira`) → `shelfware-auditor` before the next stage.

## Long term (after the port)

| What | Status | Notes |
|---|---|---|
| GitHub Actions CI | in place (Task 8) | `.github/workflows/ci.yml`: lint, `pytest -m unit` and `-m functional` on every push, `-m ui` where Firefox is available, coverage threshold for `src/qira`, `docker/test.sh` for both images. (Replaced the dead `.travis.yml`.) |
| Claude Code GitHub Action (`anthropics/claude-code-action`) | proposed (user decides) | PR review and `@claude` in issues and PRs. Needs an `ANTHROPIC_API_KEY` repository secret. |
| Dependabot | in place (`chore/dependabot`) | `.github/dependabot.yml`: weekly version-update PRs against `develop` for uv (the workspace `uv.lock`), docker (literal tags in `docker/`), github-actions and pre-commit; takes effect once merged into `master` (GitHub reads it from the default branch). Not covered: the `QEMU_TAG`/`BASE` build args (manual on purpose) and npm until Stage 3 adds a `package-ecosystem: "npm"` entry. Renovate (proposed earlier, for a regex manager on `QEMU_TAG`) was not adopted. |
| `devenv update` workflow | proposed | Scheduled job that runs `devenv update` and opens a PR; no bot updates `devenv.lock`. |
| `pip-audit` / OSV-Scanner, GitHub CodeQL | proposed | Dependency CVEs in CI; static analysis for Python, C (plugin) and JavaScript. |
| Scheduled routines (`/schedule`) | proposed | Monthly `shelfware-auditor` and `cleanup-steward` runs; weekly triage of dependency and CVE PRs; a watch for QEMU releases that change the plugin API. |
| release-please | proposed | Versions and changelogs from conventional commits (the history already roughly follows `docs:`, `test:`, …). |
| Zensical + mkdocstrings | in place (via `docs-author`, above) | Documentation site with the core API reference (`docs/api.md` + `docs/reference/`, `zensical.toml`); the REST reference comes from FastAPI's OpenAPI. Moved from mkdocs-material (end of life 2027-05-05) on 2026-12-11. Docstring gates: interrogate `fail-under` 95 and ruff `D` (google convention, ignoring D105/D107/D403) for `src/`, in CI and pre-commit. |
| GitHub Issues for open issues | proposed (with CI) | Move the "Open issues" table of UPGRADE.md to issues; `plan-steward` keeps the two in sync until then. |
