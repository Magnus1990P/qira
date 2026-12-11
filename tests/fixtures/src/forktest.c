/*
 * forktest.c -- fixture for fork/replay (Task 15).
 *
 * Reads one byte from stdin with read(2), then two with fread() (musl's stdio fills the caller's
 * buffer and its FILE buffer with one readv(2) of two iovecs); a fork-at-clnum child gets all three
 * from the parent's recorded syscalls, not from its own stdin. Then it forks: each process writes
 * the three bytes plus 'P' (parent) or 'C' (child), the parent waits, and the child exits with 3. Under the plugin the guest fork gives
 * the child its own trace. aarch64 has no fork syscall, so there musl forks with clone(SIGCHLD).
 *
 * Built by build.sh (zig cc, static musl) into tests/fixtures/bin/<arch>/forktest.
 */
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

int main(void) {
  char c = '?';
  if (read(0, &c, 1) != 1) {
    c = '-';
  }
  char d[2] = {'-', '-'};
  fread(d, 1, 2, stdin);
  pid_t pid = fork();
  char out[4] = {c, d[0], d[1], pid == 0 ? 'C' : 'P'};
  write(1, out, 4);
  if (pid > 0) {
    waitpid(pid, 0, 0);
  }
  return pid == 0 ? 3 : 0;
}
