/*
 * libqira.so -- QIRA tracer as a QEMU TCG plugin (Tasks 5, 11, 11b, 12, 15, 16).
 *
 * Loads into unmodified upstream QEMU user-mode (`qemu-<arch> -plugin`), pinned to
 * QEMU 11.1.x / plugin API 7 (docs/tracer-assessment.md). Writes QIRA's legacy trace
 * format so the existing middleware and web UI work unchanged:
 *
 *   <dir>/<run>               24-byte change log  (middleware/qira_log.py, qiradb)
 *   <dir>/<id>_strace         "<clnum> <pid> name(args) = ret"  (resolved syscall names)
 *   <dir>/<id>_syscalls.jsonl one JSON object per syscall {clnum,pid,nr,name,args,ret}
 *                             (exit/exit_group never return: written at entry, ret null)
 *   <dir>/<id>_base           "<start>-<end> <file_offset_hex> <host_path>"  (main + libs + env)
 *   <dir>/<id>_asm            "<pc_hex>:  <disassembly>"   (per-run, populated when QEMU disassembles)
 *   <dir>/<id>_replay         every syscall's result + the bytes the kernel wrote, in the 24-byte
 *                             change format (an `s` record, then its `S` chunks); read by a fork
 *                             child to replay this run (Task 15)
 *   <dir>/<id>_tidmap         thread switches: (u32 start_clnum, u32 tid) pairs, sorted (Task 16)
 *   <dir>/<id>_threads.jsonl  thread lifecycle: spawn / fork / exit events (Task 16)
 *
 * Threads (Task 16). QEMU linux-user runs every guest thread on its own vCPU, in parallel. The
 * per-thread state (previous register values, the syscall in flight, the clnum of the instruction
 * the thread is running) lives in a per-vCPU scoreboard; one lock (g_lock) serializes every
 * callback that writes records, and clnum is handed out under it, so the clnums of I records are
 * strictly increasing in the log. Every record carries the clnum of its own thread's instruction:
 * after a thread switch, the register writes of a thread's previous instruction are written with
 * that (earlier) clnum, so a log of a multithreaded program has records out of clnum order
 * (qiradb indexes them by clnum). The guest tid of a vCPU is gettid() on its thread (QEMU
 * linux-user passes host tids through).
 *
 * Fork/replay (Task 15). Plugin args `parent=<id>,start_clnum=<N>` (plus `run=<child id>`) make
 * this run a fork of trace <id> at clnum N: QEMU re-runs the binary from the start (the backend
 * runs both runs with host ASLR off and the same -seed, so the address layout is the same), and
 * until clnum N the syscall filter hands back the parent's recorded results and kernel-written
 * buffers instead of doing the I/O again (memory/fd/signal syscalls still run for real, see
 * replay_must_execute). Before instruction N runs, the edits in `<dir>/<run>_mods` are written
 * into the registers and memory, and the run continues live. A guest fork()/vfork()/clone()
 * without CLONE_VM gives the child process its own trace: it copies the parent's files so far
 * into the next free id and continues there (header parent_id = the parent's id).
 *
 * Multi-architecture (Task 12): i386, x86_64, arm, aarch64, mips/mipsel, ppc, riscv64. The
 * register layout is data-driven -- the plugin picks a struct qira_arch_layout by the live
 * target_name (arch_layout.h, generated from src/qira/core/arch.py) and maps gdb register names
 * to QIRA slots, instead of the old hardcoded x86_64 table. Syscall numbers are resolved to
 * names, and the "special" syscalls are found by name, from the per-arch tables in syscalls.h.
 *
 * Records I (instruction start), L/S (memory load/store with values) and W (register writes, by
 * diffing the register file at instruction boundaries). No R records: the plugin API cannot
 * observe register reads, so qira.core derives them from capstone after the run
 * (src/qira/core/regaccess.py; capstone's regs_access covers x86/arm/aarch64 only). The mips
 * QEMU targets expose no registers through the plugin API, so only I/L/S and the pc are
 * recorded there.
 *
 * Build: meson setup build && meson compile -C build  (needs glib-2.0 and qemu-plugin.h; the
 * devenv shell provides both, QEMU_PLUGIN_INCLUDE points at the header).
 */
#include <errno.h>
#include <fcntl.h>
#include <glib.h>
#include <inttypes.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdio_ext.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <qemu-plugin.h>

#include "arch_layout.h"
#include "syscalls.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

#if QEMU_PLUGIN_VERSION != 7
#warning "built against a plugin API other than 7 (QEMU 11.1.x); check callback signatures"
#endif

/* --- QIRA log format (middleware/qira_log.py, qiradb Trace.h) --- */
struct change {
    uint64_t address;
    uint64_t data;
    uint32_t clnum;
    uint32_t flags;
};
struct logstate {               /* record 0 of the log */
    uint32_t change_count;
    uint32_t changelist_number;
    uint32_t is_filtered;
    uint32_t first_changelist_number;
    int32_t  parent_id;
    int32_t  this_pid;
};
#define IS_VALID   0x80000000u
#define IS_WRITE   0x40000000u
#define IS_MEM     0x20000000u
#define IS_START   0x10000000u
#define IS_SYSCALL 0x08000000u

#define MAX_SLOTS  256          /* widest layout (ppc) is 78 slots */

/* --- active architecture (chosen by target_name in qemu_plugin_install) --- */
static const struct qira_arch_layout *g_arch;
static const struct qira_syscall_table *g_sctab;
static int      g_regsize;      /* g_arch->regsize, cached */
static int      g_be;           /* big-endian guest */

/* --- state --- */
static int   pid;
static char  g_dir[PATH_MAX];
static int   g_id;
static int   trace_libs;
static uint64_t gate;           /* if set, do not trace until this pc is hit */
static int   gate_open = 1;

static uint64_t text_lo, text_hi;   /* main binary text, for filtering */
static uint32_t clnum;              /* last clnum handed out; 0 = start-up, first insn is 1 */
static uint32_t count;              /* change records written (header excluded) */
static uint32_t replay_count;       /* records written to <id>_replay (header excluded) */
static FILE *replayf;               /* <id>_replay */
static uint32_t rec_clnum;          /* clnum stamped on records: the current thread's (g_lock) */
static int32_t  cur_tid;            /* tid of the thread whose syscall is being written (g_lock) */

/* lineage, written to the log header at exit */
static int32_t  parent_id = -1;     /* trace this one was forked from (-1: none) */
static uint32_t first_clnum;        /* clnum the fork started at (0: not a fork) */

/* fork-at-clnum replay (child mode, Task 15) */
static uint32_t start_clnum;        /* 0: not a fork-at-clnum child */
static int      replaying;          /* still before start_clnum and in step with the parent */
static struct change *prec;         /* the parent's <id>_replay, header skipped */
static size_t   prec_n, prec_pos;
static struct change *mods;         /* <run>_mods: register/memory edits applied at start_clnum */
static size_t   mods_n;
static int      mods_applied;

/* registers of interest: plugin handle -> QIRA slot index (the handles are the same on every
 * vCPU) */
static struct { struct qemu_plugin_register *h; int idx; } regs[MAX_SLOTS];
static int   n_regs;
static GByteArray *reg_buf;            /* scratch for read_register (used under g_lock) */

/* --- threads (Task 16) --- */
static FILE *tidmapf;                  /* <id>_tidmap */
static FILE *threadsf;                 /* <id>_threads.jsonl */

/* every file of a trace, with its suffix: flushed before a guest fork and copied by the child */
static FILE *logf, *stracef, *syscallsf, *asmf, *basef;
static FILE **const TRACE_FILES[] = {
    &logf, &stracef, &syscallsf, &basef, &asmf, &replayf, &tidmapf, &threadsf,
};
static const char *const TRACE_SUFFIX[] = {
    "", "_strace", "_syscalls.jsonl", "_base", "_asm", "_replay", "_tidmap", "_threads.jsonl",
};
static const char *const TRACE_REOPEN[] = { "r+b", "a", "a", "a", "a", "r+b", "ab", "a" };
#define N_TRACE_FILES G_N_ELEMENTS(TRACE_FILES)
#define F_LOG    0                     /* indices into TRACE_FILES */
#define F_REPLAY 5
G_STATIC_ASSERT(G_N_ELEMENTS(TRACE_SUFFIX) == 8 && G_N_ELEMENTS(TRACE_REOPEN) == 8);

/* per-thread state, one entry per vCPU (= guest thread). Entries may move when the scoreboard
 * grows (a new thread, with every vCPU stopped), so look them up again in every callback. */
