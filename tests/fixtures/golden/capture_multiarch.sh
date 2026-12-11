#!/usr/bin/env bash
# Capture the per-arch golden fixtures (Task 12): trace each arch's loop fixture with the plugin,
# then export its queries.json. Run from the repo root in the devenv shell, after building the
# plugin (meson) and the fixture binaries (tests/fixtures/src/build.sh):
#
#   uv run --env-file .env tests/fixtures/golden/capture_multiarch.sh
#
# Register values vary per capture (ASLR); the committed bytes are what the golden tests read.
set -euo pipefail
cd "$(dirname "$0")/../../.."   # repo root

PLUGIN="${QIRA_QEMU_PLUGIN:-$PWD/tracers/qemu-plugin/build/libqira.so}"
[ -f "$PLUGIN" ] || { echo "build the plugin first (meson compile -C tracers/qemu-plugin/build)"; exit 1; }

for arch in arm aarch64 mips ppc riscv64; do
  bin="tests/fixtures/bin/$arch/loop"
  out="tests/fixtures/golden/$arch"
  [ -f "$bin" ] || { echo "missing $bin (run tests/fixtures/src/build.sh)"; exit 1; }
  echo "== capturing $arch"
  rm -rf "$out"; mkdir -p "$out"
  QIRA_TRACE_DIR="$out" QIRA_ASM_FILE="$out/asm" QIRA_QEMU_PLUGIN="$PLUGIN" \
    qira-core trace "$bin"
  rm -f "$out/asm"
  python tests/compare_traces.py export "$out" --arch "$arch" --out "$out/queries.json"
done
echo "captured: arm aarch64 mips ppc riscv64"
