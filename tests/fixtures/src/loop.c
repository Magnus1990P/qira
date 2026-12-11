/*
 * loop.c -- a tiny, deterministic test program for the multi-arch tracer (Task 12).
 *
 * A fixed counted loop with a data dependency (so capstone sees register reads), then one
 * write(2) of a single byte. No printf/malloc, so a static musl build is a few KB and the trace
 * is short and identical run to run (apart from ASLR'd stack/library addresses).
 *
 * Built for every arch by build.sh with zig cc; the ELFs live in tests/fixtures/bin/<arch>/loop.
 */
#include <unistd.h>

#define LOOP_COUNT 10

int main(void) {
  volatile int acc = 0;
  for (int i = 0; i < LOOP_COUNT; i++) {
    acc += i;
  }
  char c = (char)('0' + (acc % 10)); /* sum(0..9)=45 -> '5' */
  write(1, &c, 1);
  return 0;
}