struct vcpu_state {
    uint64_t prev_reg[MAX_SLOTS];      /* last seen value per slot index */
    int      regs_inited;
    int      started;                  /* has run a traced instruction */
    uint32_t cur_clnum;                /* clnum of the instruction this thread is running */
    int32_t  tid;                      /* 0 until the thread's first callback */
    int64_t  sc_num, sc_a[6];          /* the syscall in flight (entry -> ret) */
    int      sc_filtered;              /* ... was answered by the replay filter */
    int      sc_check_ret;             /* ... ran for real during a replay: compare ret */
    int64_t  sc_expect_ret;
    long     fork_pos[8];              /* file sizes at a fork-like syscall (N_TRACE_FILES) */
};
static struct qemu_plugin_scoreboard *g_vcpus;
static GMutex   g_lock;                /* serializes every callback that writes records */
static int32_t  last_tid;              /* thread of the last I record (0: none yet) */
static GHashTable *live_tids;          /* tid -> 1, threads spawned and not exited */
static GHashTable *pending_spawn;      /* tid -> struct spawn, until both halves are known */

struct spawn {
    int have_parent, have_child;
    int32_t parent_tid;
    uint32_t clnum;                    /* the parent's clnum at the clone return */
    uint64_t pc;                       /* the new thread's first traced instruction */
    uint32_t first_clnum;
};

static struct vcpu_state *vstate(unsigned int vcpu)
{
    return qemu_plugin_scoreboard_find(g_vcpus, vcpu);
}

static void ensure_tid(struct vcpu_state *vs)
{
    if (!vs->tid) {
        vs->tid = (int32_t)syscall(SYS_gettid);
    }
}

/* asm dedup: emit each pc's disassembly once */
static GHashTable *asm_seen;

/* strace fd -> path, for the middleware's mmap handling */
static GHashTable *fd_path;
/* the syscall being processed by the current callback (copied from its vCPU's state, under
 * g_lock): the helpers below read these */
static int64_t sc_num, sc_a[6];

static struct qemu_plugin_register *sp_h;  /* stack-pointer handle, for the initial-stack dump */
static int   env_dumped;

/* resolved syscall numbers for the special calls (by name; -1 if the arch lacks one) */
static int64_t sc_read = -1, sc_pread64 = -1, sc_recvfrom = -1, sc_getdents64 = -1,
               sc_getrandom = -1, sc_uname = -1, sc_statx = -1,
               sc_open = -1, sc_openat = -1, sc_mmap = -1, sc_mmap2 = -1,
               sc_stat = -1, sc_lstat = -1, sc_fstat = -1, sc_newfstatat = -1,
               sc_fork = -1, sc_vfork = -1, sc_clone = -1, sc_clone3 = -1,
               sc_readv = -1, sc_preadv = -1, sc_exit = -1, sc_exit_group = -1,
               sc_readlink = -1, sc_readlinkat = -1, sc_getcwd = -1, sc_clock_gettime = -1,
               sc_clock_gettime64 = -1, sc_gettimeofday = -1, sc_time = -1, sc_wait4 = -1,
               sc_close = -1;

/* syscalls a replaying fork child runs for real instead of taking the parent's result: they
 * change state inside the QEMU process (memory map, fds, signal handlers, TLS) that the rest of
 * the run depends on, and they are deterministic under the same layout. Everything else with a
 * known name is answered from the parent's record (I/O, time, pids, randomness). Unknown numbers
 * (arch-private calls such as ARM set_tls) also run for real. */
static const char *const REPLAY_EXECUTE[] = {
    "brk", "mmap", "mmap2", "munmap", "mprotect", "mremap", "madvise",
    "arch_prctl", "set_thread_area", "set_robust_list", "rseq",
    "rt_sigaction", "rt_sigprocmask", "sigaction", "sigprocmask", "sigaltstack",
    "prlimit64", "getrlimit", "ugetrlimit", "setrlimit",
    "open", "openat", "close", "close_range", "dup", "dup2", "dup3", "fcntl", "fcntl64",
    "lseek", "_llseek", "pipe", "pipe2",
    "execve", "execveat", "exit", "exit_group",
};
static GHashTable *replay_exec_set;     /* numbers of REPLAY_EXECUTE for the active arch */

#define CLONE_VM    0x00000100
#define CLONE_VFORK 0x00004000

#define SIZEOF_UTSNAME 390      /* struct utsname: 6 * 65, identical on every Linux arch */
#define SIZEOF_STATX   256      /* struct statx is a fixed 256 bytes on every arch */
#define SIZEOF_STAT_X86_64 144  /* struct stat on x86_64 (other arches: see record_kernel_writes) */
#define KWRITE_CAP (1u << 20)   /* safety cap on a single kernel-written buffer */

static void write_base(const char *dir, int id);
static void track_mmap(int64_t ret);
static void write_syscall_json(int64_t num, int64_t ret, int has_ret);

static void emit(uint64_t addr, uint64_t data, uint32_t flags)
{
    struct change c = { addr, data, rec_clnum, flags };
    fwrite(&c, sizeof(c), 1, logf);
    count++;
}

/* append one record to <id>_replay */
static void emit_replay(uint64_t addr, uint64_t data, uint32_t flags)
{
    if (!replayf) {
        return;
    }
    struct change c = { addr, data, rec_clnum, flags };
    fwrite(&c, sizeof(c), 1, replayf);
    replay_count++;
}

/* interpret the first `len` bytes of a register buffer as an integer in the guest's byte order */
static uint64_t value_from_bytes(const uint8_t *p, guint len, int big_endian)
{
    if (len > 8) {
        len = 8;        /* wide vector/fp regs are not tracked; take the low 8 bytes */
    }
    uint64_t v = 0;
    if (big_endian) {
        for (guint i = 0; i < len; i++) {
            v = (v << 8) | p[i];
        }
    } else {
        for (guint i = 0; i < len; i++) {
            v |= (uint64_t)p[i] << (8 * i);
        }
    }
    return v;
}

/* append one module mapping: "<start>-<end> <file_offset> <path>" (load_base_memory) */
static void base_line(uint64_t start, uint64_t end, uint64_t offset, const char *path)
{
    if (basef && path && end > start) {
        fprintf(basef, "%" PRIx64 "-%" PRIx64 " %" PRIx64 " %s\n", start, end, offset, path);
    }
}

/* dump the initial stack region (argc/argv/envp/auxv) to <id>_env and map it, once, at the
 * first traced instruction (sp still points at the entry stack). Skipped when the sp register is
 * not readable through the plugin API (mips). */
static void dump_env(void)
{
    if (env_dumped || !sp_h) {
        return;
    }
    env_dumped = 1;

    GByteArray *rb = g_byte_array_new();
    if (!qemu_plugin_read_register(sp_h, rb) || rb->len < (guint)g_regsize) {
        g_byte_array_free(rb, TRUE);
        return;
    }
    uint64_t sp = value_from_bytes(rb->data, rb->len, g_be);
    g_byte_array_free(rb, TRUE);

    uint64_t top = (sp + 0xfffULL) & ~0xfffULL;   /* up to the top of the stack page */
    if (top <= sp) {
        return;
    }
    GByteArray *mem = g_byte_array_new();
    if (qemu_plugin_read_memory_vaddr(sp, mem, top - sp) && mem->len > 0) {
        char fn[PATH_MAX];
        snprintf(fn, sizeof(fn), "%s/%d_env", g_dir, g_id);
        FILE *ef = fopen(fn, "wb");
        if (ef) {
            fwrite(mem->data, 1, mem->len, ef);
            fclose(ef);
            base_line(sp, sp + mem->len, 0, fn);
        }
    }
    g_byte_array_free(mem, TRUE);
}

static int in_text(uint64_t pc)
{
    return pc >= text_lo && pc < text_hi;
}

/* read the tracked registers (not the pc), emit W for any that changed. Called at the start of
 * an instruction, so the writes are those of the instruction that just finished and are
 * attributed to the current (previous) clnum. The pc is handled separately in insn_exec: it is
 * the program counter, so at clnum N it is pc[N] (the current instruction), not a diffed write. */
static void diff_registers(struct vcpu_state *vs)
{
    for (int i = 0; i < n_regs; i++) {
        g_byte_array_set_size(reg_buf, 0);
        if (!qemu_plugin_read_register(regs[i].h, reg_buf) || reg_buf->len == 0) {
            continue;
        }
        uint64_t v = value_from_bytes(reg_buf->data, reg_buf->len, g_be);
        int idx = regs[i].idx;
        if (!vs->regs_inited || v != vs->prev_reg[idx]) {
            emit((uint64_t)idx * g_regsize, v, IS_VALID | IS_WRITE | (g_regsize * 8));
            vs->prev_reg[idx] = v;
        }
    }
    vs->regs_inited = 1;
}

