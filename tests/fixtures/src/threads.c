/*
 * threads.c -- fixture for multithreaded tracing (Task 16).
 *
 * The main thread starts two pthreads and then does the same work itself: each of the three
 * threads calls work(seed) with its own seed (0x1000, 0x2000, 0x3000), a bounded loop, and
 * stores the result. The main thread first writes "work <address of work, hex>\n" (the fixture
 * is stripped, so a test cannot look the symbol up), and "ok\n" after joining both. A trace shows
 * three threads; at work()'s first instruction each thread's first-argument register holds its
 * own seed.
 * (tests_manual/thread_test.c loops forever, so it cannot be traced to completion.)
 *
 * Built by build.sh (zig cc, static musl) into tests/fixtures/bin/<arch>/threads.
 */
#include <pthread.h>
#include <unistd.h>

static volatile long sink[3];

__attribute__((noinline)) long work(long seed) {
  long acc = seed;
  for (int i = 0; i < 200; i++) {
    acc = acc * 31 + i;
  }
  return acc;
}

static void put_hex(const char *label, unsigned long v) {
  char buf[40];
  int n = 0;
  while (*label) {
    buf[n++] = *label++;
  }
  char digits[16];
  int d = 0;
  do {
    digits[d++] = "0123456789abcdef"[v & 0xf];
    v >>= 4;
  } while (v);
  while (d) {
    buf[n++] = digits[--d];
  }
  buf[n++] = '\n';
  write(1, buf, n);
}

static void *run(void *arg) {
  long id = (long)arg;
  sink[id] = work(0x1000 * (id + 1));
  return 0;
}

int main(void) {
  put_hex("work ", (unsigned long)work);
  pthread_t t[2];
  for (long i = 0; i < 2; i++) {
    if (pthread_create(&t[i], 0, run, (void *)(i + 1)) != 0) {
      return 1;
    }
  }
  run((void *)0);
  for (int i = 0; i < 2; i++) {
    pthread_join(t[i], 0);
  }
  write(1, "ok\n", 3);
  return 0;
}
