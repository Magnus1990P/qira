# Task 13 — Stage 1C: qiradb wheel build + conformance suite

**Branch:** `feature/qiradb-conformance` · **§3:** 1C · **Depends on:** Task 10 (in `develop`)

## Goal

A reproducible qiradb wheel built in Docker/CI on Python 3.12+, and a conformance suite
(`qiradb/tests/`) that is the contract for any later backend (Stage 4 Rust). Also finish
`core/db.py`'s `meta.json` reading.

## What was done

### 1. qiradb is its own distribution (`qiradb/`)

`middleware/qiradb/` moved (with `git mv`, so history follows) to **`qiradb/src/qiradb/`**, a
standalone setuptools + Cython project. I kept setuptools + Cython (the smaller diff) rather than
moving to scikit-build-core, as the task allowed. The C++ and the `.pyx` are unchanged.

| File | Purpose |
|---|---|
| `qiradb/pyproject.toml` | distribution `qiradb` 1.4.0, `requires-python >=3.12`, no runtime deps; uv `cache-keys` (moved from the root) |
| `qiradb/setup.py` | the extension `qiradb.qiradb` (was the root `setup.py`, which is gone); adds `-ffile-prefix-map=<build dir>=.` so the wheel is reproducible |
| `qiradb/MANIFEST.in` | the sdist carries the C++/`.pxd`/`.pyi` sources; `prune tests` |
| `qiradb/src/qiradb/qiradb.pyi`, `py.typed` | type stub of `PyTrace` (PEP 561); mypy now types `core/db.py`'s calls |
| `qiradb/README.md` | build/test commands |

The root `pyproject.toml` makes `qiradb` a **uv workspace member** (`[tool.uv.workspace]`,
`qiradb = { workspace = true }`) and a dependency of `qira`. The root package no longer builds
anything native (`Cython` dropped from its `build-system`). `qira.legacy.qiradb` is gone. Its two
users import the top-level `qiradb` instead: `middleware/qira_program.py` and
`tests/compare_traces.py`. `uv sync` still builds qiradb editable (in place) for development, and
`uv tool install .` still works: qiradb is installed as a wheel.

Why a separate distribution rather than a wheel of `qira` itself:

- Task 6 deletes `middleware/`, so qiradb had to move out of it anyway.
- The target layout in §2 already lists `qiradb/`, and the Stage 1 and Stage 4 verification commands run `pytest qiradb/tests`.
- Stage 4 swaps the backend behind the same API.

### 2. Wheel builds: Docker and CI

* **Docker** (`docker/Dockerfile`): a new **`qiradb-build`** stage copies only `qiradb/` and runs
  `uv build`. It builds the sdist, then the wheel from the sdist, which proves the sdist is
  complete. It prints the sha256 of both into `/dist`.
  * `app-build` installs the lock without qiradb (`--no-install-package qiradb`), then installs
    **that wheel**.
  * `test` re-syncs with the dev group using `--inexact`, so the wheel stays (a plain sync removes
    it; I checked this locally). That means the conformance suite runs **against the installed
    wheel**.
  * `runtime` copies the venv as before.
  * `SOURCE_DATE_EPOCH` is a build arg. `.dockerignore` now also excludes the host's editable
    build (`qiradb/build`, the in-place `.so`) and the Hypothesis/benchmark caches.
* **CI** (`.github/workflows/ci.yml`): a new **`qiradb-wheel`** job with the matrix
  **3.12 / 3.13 / 3.14**. Each run:
  * builds the sdist and the wheel, builds the wheel a second time, and `cmp`s the two
    (reproducibility gate);
  * installs the wheel (not the workspace member);
  * runs `qiradb/tests` + the `core/db` tests with `--benchmark-json`;
  * uploads the wheel, the sdist and the benchmark JSON as artifacts.

  `lint` now also covers `qiradb/`.

**Reproducible:** wheels built twice from the sdist, and once straight from the checkout, are
byte-identical (`e2c51ab1…` here, Python 3.13). Before the `-ffile-prefix-map` fix, the uv
temporary build directory ended up in the `.so`'s debug info and every build differed.