/* the low `len` bytes of `v` in the guest's byte order */
static GByteArray *bytes_of(uint64_t v, guint len)
{
    GByteArray *b = g_byte_array_sized_new(len);
    for (guint k = 0; k < len; k++) {
        guint shift = g_be ? 8 * (len - 1 - k) : 8 * k;
        uint8_t byte = shift < 64 ? (uint8_t)(v >> shift) : 0;
        g_byte_array_append(b, &byte, 1);
    }
    return b;
}

/* Fork point reached (clnum start_clnum - 1 done, instruction start_clnum about to run): stop
 * replaying and write the user's edits from <run>_mods into the registers and memory. Register
 * edits show up as W records through the next diff_registers; memory edits are emitted here as
 * S records. Both land on clnum start_clnum - 1, where the legacy tracer put them too. A pc edit
 * redirects execution with qemu_plugin_set_pc, which does not return. */
static void apply_mods(void)     /* called with g_lock held; releases it for a pc edit */
{
    mods_applied = 1;
    replaying = 0;
    int set_pc = 0;
    uint64_t new_pc = 0;
    for (size_t i = 0; i < mods_n; i++) {
        const struct change *m = &mods[i];
        guint bytes = (m->flags & 0xff) / 8;
        if (bytes == 0 || bytes > 8) {
            bytes = (guint)g_regsize;
        }
        if (m->flags & IS_MEM) {
            GByteArray *b = bytes_of(m->data, bytes);
            if (qemu_plugin_write_memory_vaddr(m->address, b)) {
                emit(m->address, m->data, IS_VALID | IS_WRITE | IS_MEM | (bytes * 8));
            } else {
                fprintf(stderr, "libqira: mods: cannot write memory at 0x%" PRIx64 "\n",
                        m->address);
            }
            g_byte_array_free(b, TRUE);
            continue;
        }
        int idx = (int)(m->address / (uint64_t)g_regsize);
        if (idx == g_arch->pc_index) {
            set_pc = 1;
            new_pc = m->data;
            continue;
        }
        int done = 0;
        for (int j = 0; j < n_regs; j++) {
            if (regs[j].idx != idx) {
                continue;
            }
            g_byte_array_set_size(reg_buf, 0);
            if (qemu_plugin_read_register(regs[j].h, reg_buf) && reg_buf->len > 0) {
                GByteArray *b = bytes_of(m->data, reg_buf->len);
                done = qemu_plugin_write_register(regs[j].h, b);
                g_byte_array_free(b, TRUE);
            }
            break;
        }
        if (!done) {
            fprintf(stderr, "libqira: mods: register slot %d is not writable\n", idx);
        }
    }
    if (set_pc) {
        fflush(logf);
        g_mutex_unlock(&g_lock);
        qemu_plugin_set_pc(new_pc);     /* does not return */
    }
}

struct insn_info { uint64_t pc; uint32_t size; };

/* one line of <id>_threads.jsonl */
static void thread_event(const char *event, int32_t tid, int32_t parent_tid, uint32_t at,
                         int has_pc, uint64_t pc, uint32_t first)
{
    if (!threadsf) {
        return;
    }
    fprintf(threadsf, "{\"event\":\"%s\",\"tid\":%d,\"clnum\":%u", event, tid, at);
    if (parent_tid) {
        fprintf(threadsf, ",\"parent_tid\":%d", parent_tid);
    }
    if (has_pc) {
        fprintf(threadsf, ",\"pc\":%" PRIu64 ",\"first_clnum\":%u", pc, first);
    }
    fprintf(threadsf, "}\n");
}

/* a spawn is known in two halves: the parent's clone() return (parent tid, clnum) and the new
 * thread's first traced instruction (pc, its first clnum); either can come first. The line is
 * written once both are in (or at exit, with what is known). */
static void spawn_note(int32_t tid, const struct spawn *half)
{
    struct spawn *sp = g_hash_table_lookup(pending_spawn, GINT_TO_POINTER(tid));
    if (!sp) {
        sp = g_new0(struct spawn, 1);
        g_hash_table_insert(pending_spawn, GINT_TO_POINTER(tid), sp);
    }
    if (half->have_parent) {
        sp->have_parent = 1;
        sp->parent_tid = half->parent_tid;
        sp->clnum = half->clnum;
    }
    if (half->have_child) {
        sp->have_child = 1;
        sp->pc = half->pc;
        sp->first_clnum = half->first_clnum;
    }
    if (sp->have_parent && sp->have_child) {
        thread_event("spawn", tid, sp->parent_tid, sp->clnum, 1, sp->pc, sp->first_clnum);
        g_hash_table_remove(pending_spawn, GINT_TO_POINTER(tid));
    }
}

static void insn_exec(unsigned int vcpu, void *udata)
{
    struct insn_info *ii = udata;
    uint64_t pc = ii->pc;

    g_mutex_lock(&g_lock);
    if (gate && gate_open == 0) {
        if (pc != gate) {
            g_mutex_unlock(&g_lock);
            return;
        }
        gate_open = 1;          /* reached the gate; start tracing here */
    }
    struct vcpu_state *vs = vstate(vcpu);
    ensure_tid(vs);
    rec_clnum = vs->cur_clnum;

    if (!env_dumped) {
        dump_env();             /* sp still points at the entry stack here */
    }

    if (start_clnum && !mods_applied && clnum + 1 >= start_clnum) {
        apply_mods();           /* instruction start_clnum is next: the fork point */
    }

    if (!vs->regs_inited && clnum > 0) {
        /* a thread spawned during the run: its initial registers belong to its own first
         * instruction, not to the clnum another thread ran last. They are written just before
         * its I record, so the R records derived later read them. */
        rec_clnum = clnum + 1;
    }
    /* register writes of this thread's previous instruction become visible now; they belong to
     * that instruction's clnum (rec_clnum), which is earlier than clnum after a thread switch */
    diff_registers(vs);
    clnum++;
    vs->cur_clnum = rec_clnum = clnum;
    if (vs->tid != last_tid) {
        /* a thread switch: the first thread covers the start-up records at clnum 0 too */
        uint32_t rec[2] = { last_tid ? clnum : 0, (uint32_t)vs->tid };
        fwrite(rec, sizeof(rec), 1, tidmapf);
        last_tid = vs->tid;
    }
    if (!vs->started) {
        vs->started = 1;
        g_hash_table_add(live_tids, GINT_TO_POINTER(vs->tid));
        if (clnum == 1) {
            thread_event("spawn", vs->tid, 0, 0, 1, pc, clnum);    /* the main thread */
        } else {
            struct spawn half = { .have_child = 1, .pc = pc, .first_clnum = clnum };
            spawn_note(vs->tid, &half);
        }
    }
    emit(pc, ii->size, IS_VALID | IS_START);
    /* pc at clnum N is pc[N], the instruction being executed; written every instruction so
     * fetch_registers(N) reports the current pc (what a debugger shows). */
    emit((uint64_t)g_arch->pc_index * g_regsize, pc, IS_VALID | IS_WRITE | (g_regsize * 8));
    g_mutex_unlock(&g_lock);
}

static void mem_cb(unsigned int vcpu, qemu_plugin_meminfo_t info,
                   uint64_t vaddr, void *udata)
{
    (void)udata;
    if (gate && !gate_open) {
        return;
    }
    unsigned bytes = 1u << qemu_plugin_mem_size_shift(info);
    qemu_plugin_mem_value v = qemu_plugin_mem_get_value(info);
    uint64_t data = 0;
    switch (v.type) {
    case QEMU_PLUGIN_MEM_VALUE_U8:   data = v.data.u8;  break;
    case QEMU_PLUGIN_MEM_VALUE_U16:  data = v.data.u16; break;
    case QEMU_PLUGIN_MEM_VALUE_U32:  data = v.data.u32; break;
    case QEMU_PLUGIN_MEM_VALUE_U64:  data = v.data.u64; break;
    case QEMU_PLUGIN_MEM_VALUE_U128: data = v.data.u128.low; break; /* low half */
    }
    uint32_t flags = IS_VALID | IS_MEM | (bytes * 8);
    if (qemu_plugin_mem_is_store(info)) {
        flags |= IS_WRITE;
    }
    g_mutex_lock(&g_lock);
    rec_clnum = vstate(vcpu)->cur_clnum;    /* the access belongs to this thread's instruction */
    emit(vaddr, data, flags);
    g_mutex_unlock(&g_lock);
}

