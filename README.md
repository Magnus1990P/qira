# QIRA

* QIRA is a competitor to strace and gdb
* See http://qira.me/ for high level usage information
* All QIRA code is released under MIT license
* Other code in this repo released under its respective license

## Status

This is the Python 3 fork of QIRA, being modernised to run on Debian 13. Done so far: the Python 3
port (Task 1), the QEMU 11.1 plugin tracer replacing the QEMU 2.5 fork (Tasks 3, 5, 11, 12), the
CI and golden fixtures (Stage 0), the qiradb wheel and conformance suite (Task 13), the new core
package `qira.core` (Tasks 10, 14), fork/replay (Task 15), multithreaded programs (Task 16), and
the new server (Stage 2: settings and CLI, runs with stdin/stdout and the socat port, the REST API,
the WebSocket, a Socket.IO adapter that keeps the current UI working, and `qira` itself on the new
stack; Tasks 18–22, 27, 28). Linux comes first: next are a Docker deployment of the whole stack and
an interactive user test, then the removal of the legacy code and the new UI (Stage 3). Tracing
Windows binaries under Wine is deferred until QIRA on Linux is complete. See [UPGRADE.md](UPGRADE.md)
for the roadmap, what is in progress and the open issues.

## Supported OS

<pre>
Host: Debian 13 (x86_64).
Tracer: the QEMU 11.1 TCG plugin (tracers/qemu-plugin/, libqira.so), loaded into unmodified
  qemu-user. Guest architectures: i386, x86_64, arm, aarch64, mips, mipsel, ppc, riscv64.
  mips records instructions, memory and the pc only (QEMU exposes no mips registers to plugins);
  register reads (R records) are derived for x86, arm and aarch64 only.
Docker images for debian:13 and ubuntu:26.04 are defined in docker/ (a best-effort CI job builds
  the debian:13 one).
Windows binaries are view-only (from a trace captured elsewhere); Wine support (Stage 1B) is
  deferred until QIRA on Linux is complete.
</pre>

## Installing release