### 3. The conformance suite (`qiradb/tests/`, 43 tests)

`QIRA_DB_BACKEND` selects the backend: `cpp` (default) → `qiradb`, `rust` → `qiradb_rs`
(Stage 4). It is a usage error (not a skip) if the selected backend does not import, so
`QIRA_DB_BACKEND=rust uv run pytest qiradb/tests` from §8 works as written.

| File | Level | What it pins |
|---|---|---|
| `test_conformance_api.py` | unit | 28 rules on hand-written logs written with `qira.core.log`. Covers: min/max clnum (incl. a fork-style offset start); registers (`-1` and past-the-end = latest, R doesn't write, last write in a clnum wins, writes past the register file ignored, index = address // size, 64-bit values); memory (LE/BE, valid mask `0x100`, loads also commit, size in bits, per-clnum history, lengths); `fetch_changes_by_clnum` (order, limit 0/-1/n, unknown clnums, holes, all six types incl. `s`); `fetch_clnums_by_address_and_type` (start inclusive/end exclusive, limits, str/bytes type, dedup); `get_pmaps` priority (instruction > memory > romemory, register records make no pages); empty log; missing file → `OSError`; str/bytes paths. |
| `test_conformance_properties.py` | unit | **Hypothesis**: random well-formed logs (4/8-byte registers, LE/BE, clnum gaps, out-of-range register writes, overlapping 8–64-bit memory across a page boundary, syscall records). Every query must equal the **reference model**. |
| `test_conformance_golden.py` | functional | The golden `loop` (x86_64, 30 regs from `0.meta.json`), `hello_trace` (i386) and, locally, `samples/legacy/0`, cross-checked against the model on a fixed sample. `hello_trace` fixed answers are ported from the old test. Growing logs: `did_update` is reported once per pass, it turns true again while the tracer appends, and records past the header count are not read. |
| `test_benchmarks.py` | functional | **pytest-benchmark** on a 160k-record synthetic log: ingest; `fetch_registers`; a 4 KiB `fetch_memory`; `fetch_changes_by_clnum`; the longest `fetch_clnums_by_address_and_type` posting list; `get_pmaps`. **Peak RSS** is measured in a fresh interpreter. |
| `refmodel.py` | — | the oracle (see below) |
| `qiradb_conformance.py`, `conftest.py` | — | paths/helpers; the `backend` and `make_trace` fixtures |

`tests/unit/test_qiradb.py` was removed: all of its checks are in the suite (most of them in
`test_conformance_api.py` / `test_hello_trace_known_answers`).

**Custom code, and why:** `refmodel.py` (about 100 lines) is a pure-Python model of the query
semantics, written from `Trace.cpp`. It is the specification the backends are tested against, so it
has to be independent of any implementation, and no maintained package models QIRA's log format.
Everything else uses shelf-ware: pytest, Hypothesis, pytest-benchmark, `uv build`, setuptools,
Cython.

The suite is a package (`qiradb/tests/__init__.py`, relative imports) on purpose. Without that,
pytest names its `conftest.py` plain `conftest`, and the `from conftest import …` used throughout
`tests/` then picked up the wrong file (14 collection errors).

**Benchmark baseline (C++)** saved with `--benchmark-save=cpp-baseline` in
`qiradb/benchmarks/Linux-CPython-3.13-64bit/0001_cpp-baseline.json` (devserver-01, 4-vCPU QEMU VM):

| Benchmark | Median |
|---|---|
| ingest 160k records (incl. the 10 ms poll) | 175 ms |
| `fetch_registers` (30 regs) | 1.4 µs |
| `get_pmaps` | 2.2 µs |
| `fetch_changes_by_clnum` (8 records) | 9.2 µs |
| `fetch_memory` 4 KiB | 0.76 ms |
| `fetch_clnums_by_address_and_type` (20k hits) | 2.3 ms |
| peak RSS for ingesting 160k records | +31 MB (20 → 52 MB), ~195 B/record |

Compare a later run with `uv run pytest qiradb/tests/test_benchmarks.py --benchmark-only
--benchmark-storage=file://qiradb/benchmarks --benchmark-compare`. The numbers depend on the
machine; Stage 4 should compare on the same host.

### 4. `core/db.py` finished

* Imports the standalone `qiradb.PyTrace`.
* **`wait_for_update` waited for only one ingest pass.** qiradb indexes at most 1M records per
  pass and sets `did_update` after each one, so `open_trace` returned **half-indexed** for any
  trace over 1M records. With the old logic, `test_core_db_ingest.py` saw maxclnum 1013 of 1099.
  It now waits until the last clnum that is in the log at the call is fully indexed. The new
  `_log_tail` reads the log's tail; `fetch_changes_by_clnum` only returns indexed records, so it
  is an exact probe.
* An **empty log** used to time out after 30 s (qiradb never reports a pass for it); now
  `open_trace` returns at once.
* `meta.json`: `archinfo_from_meta` rejects a `format_version` this reader does not know
  (`SUPPORTED_FORMAT_VERSIONS = {1}`; Task 16 adds 2). `TraceDB` rejects a non-positive register
  size/count. `TraceDB.changes` is typed by the stub.

## How it was verified

| Check | Command | Result |
|---|---|---|
| whole suite | `uv run --env-file .env pytest` | **147 passed** (was 98; −4 retired, +53 new), 1 known warning (the `qira_asm_file` bug, Task 14) |
| quick run | `uv run pytest -m unit` | 101 passed |
| CI test gate | `pytest -m "unit or functional" --cov --cov-fail-under=35` | 147 passed, coverage 56.8 % (`core/db.py` 90 %) |
| lint/types | `ruff check` / `ruff format --check` on `src tests qiradb`; `mypy` | clean |
| wheel builds, sdist complete | `uv build --package qiradb` | sdist + `qiradb-1.4.0-cp313-cp313-linux_x86_64.whl` (8 files: module, stub, `py.typed`, metadata) |
| reproducible | two sdist→wheel builds + one direct `--wheel` build, `SOURCE_DATE_EPOCH` set | three identical sha256 |
| suite against the **installed wheel** | fresh env: `uv sync --frozen --no-editable --no-install-package qiradb` + `uv pip install <wheel>` + `pytest qiradb/tests tests/unit tests/functional/test_core_db_ingest.py` | 115 passed, 1 failed: `test_default_tracer_dir`, which **fails the same way on `develop`** in any non-editable install without `QIRA_TRACER_DIR` (the Docker image sets it) |
| the properties bite | three mutations of `refmodel.py` (endianness, limit off-by-one, inclusive end) | each fails the Hypothesis test |
| the wait fix matters | old `wait_for_update` against `test_core_db_ingest.py` | fails (1013 ≠ 1099) |
| test order | `pytest qiradb/tests tests/unit` and `tests/unit qiradb/tests` | both pass |
| tool install | `uv tool install .` (throwaway `UV_TOOL_DIR`) | installs `qira`, `qira-core`; `qiradb` comes in as a wheel |

## Criteria → tests

| Done when | Test / check | Result |
|---|---|---|
| the wheel builds in Docker on Python 3.12+ | `docker/Dockerfile` `qiradb-build` stage | **not run** (podman, user-only; see below) |
| the wheel builds in CI on Python 3.12+ | `.github/workflows/ci.yml` `qiradb-wheel` (3.12/3.13/3.14) | **not run** (runs when you push); the same steps pass locally on 3.13 |
| the conformance suite passes | `qiradb/tests/test_conformance_{api,properties,golden}.py` | 36 passed |
| … covering `get_min/maxclnum` | `test_min_max_clnum*`, properties, golden | pass |
| … `did_update` while growing | `test_did_update_while_growing`, `test_did_update_is_reported_once_per_pass`, `test_unpublished_records_are_not_read` | pass |
| … `get_pmaps` | `test_pmaps`, `test_pmaps_priority`, properties, golden | pass |
| … `fetch_registers` | `test_register_*`, properties, golden | pass |
| … `fetch_memory` valid mask | `test_memory_*`, `test_fetch_memory_length`, properties | pass |
| … `fetch_changes_by_clnum` | `test_changes_by_clnum*`, `test_change_types`, properties, golden | pass |
| … `fetch_clnums_by_address_and_type` limits/ranges | `test_clnums_*`, properties (random start/end/limit), golden | pass |
| … on golden logs + synthetic logs via `core/log.py` | `test_conformance_golden.py`; every other test writes with `qira.core.log.write_log` | pass |
| benchmarks pass | `qiradb/tests/test_benchmarks.py` (7) | pass; baseline committed |
| pytest-benchmark + Hypothesis in the `dev` group | `pyproject.toml` | done (+ a Hypothesis round-trip in `tests/unit/test_core_log.py`) |
| `core/db.py` reads `meta.json` (finalised) | `tests/unit/test_core_db.py` (layout from meta incl. big-endian, unknown `format_version`, bad layout, empty log, `_log_tail`), `tests/functional/test_core_db_ingest.py` (> 1M records) | pass |

## What could not be verified, and what you need to run

1. **Docker** (Claude cannot run podman). **User run of `docker/test.sh` (2026-11-29):** the
   `test` stage passes on **debian:13** and on **ubuntu:26.04** (138 passed, 8 skipped, 1 `ui`
   deselected = the full 147; `samples/legacy/` is not in the image). So the wheel builds and
   passes the conformance suite on both bases. On Ubuntu, the "starts" check then failed:
   `test.sh` ran the runtime image `qira:ubuntu26.04`, which only `build.sh` builds, so podman
   tried to resolve the short name against registries. `test.sh` now builds the runtime image
   itself. Still to run:
   ```sh
   BASES="ubuntu:26.04" docker/test.sh                                             # the "starts" check
   podman build -f docker/Dockerfile --target qiradb-build -t qira:qiradb-build .   # twice: same wheel sha256?
   ```
2. **hadolint** on the new stage: Claude's auto mode refused to run `uvx` (it downloads a tool
   from PyPI). Please run `uvx --from hadolint-bin hadolint docker/Dockerfile` (or your usual
   hadolint).