static void write_asm(struct qemu_plugin_insn *insn, uint64_t pc)
{
    if (g_hash_table_contains(asm_seen, GUINT_TO_POINTER(pc))) {
        return;
    }
    g_hash_table_add(asm_seen, GUINT_TO_POINTER(pc));
    char *d = qemu_plugin_insn_disas(insn);
    /* "<pc>:  <insn>" -- read_asm_file splits on ':' and takes the text after it.
     * Skip when QEMU has no disassembler (nixpkgs qemu-user is built without capstone, so
     * insn_disas is empty); core/regaccess disassembles from the _base bytes instead. */
    if (d && d[0]) {
        fprintf(asmf, "%" PRIx64 ":  %s\n", pc, d);
    }
    g_free(d);
}

static void tb_trans(struct qemu_plugin_tb *tb, void *udata)
{
    (void)udata;
    g_mutex_lock(&g_lock);      /* asm_seen, asmf and the first write_base */
    if (text_hi == 0) {
        /* the guest binary is loaded after qemu_plugin_install, so query here */
        text_lo = qemu_plugin_start_code();
        text_hi = qemu_plugin_end_code();
        write_base(g_dir, g_id);
    }
    size_t n = qemu_plugin_tb_n_insns(tb);
    for (size_t i = 0; i < n; i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint64_t pc = qemu_plugin_insn_vaddr(insn);

        /* stores/loads from all code are recorded at the current clnum */
        qemu_plugin_register_vcpu_mem_cb(insn, mem_cb, QEMU_PLUGIN_CB_NO_REGS,
                                         QEMU_PLUGIN_MEM_RW, NULL);

        if (!trace_libs && !in_text(pc)) {
            continue;   /* libraries/loader get no clnum, as in the legacy tracer */
        }
        write_asm(insn, pc);
        struct insn_info *ii = g_new(struct insn_info, 1);
        ii->pc = pc;
        ii->size = (uint32_t)qemu_plugin_insn_size(insn);
        /* a fork child writes registers (and maybe the pc) at the fork point */
        qemu_plugin_register_vcpu_insn_exec_cb(
            insn, insn_exec, start_clnum ? QEMU_PLUGIN_CB_RW_REGS_PC : QEMU_PLUGIN_CB_R_REGS, ii);
    }
    g_mutex_unlock(&g_lock);
}

/* ---- strace ---- */
static void strace_line(const char *text, int64_t ret)
{
    /* "<clnum> <pid> <text> = <ret>" */
    fprintf(stracef, "%u %d %s = %ld\n", rec_clnum, pid, text, (long)ret);
    fflush(stracef);
}

static const char *syscall_name(int64_t num)
{
    if (g_sctab && num >= 0 && num <= g_sctab->max) {
        return g_sctab->names[num];
    }
    return NULL;
}

/* The guest buffers a syscall that returned `ret` wrote, from its arguments (sc_a), in the order
 * the kernel filled them. The return-length cases (read, getrandom, readv, ...) and uname/statx
 * are arch-independent; time structs are sized from the register width (time64 calls: 16 bytes);
 * struct stat is x86_64-only, where its size is known (other arches use statx under musl). Used
 * both to record the bytes (record_kernel_writes) and to put the parent's bytes back during a
 * replay (vcpu_syscall_filter). Returns the number of regions. */
struct kw_region { uint64_t addr, len; };
#define KW_MAX_REGIONS 64

static uint64_t guest_word(uint64_t addr, int size)
{
    GByteArray *b = g_byte_array_new();
    uint64_t v = 0;
    if (qemu_plugin_read_memory_vaddr(addr, b, (size_t)size) && b->len == (guint)size) {
        v = value_from_bytes(b->data, b->len, g_be);
    }
    g_byte_array_free(b, TRUE);
    return v;
}

static int kernel_write_regions(int64_t num, int64_t ret, struct kw_region *r)
{
    uint64_t addr = 0, len = 0;
    if (num == sc_read || num == sc_pread64 || num == sc_recvfrom || num == sc_getdents64 ||
        num == sc_readlink || num == sc_getcwd) {
        if (ret > 0) { addr = sc_a[1]; len = (uint64_t)ret; }       /* buf = arg2, len = ret */
        if (num == sc_getcwd) { addr = sc_a[0]; }                     /* getcwd(buf, size) */
    } else if (num == sc_readlinkat) {
        if (ret > 0) { addr = sc_a[2]; len = (uint64_t)ret; }       /* buf = arg3 */
    } else if (num == sc_readv || num == sc_preadv) {
        /* struct iovec { void *base; size_t len; }[arg3] at arg2, filled in order up to ret */
        if (ret <= 0) {
            return 0;
        }
        uint64_t left = (uint64_t)ret;
        int n = 0;
        for (uint64_t i = 0; i < sc_a[2] && left > 0 && n < KW_MAX_REGIONS; i++) {
            uint64_t iov = sc_a[1] + i * 2 * (uint64_t)g_regsize;
            uint64_t base = guest_word(iov, g_regsize);
            uint64_t ilen = MIN(guest_word(iov + g_regsize, g_regsize), left);
            if (base && ilen) {
                r[n].addr = base;
                r[n].len = ilen;
                n++;
            }
            left -= ilen;
        }
        return n;
    } else if (num == sc_getrandom) {
        if (ret > 0) { addr = sc_a[0]; len = (uint64_t)ret; }       /* buf = arg1 */
    } else if (num == sc_uname) {
        if (ret == 0) { addr = sc_a[0]; len = SIZEOF_UTSNAME; }
    } else if (num == sc_statx) {
        if (ret == 0) { addr = sc_a[4]; len = SIZEOF_STATX; }       /* statxbuf = arg5 */
    } else if (num == sc_clock_gettime || num == sc_gettimeofday) {
        /* timespec/timeval: two longs; clock_gettime(clk, tp), gettimeofday(tv, tz) */
        if (ret == 0) { addr = num == sc_gettimeofday ? sc_a[0] : sc_a[1]; len = 2 * g_regsize; }
    } else if (num == sc_clock_gettime64) {
        if (ret == 0) { addr = sc_a[1]; len = 16; }                   /* struct __kernel_timespec */
    } else if (num == sc_time) {
        if (ret >= 0) { addr = sc_a[0]; len = (uint64_t)g_regsize; } /* time(tloc), tloc may be 0 */
    } else if (num == sc_wait4) {
        if (ret > 0) { addr = sc_a[1]; len = 4; }                     /* int *wstatus, may be 0 */
    } else if (g_strcmp0(g_arch->target_name, "x86_64") == 0 && ret == 0) {
        if (num == sc_stat || num == sc_lstat || num == sc_fstat) {
            addr = sc_a[1]; len = SIZEOF_STAT_X86_64;                 /* statbuf = arg2 */
        } else if (num == sc_newfstatat) {
            addr = sc_a[2]; len = SIZEOF_STAT_X86_64;                 /* statbuf = arg3 */
        }
    }
    if (addr == 0 || len == 0 || len > KWRITE_CAP) {
        return 0;
    }
    r[0].addr = addr;
    r[0].len = len;
    return 1;
}

/* for a syscall that just returned, record the bytes the kernel wrote into guest memory: one S
 * change per byte in the log (at the current clnum), and 8-byte chunks in <id>_replay */
static void record_kernel_writes(int64_t num, int64_t ret)
{
    struct kw_region r[KW_MAX_REGIONS];
    int n = kernel_write_regions(num, ret, r);
    for (int k = 0; k < n; k++) {
        GByteArray *b = g_byte_array_new();
        if (qemu_plugin_read_memory_vaddr(r[k].addr, b, r[k].len) && b->len > 0) {
            for (guint i = 0; i < b->len; i++) {
                emit(r[k].addr + i, b->data[i], IS_VALID | IS_WRITE | IS_MEM | 8);
            }
            for (guint i = 0; i < b->len; i += 8) {
                guint c = MIN(8u, b->len - i);
                uint64_t chunk = 0;
                for (guint j = 0; j < c; j++) {
                    chunk |= (uint64_t)b->data[i + j] << (8 * j);   /* memory order, LSB first */
                }
                emit_replay(r[k].addr + i, chunk, IS_VALID | IS_WRITE | IS_MEM | (c * 8));
            }
        }
        g_byte_array_free(b, TRUE);
    }
}

/* ---- fork/replay ---- */
static int is_fork_like(int64_t num)
{
    if (num < 0) {
        return 0;
    }
    if (num == sc_fork || num == sc_vfork) {
        return 1;
    }
    uint64_t flags = 0;
    if (num == sc_clone) {
        flags = sc_a[0];                    /* clone(flags, ...): flags is arg1 on every arch */
    } else if (num == sc_clone3) {
        GByteArray *b = g_byte_array_new();     /* clone3(struct clone_args *): flags first */
        if (qemu_plugin_read_memory_vaddr(sc_a[0], b, 8) && b->len == 8) {
            flags = value_from_bytes(b->data, 8, g_be);
        }
        g_byte_array_free(b, TRUE);
    } else {
        return 0;
    }
    /* QEMU runs vfork as a plain fork; a CLONE_VM clone without CLONE_VFORK is a thread */
    return !(flags & CLONE_VM) || (flags & CLONE_VFORK);
}

