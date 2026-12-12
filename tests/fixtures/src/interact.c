/*
 * interact.c -- an interactive fixture for the run manager and the socat server (Task 22), used
 * again by the WebSocket (Task 20) and interactive-test (Tasks 29, 31) work.
 *
 * Loop: print "name? ", read a line, print "hello, <name>"; print "number? ", read a line, and
 * print "secret: qira-42" if the number is 42, else "wrong". It stops at "quit" or EOF and prints
 * "bye". Input is read one byte at a time with read(2) and output written with write(2): nothing is
 * buffered, so it behaves the same on a terminal, a pipe and a socket, and each typed byte shows up
 * in a `read` syscall of the trace.
 *
 * check() holds the one comparison against 42 (`cmp <reg>, 0x2a` on x86_64): a fork at that
 * instruction's clnum with the register set to 42 takes the other branch.
 *
 * Built by build.sh (zig cc, static musl) into tests/fixtures/bin/<arch>/interact.
 */
#include <unistd.h>

static void put(const char *s) {
  const char *e = s;
  while (*e) {
    e++;
  }
  write(1, s, (size_t)(e - s));
}

/* read one line (without the newline) into buf; returns its length, or -1 at EOF with no input */
static int get_line(char *buf, int size) {
  int n = 0;
  char c;
  for (;;) {
    if (read(0, &c, 1) != 1) {
      return n > 0 ? n : -1;
    }
    if (c == '\n') {
      break;
    }
    if (c != '\r' && n < size - 1) {
      buf[n++] = c;
    }
  }
  buf[n] = '\0';
  return n;
}

static int is_quit(const char *s) {
  return s[0] == 'q' && s[1] == 'u' && s[2] == 'i' && s[3] == 't' && s[4] == '\0';
}

__attribute__((noinline)) static int check(int n) {
  return n == 42;
}

int main(void) {
  char line[64];
  for (;;) {
    put("name? ");
    int len = get_line(line, sizeof(line));
    if (len < 0 || is_quit(line)) {
      break;
    }
    put("hello, ");
    put(line);
    put("\n");

    put("number? ");
    len = get_line(line, sizeof(line));
    if (len < 0 || is_quit(line)) {
      break;
    }
    int n = 0;
    for (char *p = line; *p >= '0' && *p <= '9'; p++) {
      n = n * 10 + (*p - '0');
    }
    if (check(n)) {
      put("secret: qira-42\n");
    } else {
      put("wrong\n");
    }
  }
  put("bye\n");
  return 0;
}