See instructions on [qira.me](http://qira.me/) to install 1.3

## Installing trunk (Debian 13, Python 3)

QIRA is a [uv](https://docs.astral.sh/uv/) project. The development shell is defined with
[devenv](https://devenv.sh/) (`devenv.nix`); with [direnv](https://direnv.net/) it is entered
automatically and `.env` is loaded. The shell provides Python 3.13, uv, the plugin-enabled
`qemu-user` 11.1.x and what the plugin build needs.

<pre>
git clone &lt;URL of this fork&gt; qira   # this fork, not upstream geohot/qira (Python 2 only)
cd qira/
cp .env.example .env # QIRA_* settings, edit as needed
direnv allow         # or: devenv shell (runs uv sync: creates .venv and compiles qiradb)
meson setup tracers/qemu-plugin/build tracers/qemu-plugin && meson compile -C tracers/qemu-plugin/build   # build libqira.so
uv run pytest        # tests
./qira /bin/ls /     # legacy web UI on port 3002; or: uv run qira /bin/ls /
</pre>

Without the plugin, `qira` can only open existing traces. Meson and Ninja come from the uv `dev`
group (in `.venv`). Without devenv you need `python3-dev`, `build-essential`, uv, glib headers
(`libglib2.0-dev`, `pkg-config`) and a qemu-user 11.1 built with `--enable-plugins` (Debian's is
static and cannot load plugins); run `uv sync` yourself, build the plugin with `uv run meson …`
(`-Dqemu_plugin_include=<qemu prefix>/include`, which the devenv shell sets through
`QEMU_PLUGIN_INCLUDE`), and pass the settings with `uv run --env-file .env qira …`.

Or install the commands as a uv tool:

<pre>
uv tool install .
</pre>

An installed copy looks for the tracer in `${XDG_DATA_HOME:-~/.local/share}/qira/tracers/`;
nothing installs it there yet, so it can only open existing traces until Task 4 adds the install
step. For tracing, use the devenv shell above. `install.sh` still targets Ubuntu 16.04 and needs
sudo; don't use it (see [UPGRADE.md](UPGRADE.md) Task 4).

Docker: `docker/build.sh` builds the image (upstream QEMU 11.1.3 + `libqira.so` built from
source), `docker/test.sh` runs the tests in it. A compose deployment of the whole stack with an
operating guide is planned (UPGRADE.md Task 23).

## Using it

One command, `qira` (`./qira` in a checkout; `qira-core` is an alias until the legacy code goes):

* `qira run BINARY [ARGS]` (or just `qira BINARY [ARGS]`) traces BINARY as run 0, with its
  stdin and stdout on your terminal, and serves the web UI at `http://127.0.0.1:3002/` until
  Ctrl-C; the UI stays up after the program exits. It empties the trace dir first
  (`--keep-runs` keeps it). Options: `-s/--server` (trace BINARY once per connection to the
  socat port, 4000: `nc 127.0.0.1 4000`; forks wait on port 4001), `--gate-trace ADDR` (trace
  nothing until ADDR runs), `-t/--trace-libraries`, `-S/--static`, `--no-run` (only serve what
  is there), `--host`, `--port`, `--socat-port`, `--trace-dir`, `--env NAME=VALUE`. The legacy
  names `--web-port`, `--no-delete-runs` and `--tracelibraries` still work. If a QIRA already
  listens on the port, `qira BINARY` only traces into the shared trace dir and the running
  server shows the new trace.
* `qira serve [BINARY] [--host H] [--port N] [--trace-dir DIR] [--static]` serves the traces
  already in the trace dir.
* Both serve the same server: the legacy web UI at `/` (through a Socket.IO adapter), the REST
  API under `/api/v1` (interactive docs at `/api/v1/docs`; runs and forks:
  `POST /api/v1/runs`, `POST /api/v1/traces/{fork}/fork`) and live data on the WebSocket
  `/api/v1/ws`.
* `qira trace BINARY [ARGS]` records a trace (and `<id>.meta.json`) without a server;
  `--trace-dir`, `--asm`, `--env NAME=VALUE`. `qira trace --server [--socat-port N] BINARY` is
  the socat loop without the UI.
* `qira fork RUN CLNUM [--reg NAME=VALUE] [--mem ADDR=HEX]` re-runs trace RUN up to CLNUM (the
  program's syscalls are answered from the trace), applies the edits and runs on live. A guest
  `fork()` gets its own trace.
* `qira info BINARY` identifies a binary (ELF, PE, Mach-O); `qira show BINARY RUN` summarises a
  trace.
* `qira config show [--json]` prints the effective settings and where each value came from
  (option, environment, `.env` or default).
* `qira clean [--yes]` empties the trace dir and the static cache and truncates the asm file; the
  directories themselves are kept (they can be mount points). It replaces the legacy
  `--flush-cache`.

The legacy launcher is still there for comparisons only, as `python -m qira.legacy.qira`.

A trace of a multithreaded program records which thread ran each instruction and when threads
started and exited (`<id>_tidmap`, `<id>_threads.jsonl`); `qira.core` can follow one thread. The
legacy UI shows the process view only. The Python API is documented in [docs/api.md](docs/api.md)
(built with Zensical: `uv run --group docs zensical build --strict`).

Settings (`QIRA_*` environment variables, usually set in `.env`; see `.env.example`). `qira`
reads `./.env` itself (`qira --env-file PATH` for another file); a command-line option beats
the environment, which beats `.env`, which beats the default:

* `QIRA_TRACE_DIR` (default `/tmp/qira_logs/`), `QIRA_ASM_FILE` (`/tmp/qira_asm`): where traces
  and the disassembly go. The plugin takes them as `dir=`/`asm=` arguments.
* `QIRA_CACHE_DIR` (or the older `QIRA_STATIC_CACHE_DIR`): the static analyser's name cache.
* `QIRA_TRACER_DIR`, `QIRA_QEMU_PLUGIN`: overrides for where `qemu/qemu-<arch>` and `libqira.so`
  are found. By default a checkout uses its own `tracers/` (the Meson `build/` output) and an
  installed copy `${XDG_DATA_HOME:-~/.local/share}/qira/tracers/`; `qemu-<arch>` on `PATH` is used
  otherwise.
* `QIRA_TRACE_LIBRARIES=1`: also trace shared-library code (`qira run -t`).
* `QIRA_TRACE_ENV`: a traced program gets only the system's variables (`PATH`, `HOME`, `USER`,
  `LANG`, `LC_*`, `TERM`, `TZ`, `TMPDIR`, …), because its environment is stored in the trace;
  list more variable names here (comma-separated) to pass them through.
* `QIRA_LIBS_DIR`: the `libs/` folder from `fetchlibs.sh`; legacy, goes away in Task 6.
* Server settings, used once the new server lands (Tasks 21, 28): `QIRA_HOST` (an IP address or host name,
  default `127.0.0.1`), `QIRA_PORT` (3002; `QIRA_WEB_PORT` also works), `QIRA_SOCAT_PORT` (4000;
  forks use the next port), `QIRA_WITH_STATIC`, `QIRA_CORS_ORIGINS` (comma-separated),
  `QIRA_LOG_LEVEL`, `QIRA_MAX_RUNS` (concurrent traced runs, default 4). Invalid values (a port
  out of range, a host that is neither an IP address nor a valid host name) are
  rejected with the variable's name.

## Tests

<pre>
uv run pytest             # everything (tests/ and qiradb/tests/)
uv run pytest -m unit     # quick unit level
uv run pytest -m functional
uv run pytest -m ui       # web UI in headless Firefox (Selenium, geckodriver from the devenv shell)
uv run pytest --cov       # coverage of the qira package
uv run pytest --benchmark-disable   # skip the qiradb benchmarks' timing runs
</pre>

Every test is marked `unit`, `functional` or `ui`; see the Testing strategy in
[UPGRADE.md](UPGRADE.md). Functional tests that need the plugin, a QEMU target or Firefox are
skipped with the reason (`-ra`) when it is missing. Lint: `uv run pre-commit run --all-files`
(ruff, mypy).

## Installation Extras (legacy)

These belong to the old stack and are removed in Task 6; they are not supported with the QEMU
plugin tracer:

* ./fetchlibs.sh fetched the libraries for i386, armhf, armel, aarch64, mips, mipsel, and ppc
* ./tracers/pin_build.sh installed the QIRA PIN plugin (`--pin`); PIN is not carried over


## Releases

* v1.3 -- Update using pinned python packages
* v1.2 -- Many many changes. Forced release due to v1.0 not working anymore.
* v1.1 -- Support for names and comments. Static stuff added. Register colors.
* v1.0 -- Perf is good! Tons of bugfixes. Quality software. http://qira.me/
* v0.9 -- Function indentation. haddrline added (look familiar?). Register highlighting in hexdump.
* v0.8 -- Intel syntax! Shipping CDA (cda a.out) and experimental PIN backend. Bugfixes. Windows support?
* v0.7 -- DWARF support. Builds QEMU if distributed binaries don't work. Windows IDA plugin.
* v0.6 -- Added changes before webforking. Highlight strace addresses. Default on analysis.
* v0.5 -- Fixed regression in C++ database causing wrong values. Added PowerPC support. Added "A" button.
* v0.4 -- Using 50x faster C++ database. strace support. argv and envp are there.
* v0.3 -- Built in socat, multiple traces, forks (experimental). Somewhat working x86-64 and ARM support
* v0.2 -- Removed dependency on mongodb, much faster. IDA plugin fixes, Mac version.
* v0.1 -- Initial release


## UI

<pre>
At the top, you have 4 boxes, called the controls.
  Blue = change number, grey = fork number
  red = instruction address (iaddr), yellow = data address (daddr).

On the left you have the vtimeline, this is the full trace of the program.
  The top is the start of the program, the bottom is the end/current state.
  More green = deeper into a function.
  The currently selected change is blue, red is every passthrough of the current iaddr
  Bright yellow is a write to the daddr, dark yellow is a read from the daddr.
  This color scheme is followed everywhere.

Below the controls, you have the idump, showing instructions near the current change
Under that is the regviewer, datachanges, hexeditor, and strace, all self explanatory.
</pre>


## Mouse Actions
Click on vtimeline to navigate around. Right-click forks to delete them. Click on data (or doubleclick if highlightable) to follow in data. Right-click on instruction address to follow in instruction.

## Keyboard Shortcuts in web/client/controls.js
<pre>
j -- next invocation of instruction
k -- prev invocation of instruction

shift-j -- next toucher of data
shift-k -- prev toucher of data

m -- go to return from current function
, -- go to start of current function

z -- zoom out max on vtimeline

left  -- -1 fork
right -- +1 fork
up    -- -1 clnum
down  -- +1 clnum

esc -- back

shift-c -- clear all forks

n -- rename instruction
shift-n -- rename data
: -- add comment at instruction
shift-: -- add comment at data

g -- go to change, address, or name
space -- toggle flat/function view

p -- analyze function at iaddr
c -- make code at iaddr, one instruction
a -- make ascii at iaddr
d -- make data at iaddr
u -- make undefined at iaddr
</pre>

## Windows

Windows binaries are currently **view-only**: QIRA can display a trace captured elsewhere (e.g.
`tests_manual/windows/`), and `qira info` identifies a PE file, but it cannot record one yet.
Tracing Windows binaries under Wine inside the QEMU plugin (Tasks 17 and 24, starting with a
go/no-go spike) is deferred until QIRA on Linux is complete, and a Windows-native tracer
(DynamoRIO) is planned for Stage 5 (see [UPGRADE.md](UPGRADE.md)). The old Python 2.7 `install.bat` path is gone.


## Session state
<pre>
clnum -- selected changelist number
forknum -- selected fork number
iaddr -- selected instruction address
daddr -- selected data address

cview -- viewed changelists in the vtimeline
dview -- viewed window into data in the hexeditor
iview -- viewed address in the static view

max_clnum -- max changelist number for each fork
dirtyiaddr -- whether we should update the clnum based on the iaddr or not
flat -- if we are in flat view
</pre>


## Static

QIRA static has historically been such a trash heap it's gated behind -S. QIRA should not be trying to compete with IDA.

User input and the actual traces of the program should drive creation of the static database. Don't try to recover all CFGs, only what ran.

The basic idea of static is that it exists at change -1 and doesn't change ever. Each address has a set of tags, including things like name.

