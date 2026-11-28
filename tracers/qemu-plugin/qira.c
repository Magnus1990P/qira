/*
 * libqira.so -- QIRA tracer as a QEMU TCG plugin (Task 5, x86_64).
 *
 * Loads into unmodified upstream QEMU user-mode (`qemu-<arch> -plugin`), pinned to
 * QEMU 11.1.x / plugin API 7 (docs/tracer-assessment.md). Writes QIRA's legacy trace
 * format so the existing middleware and web UI work unchanged:
 *
 *   <dir>/<run>               24-byte change log  (middleware/qira_log.py, qiradb)
 *   <dir>/<id>_strace         "<clnum> <pid> name(args) = ret"  (resolved syscall names)
 *   <dir>/<id>_syscalls.jsonl one JSON object per syscall {clnum,pid,nr,name,args,ret}
 *   <dir>/<id>_base           "<start>-<end> <file_offset_hex> <host_path>"  (main + libs + env)
 *   <dir>/<id>_asm            "<pc_hex>:  <disassembly>"   (per-run, populated when QEMU disassembles)
 *
 * Scope of this version: x86_64 Linux. Records I (instruction start), L/S (memory
 * load/store with values) and W (register writes, by diffing the full register set:
 * GPRs, rip, eflags, segment selectors, fs/gs base). No R records: the plugin API cannot
 * observe register reads, so qira.core derives them from capstone after the run
 * (src/qira/core/regaccess.py). No fork/replay yet.
 *
 * Build: make -C tracers/qemu-plugin   (needs glib-2.0 and qemu-plugin.h; the devenv
 * shell provides both, QEMU_PLUGIN_INCLUDE points at the header).
 */
#include <elf.h>
#include <glib.h>
#include <inttypes.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <qemu-plugin.h>

#include "syscalls_x86_64.h"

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

/* x86_64 register layout: a W record's address = index * 8. Must match
 * qira.core.arch.X86_64.register_names (tests/unit/test_core_regaccess.py checks it).
 *   0-16  as middleware/arch.py X64REGS (the legacy UI reads these)
 *   17    eflags (the legacy fork wrote nothing here: CPUX86State.eflags is lazily computed)
 *   18-21 unused: the legacy fork wrote QEMU's lazy-flag internals cc_dst/cc_src/cc_src2/cc_op
 *         at these offsets, so they stay unnamed to keep legacy captures readable
 *   22-29 segment selectors, then fs/gs base (TLS)
 * Names are the plugin API's gdb register names. rip is not read from the API (see
 * diff_registers). */
static const char *const X64_BY_INDEX[] = {
    "rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
    "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15", "rip",
    "eflags", NULL, NULL, NULL, NULL,
    "cs", "ss", "ds", "es", "fs", "gs", "fs_base", "gs_base",
};
#define N_X64REGS (int)(sizeof(X64_BY_INDEX) / sizeof(X64_BY_INDEX[0]))
#define RIP_INDEX 16
#define RSP_INDEX 4
#define REGSIZE 8

/* --- state --- */
static FILE *logf;
static FILE *stracef;
static FILE *syscallsf;          /* <id>_syscalls.jsonl: one JSON object per syscall */
static FILE *asmf;
static int   pid;
static char  g_dir[PATH_MAX];
static int   g_id;
static int   trace_libs;
static uint64_t gate;           /* if set, do not trace until this pc is hit */
static int   gate_open = 1;

static uint64_t text_lo, text_hi;   /* main binary text, for filtering */
static uint32_t clnum;              /* 0 = start-up; first main-binary insn is 1 */
static uint32_t count;              /* change records written (header excluded) */

/* registers of interest: plugin handle -> X64REGS index */
static struct { struct qemu_plugin_register *h; int idx; } regs[N_X64REGS];
static int   n_regs;
static uint64_t prev_reg[N_X64REGS];   /* last seen value per X64REGS index */
static int   regs_inited;
static GByteArray *reg_buf;            /* scratch for read_register */

/* asm dedup: emit each pc's disassembly once */
static GHashTable *asm_seen;

/* strace fd -> path, for the middleware's mmap handling */
static GHashTable *fd_path;
/* syscall being processed (entry -> ret), x86_64 is single-vCPU here */
static int64_t sc_num, sc_a[6];

static FILE *basef;             /* <id>_base, kept open to append library mmaps + _env */
static struct qemu_plugin_register *rsp_h;  /* rsp handle, for the initial-stack dump */
static int   env_dumped;