static int fd_is_regular_file(int fd)
{
    struct stat st;
    return fd >= 0 && fstat(fd, &st) == 0 && S_ISREG(st.st_mode);
}

/* does a replaying child run this syscall for real? (see REPLAY_EXECUTE) */
static int replay_must_execute(int64_t num)
{
    if (!syscall_name(num)) {
        return 1;
    }
    if (g_hash_table_contains(replay_exec_set, GINT_TO_POINTER((int)num))) {
        return 1;
    }
    /* reads of regular files the program opened itself (open/openat run for real, so fd_path
     * knows them) run for real, so the file offsets are right after the fork point. Inherited
     * fds (stdin, even when redirected from a file), pipes, sockets and ttys are replayed. */
    if (num == sc_read || num == sc_pread64 || num == sc_readv || num == sc_preadv) {
        int fd = (int)sc_a[0];
        return g_hash_table_contains(fd_path, GINT_TO_POINTER(fd)) && fd_is_regular_file(fd);
    }
    if (num == sc_clone || num == sc_clone3) {
        return !is_fork_like(num);          /* threads run for real (Task 16) */
    }
    return 0;
}

static void replay_stop(const char *why)
{
    if (replaying) {
        fprintf(stderr, "libqira: replay of trace %d stopped at clnum %u (fork point %u): %s\n",
                parent_id, rec_clnum, start_clnum, why);
    }
    replaying = 0;
}

static bool replay_answer(struct vcpu_state *vs, int64_t num, int64_t *sysret);

/* syscall filter: while replaying, answer the syscall from the parent's record */
static bool vcpu_syscall_filter(unsigned int vcpu, int64_t num,
                                uint64_t a1, uint64_t a2, uint64_t a3,
                                uint64_t a4, uint64_t a5, uint64_t a6,
                                uint64_t a7, uint64_t a8, int64_t *sysret, void *udata)
{
    (void)a7; (void)a8; (void)udata;
    g_mutex_lock(&g_lock);
    struct vcpu_state *vs = vstate(vcpu);
    ensure_tid(vs);
    rec_clnum = vs->cur_clnum;
    vs->sc_num = sc_num = num;
    sc_a[0] = a1; sc_a[1] = a2; sc_a[2] = a3;
    sc_a[3] = a4; sc_a[4] = a5; sc_a[5] = a6;
    memcpy(vs->sc_a, sc_a, sizeof(sc_a));
    vs->sc_filtered = 0;
    vs->sc_check_ret = 0;
    bool answered = replay_answer(vs, num, sysret);
    g_mutex_unlock(&g_lock);
    return answered;
}

/* the replay part of the filter (g_lock held): answer from the parent's record, or not */
static bool replay_answer(struct vcpu_state *vs, int64_t num, int64_t *sysret)
{
    if (!replaying) {
        return false;
    }
    if (clnum >= start_clnum) {
        replay_stop("passed the fork point");
        return false;
    }
    while (prec_pos < prec_n && !(prec[prec_pos].flags & IS_SYSCALL)) {
        prec_pos++;
    }
    if (prec_pos >= prec_n) {
        replay_stop("the parent made no further syscalls");
        return false;
    }
    const struct change *s = &prec[prec_pos++];
    size_t k0 = prec_pos;                   /* its kernel-write chunks follow */
    while (prec_pos < prec_n && !(prec[prec_pos].flags & IS_SYSCALL)) {
        prec_pos++;
    }
    if ((int64_t)s->address != num) {
        char why[128];
        snprintf(why, sizeof(why), "syscall %" PRId64 " where the parent made %" PRId64,
                 num, (int64_t)s->address);
        replay_stop(why);
        return false;
    }
    int64_t pret = (int64_t)s->data;
    if (replay_must_execute(num)) {
        vs->sc_check_ret = 1;
        vs->sc_expect_ret = pret;
        return false;
    }
    /* the parent's bytes, as one stream in the order the kernel wrote them, into this run's
     * buffers (computed from this run's arguments, so a moved buffer still gets them) */
    struct kw_region r[KW_MAX_REGIONS];
    int nr = k0 < prec_pos ? kernel_write_regions(num, pret, r) : 0;
    GByteArray *stream = g_byte_array_new();
    for (size_t k = k0; k < prec_pos; k++) {
        guint c = MIN(8u, (prec[k].flags & 0xff) / 8);
        for (guint i = 0; i < c; i++) {
            uint8_t byte = (uint8_t)(prec[k].data >> (8 * i));
            g_byte_array_append(stream, &byte, 1);
        }
    }
    guint off = 0;
    for (int k = 0; k < nr && off < stream->len; k++) {
        guint c = (guint)MIN(r[k].len, (uint64_t)(stream->len - off));
        GByteArray *b = g_byte_array_sized_new(c);
        g_byte_array_append(b, stream->data + off, c);
        qemu_plugin_write_memory_vaddr(r[k].addr, b);
        g_byte_array_free(b, TRUE);
        off += c;
    }
    g_byte_array_free(stream, TRUE);
    *sysret = pret;
    vs->sc_filtered = 1;
    return true;
}

/* flush every trace file and note its size in the forking thread's state (g_lock held) */
static void flush_for_fork(struct vcpu_state *vs)
{
    for (size_t i = 0; i < N_TRACE_FILES; i++) {
        FILE *f = *TRACE_FILES[i];
        vs->fork_pos[i] = -1;
        if (f) {
            fflush(f);
            vs->fork_pos[i] = ftell(f);
        }
    }
}

/* copy the first `limit` bytes (all if < 0) of <dir>/<from><suffix> to <dir>/<to><suffix> and
 * open the copy with `mode`, positioned at its end */
static FILE *copy_open(int from, int to, const char *suffix, const char *mode, long limit)
{
    char src[PATH_MAX], dst[PATH_MAX];
    snprintf(src, sizeof(src), "%s/%d%s", g_dir, from, suffix);
    snprintf(dst, sizeof(dst), "%s/%d%s", g_dir, to, suffix);
    gchar *data = NULL;
    gsize n = 0;
    if (g_file_get_contents(src, &data, &n, NULL)) {
        if (limit >= 0 && (gsize)limit < n) {
            n = (gsize)limit;
        }
        g_file_set_contents(dst, data, (gssize)n, NULL);
        g_free(data);
    }
    FILE *f = fopen(dst, mode);
    if (f) {
        fseek(f, 0, SEEK_END);
    }
    return f;
}

/* In the child of a guest fork(): give this process its own trace (g_lock held). The parent's
 * files were flushed at the fork's entry and their sizes noted (fork_pos); copy exactly that
 * much into the next free id (created with O_EXCL, so concurrent forks cannot collide) and
 * continue there. The parent keeps appending to its files after the fork, and other threads may
 * have buffered records since the flush: the copy stops at the noted size, and the inherited
 * FILE buffers are discarded, not written into the parent's files. */
static void become_fork_child(struct vcpu_state *vs)
{
    int old = g_id, id = g_id;
    char fn[PATH_MAX];
    for (;;) {
        id++;
        snprintf(fn, sizeof(fn), "%s/%d", g_dir, id);
        int fd = open(fn, O_WRONLY | O_CREAT | O_EXCL, 0644);
        if (fd >= 0) {
            close(fd);
            break;
        }
        if (errno != EEXIST) {
            perror(fn);
            return;     /* keep writing the parent's files rather than lose the trace */
        }
    }
    for (size_t i = 0; i < N_TRACE_FILES; i++) {
        FILE **f = TRACE_FILES[i];
        if (*f) {
            __fpurge(*f);
            fclose(*f);
            *f = copy_open(old, id, TRACE_SUFFIX[i], TRACE_REOPEN[i], vs->fork_pos[i]);
        }
    }
    /* the record counts are those of the copied files (header record excluded) */
    if (vs->fork_pos[F_LOG] >= (long)sizeof(struct change)) {
        count = (uint32_t)(vs->fork_pos[F_LOG] / sizeof(struct change)) - 1;
    }
    if (vs->fork_pos[F_REPLAY] >= (long)sizeof(struct change)) {
        replay_count = (uint32_t)(vs->fork_pos[F_REPLAY] / sizeof(struct change)) - 1;
    }
    g_id = id;
    parent_id = old;
    first_clnum = vs->cur_clnum;
    pid = getpid();
    /* this process has one thread, and a new tid; the next instruction starts its run */
    int32_t old_tid = vs->tid;
    vs->tid = (int32_t)syscall(SYS_gettid);
    g_hash_table_remove_all(live_tids);
    g_hash_table_remove_all(pending_spawn);
    g_hash_table_add(live_tids, GINT_TO_POINTER(vs->tid));
    thread_event("fork", vs->tid, old_tid, vs->cur_clnum, 0, 0, 0);
}

