#!/usr/bin/env bash
# Cross-build tests/fixtures/src/loop.c into tests/fixtures/bin/<arch>/loop for every arch the
# multi-arch tracer supports (Task 12), forktest.c (Task 15, fork/replay) for x86_64 and
# aarch64, threads.c (Task 16, multithreaded programs) and interact.c (Task 22, interactive
# runs over stdin/stdout and the socat server) for x86_64 and aarch64, using zig cc as a
# self-contained cross toolchain.
#
#   uv run --group cross tests/fixtures/src/build.sh
#
# Static musl builds: no interpreter or sysroot is needed to run them under qemu-<arch>. mips
# needs the soft-float musleabi ABI; arm is forced to the ARM (not Thumb) encoding so it matches
# capstone's CS_MODE_ARM. The committed ELFs are a few KB each; rerun this to refresh them.
set -euo pipefail
cd "$(dirname "$0")"
SRC=loop.c
OUT=../bin

zig() { python -m ziglang "$@"; }   # ziglang from the `cross` dependency group

# arch : zig target : extra flags   (SRC: which fixture, default loop.c)
build() {
  local arch=$1 target=$2; shift 2
  local dir="$OUT/$arch"
  mkdir -p "$dir"
  echo "== $arch ${SRC%.c} ($target $*)"
  zig cc -target "$target" "$@" -static -Oz -o "$dir/${SRC%.c}" "$SRC"
}

build x86_64  x86_64-linux-musl
build i386    x86-linux-musl
build arm     arm-linux-musleabi      -marm
build aarch64 aarch64-linux-musl
build mips    mips-linux-musleabi     -msoft-float
build mipsel  mipsel-linux-musleabi   -msoft-float
build ppc     powerpc-linux-musleabi
build riscv64 riscv64-linux-musl

SRC=forktest.c
build x86_64  x86_64-linux-musl
build aarch64 aarch64-linux-musl

SRC=threads.c
build x86_64  x86_64-linux-musl
build aarch64 aarch64-linux-musl

SRC=interact.c
build x86_64  x86_64-linux-musl
build aarch64 aarch64-linux-musl

echo "done: $(cd "$OUT" && ls */loop */forktest */threads */interact | tr '\n' ' ')"