3. **CI** on 3.12 and 3.14 (only 3.13 exists here): this happens when you push the branch.

## Open questions for the user

* qiradb has its own version (`1.4.0`, the QIRA release it came from), separate from `VERSION`.
  Should it follow `VERSION` instead? I kept them separate so a backend can change version
  without a QIRA release.
* The committed benchmark baseline records `devserver-01` as the host (pytest-benchmark's
  `machine_info`). If the baseline should be machine-neutral, the alternative is to keep only the
  CI artifacts.
* A test somewhere in the suite tries `raw.githubusercontent.com` (refused by the sandbox), as it
  already did on `develop`. Nothing fails, but it is a network call that unit/functional tests
  should not make. I did not chase it in this task.

## Notes for the next tasks

* **Stage 4 (Rust):** provide a module `qiradb_rs` with the same `PyTrace` API (see the
  `qiradb.pyi` stub) and run `QIRA_DB_BACKEND=rust uv run pytest qiradb/tests`. Then compare
  benchmarks with `--benchmark-compare` against `qiradb/benchmarks/`. `core/db.py` still
  hard-imports the C++ backend; the `QIRA_DB_BACKEND` switch in `core/db.py` belongs to Stage 4.
* **Task 16 (threads):** add the per-thread queries to the suite. Rules: add them to `refmodel.py`
  and `qiradb.pyi`, and add a synthetic two-thread log; bump `SUPPORTED_FORMAT_VERSIONS` to
  `{1, 2}`.
* **Task 23** consumes the `qiradb-build` stage (it exists now); compose only needs to use it.
* **Task 6:** the root `setup.py` is already gone, so only the `qira` launcher script is left
  from that line.
* The reference model only covers well-formed logs. Two C++ quirks are deliberately **not**
  pinned: a clnum with two `I` records misaligns `clnum_to_entry_number_`, and a backwards clnum
  breaks it; neither occurs in tracer output. The 1M-records-per-pass batching is not pinned either.
* With the repo root as cwd, `python -c "import qiradb"` can resolve to the `qiradb/` project
  folder as a namespace package if qiradb is not installed. pytest and `uv run` are unaffected.