/* load a file of 24-byte change records (header record skipped) */
static struct change *load_changes(const char *path, size_t *n)
{
    gchar *data = NULL;
    gsize len = 0;
    *n = 0;
    if (!g_file_get_contents(path, &data, &len, NULL)) {
        return NULL;
    }
    size_t total = len / sizeof(struct change);
    size_t valid = 0;
    struct change *all = (struct change *)data;
    for (size_t i = 1; i < total && (all[i].flags & IS_VALID); i++) {
        valid++;
    }
    struct change *out = g_new(struct change, valid ? valid : 1);
    memcpy(out, all + 1, valid * sizeof(struct change));
    g_free(data);
    *n = valid;
    return out;
}

static void vcpu_syscall(unsigned int vcpu, int64_t num,
                         uint64_t a1, uint64_t a2, uint64_t a3,
                         uint64_t a4, uint64_t a5, uint64_t a6,
                         uint64_t a7, uint64_t a8, void *udata)
{
    (void)a7; (void)a8; (void)udata;
    g_mutex_lock(&g_lock);
    struct vcpu_state *vs = vstate(vcpu);
    ensure_tid(vs);
    rec_clnum = vs->cur_clnum;
    cur_tid = vs->tid;
    vs->sc_num = sc_num = num;
    sc_a[0] = a1; sc_a[1] = a2; sc_a[2] = a3;
    sc_a[3] = a4; sc_a[4] = a5; sc_a[5] = a6;
    memcpy(vs->sc_a, sc_a, sizeof(sc_a));
    if (is_fork_like(num)) {
        flush_for_fork(vs);     /* the child copies the files up to here (become_fork_child) */
    }
    if (num == sc_exit || num == sc_exit_group) {
        /* these never return, so record them here (ret null / "?"); the files are closed by
         * at_exit (or, for a thread's exit, left open for the rest of the process) */
        write_syscall_json(num, 0, 0);
        fprintf(stracef, "%u %d %s(0x%lx) = ?\n", rec_clnum, pid, syscall_name(num),
                (unsigned long)sc_a[0]);
        fflush(stracef);
        if (num == sc_exit && g_hash_table_remove(live_tids, GINT_TO_POINTER(vs->tid))) {
            thread_event("exit", vs->tid, 0, rec_clnum, 0, 0, 0);     /* this thread only */
        }
    }
    g_mutex_unlock(&g_lock);
}

/* read a NUL-terminated guest string (for open/openat path arguments) */
static void guest_cstr(uint64_t gaddr, char *out, size_t max)
{
    GByteArray *b = g_byte_array_new();
    size_t i = 0;
    for (; i < max - 1; i++) {
        g_byte_array_set_size(b, 0);
        if (!qemu_plugin_read_memory_vaddr(gaddr + i, b, 1) || b->len < 1 || b->data[0] == 0) {
            break;
        }
        out[i] = (char)b->data[0];
    }
    out[i] = 0;
    g_byte_array_free(b, TRUE);
}

/* one JSON object per syscall: {clnum,pid,tid,nr,name,args[6],ret} */
static void write_syscall_json(int64_t num, int64_t ret, int has_ret)
{
    if (!syscallsf) {
        return;
    }
    const char *nm = syscall_name(num);
    fprintf(syscallsf, "{\"clnum\":%u,\"pid\":%d,\"tid\":%d,\"nr\":%ld,\"name\":",
            rec_clnum, pid, cur_tid, (long)num);
    if (nm) {
        fprintf(syscallsf, "\"%s\"", nm);
    } else {
        fprintf(syscallsf, "null");
    }
    fprintf(syscallsf, ",\"args\":[%lu,%lu,%lu,%lu,%lu,%lu],\"ret\":",
            (unsigned long)sc_a[0], (unsigned long)sc_a[1], (unsigned long)sc_a[2],
            (unsigned long)sc_a[3], (unsigned long)sc_a[4], (unsigned long)sc_a[5]);
    if (has_ret) {
        fprintf(syscallsf, "%ld}\n", (long)ret);
    } else {
        fprintf(syscallsf, "null}\n");     /* exit/exit_group: never returns */
    }
}

static void vcpu_syscall_ret(unsigned int vcpu, int64_t num, int64_t ret, void *udata)
{
    (void)udata;
    char buf[1100];

    g_mutex_lock(&g_lock);
    struct vcpu_state *vs = vstate(vcpu);
    ensure_tid(vs);
    rec_clnum = vs->cur_clnum;
    sc_num = vs->sc_num;
    memcpy(sc_a, vs->sc_a, sizeof(sc_a));
    int fork_like = is_fork_like(num);
    if (!vs->sc_filtered && ret == 0 && fork_like) {
        become_fork_child(vs);  /* this is the new process: switch to a trace of its own */
    }
    if (!fork_like && ret > 0 && (num == sc_clone || num == sc_clone3) && !vs->sc_filtered) {
        /* a new thread in this process (a replayed clone made none) */
        struct spawn half = { .have_parent = 1, .parent_tid = vs->tid, .clnum = rec_clnum };
        spawn_note((int32_t)ret, &half);
    }
    cur_tid = vs->tid;
    if (vs->sc_check_ret && ret != vs->sc_expect_ret) {
        fprintf(stderr, "libqira: replay: %s returned 0x%" PRIx64 " here, 0x%" PRIx64
                " in trace %d (clnum %u)\n", syscall_name(num) ? syscall_name(num) : "syscall",
                (uint64_t)ret, (uint64_t)vs->sc_expect_ret, parent_id, rec_clnum);
    }
    vs->sc_filtered = 0;
    vs->sc_check_ret = 0;

    write_syscall_json(num, ret, 1);
    if (num == sc_close && ret == 0) {
        g_hash_table_remove(fd_path, GINT_TO_POINTER((int)sc_a[0]));   /* the number is free again */
    }
    emit_replay((uint64_t)num, (uint64_t)ret, IS_VALID | IS_SYSCALL);
    record_kernel_writes(num, ret);

    if (num == sc_openat && (int64_t)ret >= 0) {
        char path[1024];
        guest_cstr(sc_a[1], path, sizeof(path));
        g_hash_table_insert(fd_path, GINT_TO_POINTER((int)ret), g_strdup(path));
        snprintf(buf, sizeof(buf), "openat(%ld,\"%s\",0x%lx)",
                 (long)(int64_t)sc_a[0], path, (unsigned long)sc_a[2]);
        strace_line(buf, ret);
    } else if (num == sc_open && (int64_t)ret >= 0) {
        char path[1024];
        guest_cstr(sc_a[0], path, sizeof(path));
        g_hash_table_insert(fd_path, GINT_TO_POINTER((int)ret), g_strdup(path));
        snprintf(buf, sizeof(buf), "open(\"%s\",0x%lx)", path, (unsigned long)sc_a[1]);
        strace_line(buf, ret);
    } else if (num == sc_mmap || num == sc_mmap2) {
        /* mmap(addr,size,prot,flags,fd,offset); mmap2's offset is in 4096-byte pages */
        snprintf(buf, sizeof(buf), "%s(0x%lx,0x%lx,0x%lx,0x%lx,%ld,0x%lx)",
                 num == sc_mmap2 ? "mmap2" : "mmap",
                 (unsigned long)sc_a[0], (unsigned long)sc_a[1], (unsigned long)sc_a[2],
                 (unsigned long)sc_a[3], (long)(int64_t)sc_a[4], (unsigned long)sc_a[5]);
        strace_line(buf, ret);
        track_mmap(ret);        /* file-backed mappings become <id>_base module lines */
    } else {
        const char *nm = syscall_name(num);
        if (nm) {
            snprintf(buf, sizeof(buf), "%s(0x%lx,0x%lx,0x%lx)", nm,
                     (unsigned long)sc_a[0], (unsigned long)sc_a[1],
                     (unsigned long)sc_a[2]);
        } else {
            snprintf(buf, sizeof(buf), "syscall_%ld(0x%lx,0x%lx,0x%lx)",
                     (long)num, (unsigned long)sc_a[0], (unsigned long)sc_a[1],
                     (unsigned long)sc_a[2]);
        }
        strace_line(buf, ret);
    }
    g_mutex_unlock(&g_lock);
}