static void write_base(const char *dir, int id);
static void track_mmap(int64_t ret);

static void emit(uint64_t addr, uint64_t data, uint32_t flags)
{
    struct change c = { addr, data, clnum, flags };
    fwrite(&c, sizeof(c), 1, logf);
    count++;
}

/* append one module mapping: "<start>-<end> <file_offset> <path>" (load_base_memory) */
static void base_line(uint64_t start, uint64_t end, uint64_t offset, const char *path)
{
    if (basef && path && end > start) {
        fprintf(basef, "%" PRIx64 "-%" PRIx64 " %" PRIx64 " %s\n", start, end, offset, path);
    }
}

/* dump the initial stack region (argc/argv/envp/auxv) to <id>_env and map it, once, at the
 * first traced instruction (rsp still points at the entry stack). */
static void dump_env(void)
{
    if (env_dumped || !rsp_h) {
        return;
    }
    env_dumped = 1;

    GByteArray *rb = g_byte_array_new();
    if (!qemu_plugin_read_register(rsp_h, rb) || rb->len < 8) {
        g_byte_array_free(rb, TRUE);
        return;
    }
    uint64_t rsp = 0;
    memcpy(&rsp, rb->data, 8);
    g_byte_array_free(rb, TRUE);

    uint64_t top = (rsp + 0xfffULL) & ~0xfffULL;   /* up to the top of the stack page */
    if (top <= rsp) {
        return;
    }
    GByteArray *mem = g_byte_array_new();
    if (qemu_plugin_read_memory_vaddr(rsp, mem, top - rsp) && mem->len > 0) {
        char fn[PATH_MAX];
        snprintf(fn, sizeof(fn), "%s/%d_env", g_dir, g_id);
        FILE *ef = fopen(fn, "wb");
        if (ef) {
            fwrite(mem->data, 1, mem->len, ef);
            fclose(ef);
            base_line(rsp, rsp + mem->len, 0, fn);
        }
    }
    g_byte_array_free(mem, TRUE);
}

static int in_text(uint64_t pc)
{
    return pc >= text_lo && pc < text_hi;
}

/* read the tracked registers (GPRs, eflags, segments; not rip), emit W for any that changed.
 * Called at the start of an instruction, so the writes are those of the instruction that just
 * finished and are attributed to the current (previous) clnum. rip is handled separately in
 * insn_exec: it is the program counter, so at clnum N it is pc[N] (the current instruction),
 * not a diffed write. */
static void diff_registers(void)
{
    for (int i = 0; i < n_regs; i++) {
        g_byte_array_set_size(reg_buf, 0);
        if (!qemu_plugin_read_register(regs[i].h, reg_buf) || reg_buf->len == 0) {
            continue;
        }
        uint64_t v = 0;
        memcpy(&v, reg_buf->data, reg_buf->len < REGSIZE ? reg_buf->len : REGSIZE);
        int idx = regs[i].idx;
        if (!regs_inited || v != prev_reg[idx]) {
            emit((uint64_t)idx * REGSIZE, v, IS_VALID | IS_WRITE | (REGSIZE * 8));
            prev_reg[idx] = v;
        }
    }
    regs_inited = 1;
}

struct insn_info { uint64_t pc; uint32_t size; };

static void insn_exec(unsigned int vcpu, void *udata)
{
    struct insn_info *ii = udata;
    uint64_t pc = ii->pc;

    if (gate && gate_open == 0) {
        if (pc != gate) {
            return;
        }
        gate_open = 1;          /* reached the gate; start tracing here */
    }

    if (!env_dumped) {
        dump_env();             /* rsp still points at the entry stack here */
    }

    /* register writes of the previous instruction become visible now */
    diff_registers();
    clnum++;
    emit(pc, ii->size, IS_VALID | IS_START);
    /* rip at clnum N is pc[N], the instruction being executed; written every instruction so
     * fetch_registers(N) reports the current pc (what a debugger shows). */
    emit((uint64_t)RIP_INDEX * REGSIZE, pc, IS_VALID | IS_WRITE | (REGSIZE * 8));
}

static void mem_cb(unsigned int vcpu, qemu_plugin_meminfo_t info,
                   uint64_t vaddr, void *udata)
{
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
    emit(vaddr, data, flags);
}

