# Task 18 — Stage 2: settings and the CLI package

**Branch:** `feature/server-config-cli` · **Date:** 2026-12-11 · **§4:** Configuration, CLI

## What was done

* **`qira.config.Settings`** (pydantic-settings) replaces the frozen dataclass `QiraConfig`.
  Prefix `QIRA_`, reads `.env` from the working directory (or the file passed as
  `_env_file`), frozen. Precedence: keyword (CLI option) > environment > `.env` > default.
  * Every A3 name keeps working: `QIRA_TRACE_DIR`, `QIRA_ASM_FILE`, `QIRA_TRACER_DIR`,
    `QIRA_LIBS_DIR`, `QIRA_QEMU_PLUGIN`, `QIRA_TRACE_LIBRARIES`, `QIRA_TRACE_ENV` are field
    names; `QIRA_STATIC_CACHE_DIR` is an alias of `cache_dir` (new name `QIRA_CACHE_DIR`), and
    `QIRA_WEB_PORT` an alias of `port`.
  * New server fields: `host` (an IP address or an RFC 1123 host name, default `127.0.0.1`), `port` (3002),
    `socat_port` (4000, at most 65534 because `fork_port` is `socat_port + 1`), `with_static`,
    `cors_origins` (comma-separated), `log_level` (`DEBUG`…`CRITICAL`, any case), `max_runs`
    (positive, default 4; for Task 22).
  * The defaults are unchanged (`/tmp/qira_logs`, `/tmp/qira_asm`, `/tmp/qira_static_cache`,
    the checkout/XDG tracer and libs lookup, the Meson `build/libqira.so` preferred).
    `~` in paths is expanded.
  * Paths are `pathlib.Path` now. `trace_file_base` (a string with a trailing `/`) is now
    `trace_dir`; `static_cache_dir` is now `cache_dir`; `qemu_plugin` may be unset in the model and
    the resolved path is `Settings.plugin`. `with_overrides()` returns a **validated** copy
    (the old `dataclasses.replace` did not validate) and re-derives the plugin path when
    `tracer_dir` changes.
  * `qira.config.value_sources()` says where each value came from (option / environment with the
    variable name / `.env` with the variable name / default); `env_names(field)` lists a field's
    variables.
* **Callers migrated:** `core/program.py`, `core/tracers/qemu_plugin.py`, the CLI and all tests
  (8 test modules). No `QiraConfig` and no compatibility alias is left.
* **CLI package** `src/qira/cli/`: `main.py` (the `qira-core` group, entry point
  `qira.cli.main:main`), `common.py` (settings from options, readable validation errors),
  `trace.py` (`trace`, `fork`; moved from `cli.py` with `git mv`), `view.py` (`info`, `show`),
  `config.py` (`config show`), `clean.py` (`clean`), plus `__main__.py` (`python -m qira.cli`).
  * `qira-core --env-file PATH` picks the `.env` file (`--env-file ''` reads none).
  * `qira-core config show [--json]` prints each setting under its variable name with its value
    and source.
  * `qira-core clean [--yes] [--trace-dir DIR]` replaces `--flush-cache`: empties the trace dir
    and the static cache, truncates the asm file, keeps the directories (mount points). It asks for
    confirmation unless `--yes`, and refuses to empty a filesystem root or the home directory
    (a mistyped `QIRA_TRACE_DIR` must not wipe `$HOME`).
  * Invalid settings (from an option, the environment or `.env`) are a usage error (exit 2) with
    one line per problem naming the variable, e.g. `QIRA_PORT: Input should be less than or equal
    to 65535 (got '99999')`.
  * `info` now also takes the settings (static cache dir) instead of the bare environment.
* **`.env.example`** documents every setting (the server block is commented out); a functional test
  keeps it complete and loadable.
* **Docs:** README (settings, precedence, `config show`, `clean`), `docs/reference/qira.md` (the
  `qira.cli` modules). `zensical build --strict`: no issues.
* **Dependencies:** `pydantic-settings>=2.7` (needs `NoDecode`), `python-dotenv>=1.0`
  (already pulled in by pydantic-settings; listed because `value_sources` imports it directly).

### Deviation from §4: a flat model (approved)

§4 sketched a nested `tracer: TracerSettings` with `env_nested_delimiter="__"`. The A3 names are
flat (`QIRA_TRACER_DIR`, `QIRA_QEMU_PLUGIN`, `QIRA_TRACE_LIBRARIES`, …) and pydantic-settings cannot
alias a flat variable to a nested field. Keeping them would have needed a custom settings source.
A flat model with one variable per field is simpler and keeps every name. §4 is updated to match.
The user approved the flat model on 2026-12-11.
`wine_path` is not added (Windows is deferred). `ld_prefix` stays `libs_dir` until Task 6 decides
what replaces `fetchlibs.sh`.

No custom code replaces a library here. `value_sources` is a ~25-line helper: pydantic-settings
does not report where a value came from.

## Verification

```
export PATH=$PWD/.devenv/profile/bin:$PATH UV_CACHE_DIR=$TMPDIR/uv-cache UV_PYTHON_DOWNLOADS=never
uv run --env-file .env pytest -q -ra          # 350 passed (290 before), no skips
uv run ruff check src tests qiradb            # clean
uv run mypy                                   # no issues (qira.cli.* included)
uv run --group docs interrogate -c pyproject.toml src/qira   # 100%
uv run --group docs zensical build --strict   # no issues
uv run --env-file .env qira-core config show  # see below
```

`qira-core config show` with the repo's `.env` loaded by `uv run --env-file`:

```
QIRA_TRACE_DIR       = /tmp/qira_logs  [environment (QIRA_TRACE_DIR)]
QIRA_ASM_FILE        = /tmp/qira_asm  [environment (QIRA_ASM_FILE)]
QIRA_CACHE_DIR       = /tmp/qira_static_cache  [environment (QIRA_STATIC_CACHE_DIR)]
QIRA_TRACER_DIR      = /home/localadmin/src/qira/tracers  [default]
QIRA_QEMU_PLUGIN     = /home/localadmin/src/qira/tracers/qemu-plugin/build/libqira.so  [default]
...
QIRA_MAX_RUNS        = 4  [default]
```

| Criterion ("Done when" / Verification) | Test | Result |
|---|---|---|
| Precedence CLI option > environment > `.env` > default | `tests/unit/test_core_config.py::test_precedence_option_env_dotenv_default`, `::test_value_sources` | pass |
| Each A3 name (and the new names) sets its field | `tests/unit/test_core_config.py::test_env_names` (17 cases), `::test_dotenv_takes_legacy_names` | pass |
| Invalid ports and hosts rejected | `tests/unit/test_core_config.py::test_invalid_values_are_rejected` (14 cases), `::test_host_accepts_addresses_and_host_names` (7 cases), `::test_invalid_env_value_is_rejected`; `tests/unit/test_cli_core.py::test_invalid_setting_is_a_usage_error`; `tests/functional/test_cli_settings.py::test_config_show_rejects_bad_settings` | pass |
| `config show` output | `tests/unit/test_cli_core.py::test_config_show_lists_values_and_sources`, `::test_config_show_json`, `::test_empty_env_file_option_reads_none`; `tests/functional/test_cli_settings.py::test_config_show_reports_dotenv_and_environment` | pass |
| `clean` on `tmp_path` keeps the directory, empties it | `tests/unit/test_cli_core.py::test_clean_empties_but_keeps_the_dirs`, `::test_clean_asks_first`, `::test_clean_trace_dir_option_and_missing_dirs`, `::test_clean_refuses_root_and_home`; `tests/functional/test_cli_settings.py::test_clean_empties_the_configured_dirs` | pass |
| `qira-core trace tests/fixtures/bin/loop` with the settings from an env file | `tests/functional/test_cli_settings.py::test_trace_loop_with_settings_from_env_file[env-file-option]` and `[environment]` (the latter is what `uv run --env-file .env` does) | pass |
| The CLI package and entry point | `tests/functional/test_cli_settings.py::test_console_script_is_the_package_entry_point`; `tests/unit/test_cli_core.py::test_commands_are_registered` | pass |
| `.env.example` documents and loads every setting | `tests/functional/test_cli_settings.py::test_repo_env_example_loads` | pass |
| Existing CLI and core tests pass unchanged in what they assert | the whole suite (only imports and config construction changed in 7 modules) | 350 passed |
| No `QiraConfig` left | `grep -rn QiraConfig src tests` → nothing | pass |
| Immutability, validated `with_overrides` | `tests/unit/test_core_config.py::test_frozen_and_with_overrides` | pass |

## Not verified / found along the way

* **`ruff format --check src tests qiradb` already fails on `develop`**, so the CI lint job is red
  before this branch. Two files are affected: `src/qira/core/arch.py` (the register tables are
  hand-aligned) and `qiradb/src/qiradb/qiradb.pyi`. This branch leaves both as they are. Recorded
  as **I17** in UPGRADE.md. The fix is `# fmt: off`/`# fmt: on` around the tables in `arch.py`
  plus a format of the `.pyi`. It is a small separate commit, outside this task.
* I12 (a test run tries to reach `raw.githubusercontent.com`) and I13 (one unhandled-thread
  warning) are still there. This task did not change them.
* The `--env-file` default `.env` is relative to the working directory, as pydantic-settings
  reads it. An installed `qira-core` run elsewhere reads that directory's `.env`. Only `QIRA_*`
  keys are used and other keys are ignored.

## Open questions for the user

None. Decided by the user on 2026-12-11, after the first version of this branch:

* **Flat settings model:** approved (see above).
* **`QIRA_HOST` accepts host names**, not only IP addresses as §4 and the legacy `ipaddr` check
  had it. `qira.config.Host` takes an IP address (normalised, e.g. `::0` → `::`) or an RFC 1123
  host name (`localhost`, `devserver-01`, `qira.example.org`; lower-cased, a trailing dot dropped).
  Names are not resolved when the settings load; the server resolves them when it binds (Task 19
  on). A name whose last label is all digits is rejected, so a mistyped address such as
  `300.1.1.1` is an error, not a host name. The check is ~15 lines of Python `re`: pydantic has no
  host-name type, and its `pattern` constraint uses Rust regex, which has no lookarounds.

## For the next tasks

* **Task 22:** use `settings.max_runs`, `settings.socat_port` and `settings.fork_port`, plus
  `settings.bind_host` for the listening address. `QemuPluginBackend(settings)` takes `Settings`.
* **Task 19/21/28:** `host`, `port`, `cors_origins`, `log_level` and `with_static` are in place.
  Add new commands as modules in `src/qira/cli/` and register them in `cli/main.py`; build
  settings with `qira.cli.common.load_settings(ctx, **options)` so option > env > `.env` holds.
  Task 28 renames the script `qira-core` → `qira` (entry point `qira.cli.main:main` stays).
* `QIRA_ASM_FILE` stays as long as the plugin takes `asm=` from it.