/* ---- register discovery ---- */
static void vcpu_init(unsigned int vcpu, void *udata)
{
    (void)udata;
    g_mutex_lock(&g_lock);
    /* a new thread (QEMU may reuse the index of a thread that exited): fresh state */
    memset(vstate(vcpu), 0, sizeof(struct vcpu_state));
    if (n_regs) {
        g_mutex_unlock(&g_lock);
        return;
    }
    GArray *descs = qemu_plugin_get_registers();
    for (guint i = 0; descs && i < descs->len; i++) {
        qemu_plugin_reg_descriptor *rd =
            &g_array_index(descs, qemu_plugin_reg_descriptor, i);
        for (int k = 0; k < g_arch->n_regs; k++) {
            if (g_strcmp0(rd->name, g_arch->regs[k].gdb_name) == 0) {
                int idx = g_arch->regs[k].index;
                regs[n_regs].h = rd->handle;
                regs[n_regs].idx = idx;
                if (idx == g_arch->sp_index) {
                    sp_h = rd->handle;      /* for the _env dump */
                }
                n_regs++;
                break;
            }
        }
    }
    if (descs) {
        g_array_free(descs, TRUE);
    }
    g_mutex_unlock(&g_lock);
}

/* ---- _base: read the main binary's PT_LOADs (ELF32/64, either endianness) ---- */
static uint64_t rdN(const uint8_t *p, int n, int be)
{
    uint64_t v = 0;
    if (be) {
        for (int i = 0; i < n; i++) v = (v << 8) | p[i];
    } else {
        for (int i = 0; i < n; i++) v |= (uint64_t)p[i] << (8 * i);
    }
    return v;
}

static void write_base(const char *dir, int id)
{
    char fn[PATH_MAX];
    snprintf(fn, sizeof(fn), "%s/%d_base", dir, id);
    basef = fopen(fn, "w");
    if (!basef) {
        return;
    }

    const char *path = qemu_plugin_path_to_binary();
    FILE *bin = path ? fopen(path, "rb") : NULL;
    if (!bin) {
        return;         /* no main-binary lines, but basef stays open for mmaps/_env */
    }
    uint8_t e[64];
    if (fread(e, 1, sizeof(e), bin) < 52 || memcmp(e, "\x7f" "ELF", 4) != 0) {
        fclose(bin);
        return;
    }
    int is64 = (e[4] == 2);     /* EI_CLASS: 1=32-bit, 2=64-bit */
    int be = (e[5] == 2);       /* EI_DATA: 1=little, 2=big */

    /* e_type, e_phoff, e_phentsize, e_phnum vary by class */
    uint64_t e_type, e_phoff, e_phnum, e_phentsize;
    if (is64) {
        e_type = rdN(e + 16, 2, be);
        e_phoff = rdN(e + 32, 8, be);
        e_phentsize = rdN(e + 54, 2, be);
        e_phnum = rdN(e + 56, 2, be);
    } else {
        e_type = rdN(e + 16, 2, be);
        e_phoff = rdN(e + 28, 4, be);
        e_phentsize = rdN(e + 42, 2, be);
        e_phnum = rdN(e + 44, 2, be);
    }
    if (e_phentsize == 0 || e_phnum == 0 || e_phnum > 512) {
        fclose(bin);
        return;
    }

    /* read one program header into a buffer */
    uint8_t ph[64];
    /* field offsets within a PT_LOAD phdr (p_type, p_offset, p_vaddr, p_filesz) */
    uint64_t lo_x = UINT64_MAX;
    /* first pass: for a PIE (ET_DYN) find the lowest executable segment's vaddr, for the bias */
#define ET_DYN 3
#define PT_LOAD 1
#define PF_X 1
    if (e_type == ET_DYN) {
        for (uint64_t i = 0; i < e_phnum; i++) {
            if (fseek(bin, (long)(e_phoff + i * e_phentsize), SEEK_SET) != 0 ||
                fread(ph, 1, e_phentsize < sizeof(ph) ? e_phentsize : sizeof(ph), bin) < 1) {
                break;
            }
            uint64_t p_type = rdN(ph, 4, be);
            uint64_t p_flags, p_vaddr;
            if (is64) { p_flags = rdN(ph + 4, 4, be); p_vaddr = rdN(ph + 16, 8, be); }
            else      { p_flags = rdN(ph + 24, 4, be); p_vaddr = rdN(ph + 8, 4, be); }
            if (p_type == PT_LOAD && (p_flags & PF_X) && p_vaddr < lo_x) {
                lo_x = p_vaddr;
            }
        }
    }
    uint64_t bias = 0;
    if (e_type == ET_DYN && lo_x != UINT64_MAX && text_lo >= lo_x) {
        bias = text_lo - lo_x;
    }

    char *bp = realpath(path, NULL);
    for (uint64_t i = 0; i < e_phnum; i++) {
        if (fseek(bin, (long)(e_phoff + i * e_phentsize), SEEK_SET) != 0 ||
            fread(ph, 1, e_phentsize < sizeof(ph) ? e_phentsize : sizeof(ph), bin) < 1) {
            break;
        }
        uint64_t p_type = rdN(ph, 4, be);
        uint64_t p_offset, p_vaddr, p_filesz;
        if (is64) {
            p_offset = rdN(ph + 8, 8, be);
            p_vaddr  = rdN(ph + 16, 8, be);
            p_filesz = rdN(ph + 32, 8, be);
        } else {
            p_offset = rdN(ph + 4, 4, be);
            p_vaddr  = rdN(ph + 8, 4, be);
            p_filesz = rdN(ph + 16, 4, be);
        }
        if (p_type != PT_LOAD || p_filesz == 0) {
            continue;
        }
        base_line(bias + p_vaddr, bias + p_vaddr + p_filesz, p_offset, bp ? bp : path);
    }
    free(bp);
    fclose(bin);
}

/* record a file-backed mmap as a module mapping (library segments, main-binary fixups). mmap2's
 * offset argument is in 4096-byte pages. */
static void track_mmap(int64_t ret)     /* g_lock held */
{
    int fd = (int)sc_a[4];
    if ((int64_t)ret <= 0 || fd < 0) {
        return;         /* MAP_FAILED or an anonymous mapping */
    }
    const char *p = g_hash_table_lookup(fd_path, GINT_TO_POINTER(fd));
    if (p) {
        uint64_t off = (sc_num == sc_mmap2) ? (uint64_t)sc_a[5] * 4096 : (uint64_t)sc_a[5];
        base_line((uint64_t)ret, (uint64_t)ret + sc_a[1], off, p);
    }
}

/* ---- lifecycle ---- */
static void at_exit(void *udata)
{
    (void)udata;
    g_mutex_lock(&g_lock);
    /* threads still alive end with the process; spawns whose new thread never ran a traced
     * instruction are written with what is known */
    GHashTableIter it;
    gpointer key, val;
    g_hash_table_iter_init(&it, pending_spawn);
    while (g_hash_table_iter_next(&it, &key, &val)) {
        struct spawn *sp = val;
        if (sp->have_parent) {
            thread_event("spawn", GPOINTER_TO_INT(key), sp->parent_tid, sp->clnum, 0, 0, 0);
            g_hash_table_add(live_tids, key);
        }
    }
    g_hash_table_iter_init(&it, live_tids);
    while (g_hash_table_iter_next(&it, &key, NULL)) {
        thread_event("exit", GPOINTER_TO_INT(key), 0, clnum, 0, 0, 0);
    }
    /* the sidecars are complete before the log header (which readers wait for) is written */
    if (threadsf) fclose(threadsf);
    threadsf = NULL;
    if (tidmapf) fclose(tidmapf);
    tidmapf = NULL;

    struct logstate hdr = {
        .change_count = count + 1,          /* the reader counts the header record */
        .changelist_number = clnum,
        .is_filtered = 0,
        .first_changelist_number = first_clnum,
        .parent_id = parent_id,
        .this_pid = pid,
    };
    if (replaying) {
        replay_stop("the program exited before the fork point");
    }
    fseek(logf, 0, SEEK_SET);
    fwrite(&hdr, sizeof(hdr), 1, logf);
    fclose(logf);
    if (replayf) {
        struct change rh = { 0 };
        rh.address = replay_count + 1;      /* same header convention as the log */
        fseek(replayf, 0, SEEK_SET);
        fwrite(&rh, sizeof(rh), 1, replayf);
        fclose(replayf);
    }
    if (stracef) fclose(stracef);
    if (syscallsf) fclose(syscallsf);
    if (basef) fclose(basef);
    if (asmf) fclose(asmf);
    g_mutex_unlock(&g_lock);
}