static void write_asm(struct qemu_plugin_insn *insn, uint64_t pc)
{
    if (g_hash_table_contains(asm_seen, GUINT_TO_POINTER(pc))) {
        return;
    }
    g_hash_table_add(asm_seen, GUINT_TO_POINTER(pc));
    char *d = qemu_plugin_insn_disas(insn);
    /* "<pc>:  <insn>" — read_asm_file splits on ':' and takes the text after it.
     * Skip when QEMU has no disassembler (nixpkgs qemu-user is built without
     * capstone, so insn_disas is empty); static2/capstone disassembles from the
     * bytes loaded via _base instead. */
    if (d && d[0]) {
        fprintf(asmf, "%" PRIx64 ":  %s\n", pc, d);
    }
    g_free(d);
}

static void tb_trans(struct qemu_plugin_tb *tb, void *udata)
{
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
        qemu_plugin_register_vcpu_insn_exec_cb(insn, insn_exec, QEMU_PLUGIN_CB_R_REGS, ii);
    }
}

/* ---- strace ---- */
static void strace_line(const char *text, int64_t ret)
{
    /* "<clnum> <pid> <text> = <ret>" */
    fprintf(stracef, "%u %d %s = %ld\n", clnum, pid, text, (long)ret);
    fflush(stracef);
}

/* x86_64 syscall numbers: those we format specially, and those that write a user buffer
 * the kernel fills (recorded as byte S changes, like the legacy track_kernel_write). */
#define NR_read 0
#define NR_stat 4
#define NR_fstat 5
#define NR_lstat 6
#define NR_open 2
#define NR_close 3
#define NR_mmap 9
#define NR_pread64 17
#define NR_recvfrom 45
#define NR_uname 63
#define NR_getdents64 217
#define NR_newfstatat 262
#define NR_openat 257
#define NR_getrandom 318

#define SIZEOF_STAT 144      /* struct stat on x86_64 */
#define SIZEOF_UTSNAME 390   /* struct utsname (6 * 65) */
#define KWRITE_CAP (1u << 20)   /* safety cap on a single kernel-written buffer */

/* read a kernel-written buffer and record each byte as an S change at the current clnum */
static void kernel_write(uint64_t addr, uint64_t len)
{
    if (!addr || len == 0 || len > KWRITE_CAP) {
        return;
    }
    GByteArray *b = g_byte_array_new();
    if (qemu_plugin_read_memory_vaddr(addr, b, len) && b->len > 0) {
        for (guint i = 0; i < b->len; i++) {
            emit(addr + i, b->data[i], IS_VALID | IS_WRITE | IS_MEM | 8);
        }
    }
    g_byte_array_free(b, TRUE);
}

/* for a syscall that just returned, record the bytes the kernel wrote into guest memory */
static void record_kernel_writes(int64_t num, int64_t ret)
{
    switch (num) {
    case NR_read: case NR_pread64: case NR_recvfrom: case NR_getdents64:
        if (ret > 0) kernel_write(sc_a[1], (uint64_t)ret);   /* buf = arg2, len = ret */
        break;
    case NR_getrandom:
        if (ret > 0) kernel_write(sc_a[0], (uint64_t)ret);   /* buf = arg1 */
        break;
    case NR_fstat: case NR_stat: case NR_lstat:
        if (ret == 0) kernel_write(sc_a[1], SIZEOF_STAT);    /* statbuf = arg2 */
        break;
    case NR_newfstatat:
        if (ret == 0) kernel_write(sc_a[2], SIZEOF_STAT);    /* statbuf = arg3 */
        break;
    case NR_uname:
        if (ret == 0) kernel_write(sc_a[0], SIZEOF_UTSNAME);
        break;
    default:
        break;
    }
}