/* resolve a syscall name to its number for the active arch (-1 if absent) */
static int64_t sc_by_name(const char *name)
{
    if (!g_sctab) {
        return -1;
    }
    for (int i = 0; i <= g_sctab->max; i++) {
        if (g_sctab->names[i] && g_strcmp0(g_sctab->names[i], name) == 0) {
            return i;
        }
    }
    return -1;
}

static void resolve_syscalls(void)
{
    sc_read = sc_by_name("read");
    sc_pread64 = sc_by_name("pread64");
    sc_recvfrom = sc_by_name("recvfrom");
    sc_getdents64 = sc_by_name("getdents64");
    sc_getrandom = sc_by_name("getrandom");
    sc_uname = sc_by_name("uname");
    sc_statx = sc_by_name("statx");
    sc_open = sc_by_name("open");
    sc_openat = sc_by_name("openat");
    sc_mmap = sc_by_name("mmap");
    sc_mmap2 = sc_by_name("mmap2");
    sc_stat = sc_by_name("stat");
    sc_lstat = sc_by_name("lstat");
    sc_fstat = sc_by_name("fstat");
    sc_newfstatat = sc_by_name("newfstatat");
    sc_fork = sc_by_name("fork");
    sc_vfork = sc_by_name("vfork");
    sc_clone = sc_by_name("clone");
    sc_clone3 = sc_by_name("clone3");
    sc_readv = sc_by_name("readv");
    sc_preadv = sc_by_name("preadv");
    sc_exit = sc_by_name("exit");
    sc_exit_group = sc_by_name("exit_group");
    sc_readlink = sc_by_name("readlink");
    sc_readlinkat = sc_by_name("readlinkat");
    sc_getcwd = sc_by_name("getcwd");
    sc_clock_gettime = sc_by_name("clock_gettime");
    sc_clock_gettime64 = sc_by_name("clock_gettime64");
    sc_gettimeofday = sc_by_name("gettimeofday");
    sc_time = sc_by_name("time");
    sc_wait4 = sc_by_name("wait4");
    sc_close = sc_by_name("close");

    replay_exec_set = g_hash_table_new(g_direct_hash, g_direct_equal);
    for (size_t i = 0; i < G_N_ELEMENTS(REPLAY_EXECUTE); i++) {
        int64_t n = sc_by_name(REPLAY_EXECUTE[i]);
        if (n >= 0) {
            g_hash_table_add(replay_exec_set, GINT_TO_POINTER((int)n));
        }
    }
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                           int argc, char **argv)
{
    const char *dir = "/tmp/qira_logs";
    const char *asm_path = "/tmp/qira_asm";
    const char *mods_path = NULL;
    int fork_parent = -1;
    g_id = 0;

    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "dir=")) {
            dir = argv[i] + 4;
        } else if (g_str_has_prefix(argv[i], "run=")) {
            g_id = atoi(argv[i] + 4);
        } else if (g_str_has_prefix(argv[i], "id=")) {
            g_id = atoi(argv[i] + 3);                   /* alias of run= */
        } else if (g_str_has_prefix(argv[i], "parent=")) {
            fork_parent = atoi(argv[i] + 7);
        } else if (g_str_has_prefix(argv[i], "start_clnum=")) {
            start_clnum = (uint32_t)strtoul(argv[i] + 12, NULL, 0);
        } else if (g_str_has_prefix(argv[i], "mods=")) {
            mods_path = argv[i] + 5;
        } else if (g_str_has_prefix(argv[i], "asm=")) {
            asm_path = argv[i] + 4;
        } else if (g_strcmp0(argv[i], "tracelibs=on") == 0) {
            trace_libs = 1;
        } else if (g_str_has_prefix(argv[i], "gate=")) {
            gate = strtoull(argv[i] + 5, NULL, 0);
            gate_open = 0;
        }
    }

    /* pick the register layout and syscall table for the live target (Task 12) */
    for (int i = 0; i < QIRA_N_ARCH_LAYOUTS; i++) {
        if (g_strcmp0(info->target_name, QIRA_ARCH_LAYOUTS[i].target_name) == 0) {
            g_arch = &QIRA_ARCH_LAYOUTS[i];
            break;
        }
    }
    if (!g_arch) {
        fprintf(stderr, "libqira: unsupported target '%s' (known:", info->target_name);
        for (int i = 0; i < QIRA_N_ARCH_LAYOUTS; i++) {
            fprintf(stderr, " %s", QIRA_ARCH_LAYOUTS[i].target_name);
        }
        fprintf(stderr, ")\n");
        return -1;
    }
    for (int i = 0; i < QIRA_N_SYSCALL_TABLES; i++) {
        if (g_strcmp0(info->target_name, QIRA_SYSCALL_TABLES[i].target_name) == 0) {
            g_sctab = &QIRA_SYSCALL_TABLES[i];
            break;
        }
    }
    g_regsize = g_arch->regsize;
    g_be = g_arch->big_endian;
    resolve_syscalls();

    pid = getpid();
    snprintf(g_dir, sizeof(g_dir), "%s", dir);

    if ((fork_parent >= 0) != (start_clnum > 0)) {
        fprintf(stderr, "libqira: parent= and start_clnum= (>= 1) go together\n");
        return -1;
    }
    if (fork_parent >= 0) {
        char pfn[PATH_MAX];
        snprintf(pfn, sizeof(pfn), "%s/%d_replay", dir, fork_parent);
        prec = load_changes(pfn, &prec_n);
        if (!prec) {
            fprintf(stderr, "libqira: fork: cannot read %s (record the parent with this "
                    "plugin version)\n", pfn);
            return -1;
        }
        char mfn[PATH_MAX];
        if (!mods_path) {
            snprintf(mfn, sizeof(mfn), "%s/%d_mods", dir, g_id);
            mods_path = mfn;
        }
        mods = load_changes(mods_path, &mods_n);  /* a missing _mods file means no edits */
        parent_id = fork_parent;
        first_clnum = start_clnum;
        replaying = 1;
    }

    char fn[PATH_MAX];
    snprintf(fn, sizeof(fn), "%s/%d", dir, g_id);
    unlink(fn);
    logf = fopen(fn, "wb");
    if (!logf) {
        perror(fn);
        return -1;
    }
    struct change zero = { 0 };
    fwrite(&zero, sizeof(zero), 1, logf);   /* header, filled in at_exit */

    snprintf(fn, sizeof(fn), "%s/%d_strace", dir, g_id);
    stracef = fopen(fn, "w");
    snprintf(fn, sizeof(fn), "%s/%d_syscalls.jsonl", dir, g_id);
    syscallsf = fopen(fn, "w");
    /* per-run <id>_asm (no shared /tmp/qira_asm, no flock between concurrent runs). The legacy
     * asm= path is still accepted but unused; the core reads <id>_asm. */
    snprintf(fn, sizeof(fn), "%s/%d_asm", dir, g_id);
    asmf = fopen(fn, "w");
    (void)asm_path;
    snprintf(fn, sizeof(fn), "%s/%d_replay", dir, g_id);
    replayf = fopen(fn, "w+b");
    if (replayf) {
        fwrite(&zero, sizeof(zero), 1, replayf);    /* header, filled in at_exit */
    }

    snprintf(fn, sizeof(fn), "%s/%d_tidmap", dir, g_id);
    tidmapf = fopen(fn, "wb");
    snprintf(fn, sizeof(fn), "%s/%d_threads.jsonl", dir, g_id);
    threadsf = fopen(fn, "w");

    reg_buf = g_byte_array_new();
    asm_seen = g_hash_table_new(g_direct_hash, g_direct_equal);
    fd_path = g_hash_table_new_full(g_direct_hash, g_direct_equal, NULL, g_free);
    g_mutex_init(&g_lock);
    g_vcpus = qemu_plugin_scoreboard_new(sizeof(struct vcpu_state));
    live_tids = g_hash_table_new(g_direct_hash, g_direct_equal);
    pending_spawn = g_hash_table_new_full(g_direct_hash, g_direct_equal, NULL, g_free);

    qemu_plugin_register_vcpu_init_cb(id, vcpu_init, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, tb_trans, NULL);
    qemu_plugin_register_vcpu_syscall_cb(id, vcpu_syscall, NULL);
    qemu_plugin_register_vcpu_syscall_ret_cb(id, vcpu_syscall_ret, NULL);
    qemu_plugin_register_vcpu_syscall_filter_cb(id, vcpu_syscall_filter, NULL);
    qemu_plugin_register_atexit_cb(id, at_exit, NULL);
    return 0;
}