static void vcpu_syscall(unsigned int vcpu, int64_t num,
                         uint64_t a1, uint64_t a2, uint64_t a3,
                         uint64_t a4, uint64_t a5, uint64_t a6,
                         uint64_t a7, uint64_t a8, void *udata)
{
    sc_num = num;
    sc_a[0] = a1; sc_a[1] = a2; sc_a[2] = a3;
    sc_a[3] = a4; sc_a[4] = a5; sc_a[5] = a6;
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

/* one JSON object per syscall: {clnum,pid,nr,name,args[6],ret} */
static void write_syscall_json(int64_t num, int64_t ret)
{
    if (!syscallsf) {
        return;
    }
    const char *nm = syscall_name_x86_64(num);
    fprintf(syscallsf, "{\"clnum\":%u,\"pid\":%d,\"nr\":%ld,\"name\":",
            clnum, pid, (long)num);
    if (nm) {
        fprintf(syscallsf, "\"%s\"", nm);
    } else {
        fprintf(syscallsf, "null");
    }
    fprintf(syscallsf, ",\"args\":[%lu,%lu,%lu,%lu,%lu,%lu],\"ret\":%ld}\n",
            (unsigned long)sc_a[0], (unsigned long)sc_a[1], (unsigned long)sc_a[2],
            (unsigned long)sc_a[3], (unsigned long)sc_a[4], (unsigned long)sc_a[5],
            (long)ret);
}

static void vcpu_syscall_ret(unsigned int vcpu, int64_t num, int64_t ret, void *udata)
{
    char buf[1100];

    write_syscall_json(num, ret);
    record_kernel_writes(num, ret);

    if (num == NR_openat && (int64_t)ret >= 0) {
        char path[1024];
        guest_cstr(sc_a[1], path, sizeof(path));
        g_hash_table_insert(fd_path, GINT_TO_POINTER((int)ret), g_strdup(path));
        snprintf(buf, sizeof(buf), "openat(%ld,\"%s\",0x%lx)",
                 (long)(int64_t)sc_a[0], path, (unsigned long)sc_a[2]);
        strace_line(buf, ret);
    } else if (num == NR_open && (int64_t)ret >= 0) {
        char path[1024];
        guest_cstr(sc_a[0], path, sizeof(path));
        g_hash_table_insert(fd_path, GINT_TO_POINTER((int)ret), g_strdup(path));
        snprintf(buf, sizeof(buf), "open(\"%s\",0x%lx)", path, (unsigned long)sc_a[1]);
        strace_line(buf, ret);
    } else if (num == NR_mmap) {
        /* mmap(addr,size,prot,flags,fd,offset) — the middleware reads size, fd, offset */
        snprintf(buf, sizeof(buf), "mmap(0x%lx,0x%lx,0x%lx,0x%lx,%ld,0x%lx)",
                 (unsigned long)sc_a[0], (unsigned long)sc_a[1], (unsigned long)sc_a[2],
                 (unsigned long)sc_a[3], (long)(int64_t)sc_a[4], (unsigned long)sc_a[5]);
        strace_line(buf, ret);
        track_mmap(ret);        /* file-backed mappings become <id>_base module lines */
    } else {
        const char *nm = syscall_name_x86_64(num);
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
}

/* ---- register discovery ---- */
static void vcpu_init(unsigned int vcpu, void *udata)
{
    if (n_regs) {
        return;
    }
    GArray *descs = qemu_plugin_get_registers();
    for (guint i = 0; descs && i < descs->len; i++) {
        qemu_plugin_reg_descriptor *rd =
            &g_array_index(descs, qemu_plugin_reg_descriptor, i);
        for (int k = 0; k < N_X64REGS; k++) {
            if (k == RIP_INDEX || X64_BY_INDEX[k] == NULL) {
                continue;       /* rip comes from the insn pc; NULL slots are padding */
            }
            if (g_strcmp0(rd->name, X64_BY_INDEX[k]) == 0) {
                regs[n_regs].h = rd->handle;
                regs[n_regs].idx = k;
                if (k == RSP_INDEX) {   /* rsp, for the _env dump */
                    rsp_h = rd->handle;
                }
                n_regs++;
                break;
            }
        }
    }
    if (descs) {
        g_array_free(descs, TRUE);
    }
}

/* ---- _base: open the file and write the main binary's PT_LOADs; kept open so library
 *      mmaps (vcpu_syscall_ret) and the _env region append their own lines. ---- */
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
    Elf64_Ehdr eh;
    if (fread(&eh, sizeof(eh), 1, bin) != 1 ||
        memcmp(eh.e_ident, ELFMAG, SELFMAG) != 0 ||
        eh.e_ident[EI_CLASS] != ELFCLASS64) {
        fclose(bin);
        return;
    }
    /* load bias: 0 for ET_EXEC; for a PIE (ET_DYN) QEMU's start_code is the relocated
     * vaddr of the lowest executable PT_LOAD (linux-user elfload.c), so the bias is
     * text_lo minus that segment's p_vaddr. */
    uint64_t bias = 0;
    if (eh.e_type == ET_DYN) {
        uint64_t lo_x = UINT64_MAX;
        for (int i = 0; i < eh.e_phnum; i++) {
            Elf64_Phdr ph;
            if (fseek(bin, eh.e_phoff + (long)i * eh.e_phentsize, SEEK_SET) != 0 ||
                fread(&ph, sizeof(ph), 1, bin) != 1) {
                break;
            }
            if (ph.p_type == PT_LOAD && (ph.p_flags & PF_X) && ph.p_vaddr < lo_x) {
                lo_x = ph.p_vaddr;
            }
        }
        if (lo_x != UINT64_MAX && text_lo >= lo_x) {
            bias = text_lo - lo_x;
        }
    }
    char *bp = realpath(path, NULL);
    for (int i = 0; i < eh.e_phnum; i++) {
        Elf64_Phdr ph;
        if (fseek(bin, eh.e_phoff + (long)i * eh.e_phentsize, SEEK_SET) != 0 ||
            fread(&ph, sizeof(ph), 1, bin) != 1) {
            break;
        }
        if (ph.p_type != PT_LOAD || ph.p_filesz == 0) {
            continue;
        }
        /* <vaddr>-<vaddr+filesz> <file_offset> <path>: the middleware seeks to offset in
         * the file, reads (end-start) bytes, maps them at start. */
        base_line(bias + ph.p_vaddr, bias + ph.p_vaddr + ph.p_filesz,
                  (uint64_t)ph.p_offset, bp ? bp : path);
    }
    free(bp);
    fclose(bin);
}

/* record a file-backed mmap as a module mapping (library segments, main-binary fixups) */
static void track_mmap(int64_t ret)
{
    int fd = (int)sc_a[4];
    if ((int64_t)ret <= 0 || fd < 0) {
        return;         /* MAP_FAILED or an anonymous mapping */
    }
    const char *p = g_hash_table_lookup(fd_path, GINT_TO_POINTER(fd));
    if (p) {
        base_line((uint64_t)ret, (uint64_t)ret + sc_a[1], (uint64_t)sc_a[5], p);
    }
}

/* ---- lifecycle ---- */
static void at_exit(void *udata)
{
    struct logstate hdr = {
        .change_count = count + 1,          /* the reader counts the header record */
        .changelist_number = clnum,
        .is_filtered = 0,
        .first_changelist_number = 0,
        .parent_id = -1,
        .this_pid = pid,
    };
    fseek(logf, 0, SEEK_SET);
    fwrite(&hdr, sizeof(hdr), 1, logf);
    fclose(logf);
    if (stracef) fclose(stracef);
    if (syscallsf) fclose(syscallsf);
    if (basef) fclose(basef);
    if (asmf) fclose(asmf);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                           int argc, char **argv)
{
    const char *dir = "/tmp/qira_logs";
    const char *asm_path = "/tmp/qira_asm";
    g_id = 0;

    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "dir=")) {
            dir = argv[i] + 4;
        } else if (g_str_has_prefix(argv[i], "run=")) {
            g_id = atoi(argv[i] + 4);
        } else if (g_str_has_prefix(argv[i], "asm=")) {
            asm_path = argv[i] + 4;
        } else if (g_strcmp0(argv[i], "tracelibs=on") == 0) {
            trace_libs = 1;
        } else if (g_str_has_prefix(argv[i], "gate=")) {
            gate = strtoull(argv[i] + 5, NULL, 0);
            gate_open = 0;
        }
    }
    if (g_strcmp0(info->target_name, "x86_64") != 0) {
        fprintf(stderr, "libqira: only x86_64 is supported in this version (got %s)\n",
                info->target_name);
        return -1;
    }

    pid = getpid();
    snprintf(g_dir, sizeof(g_dir), "%s", dir);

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
    /* per-run <id>_asm (no shared /tmp/qira_asm, no flock between concurrent runs). The
     * legacy asm= path is still accepted but unused; the core reads <id>_asm. */
    snprintf(fn, sizeof(fn), "%s/%d_asm", dir, g_id);
    asmf = fopen(fn, "w");
    (void)asm_path;

    reg_buf = g_byte_array_new();
    asm_seen = g_hash_table_new(g_direct_hash, g_direct_equal);
    fd_path = g_hash_table_new_full(g_direct_hash, g_direct_equal, NULL, g_free);

    qemu_plugin_register_vcpu_init_cb(id, vcpu_init, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, tb_trans, NULL);
    qemu_plugin_register_vcpu_syscall_cb(id, vcpu_syscall, NULL);
    qemu_plugin_register_vcpu_syscall_ret_cb(id, vcpu_syscall_ret, NULL);
    qemu_plugin_register_atexit_cb(id, at_exit, NULL);
    return 0;
}
