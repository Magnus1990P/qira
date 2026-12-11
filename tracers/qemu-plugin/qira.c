/*
 * libqira.so -- QIRA tracer as a QEMU TCG plugin (Tasks 5, 11, 11b, 12).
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
 * recorded there. No fork/replay yet.
 *
 * Build: meson setup build && meson compile -C build  (needs glib-2.0 and qemu-plugin.h; the
 * devenv shell provides both, QEMU_PLUGIN_INCLUDE points at the header).
 */
#include <glib.h>
#include <inttypes.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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

/* registers of interest: plugin handle -> QIRA slot index */
static struct { struct qemu_plugin_register *h; int idx; } regs[MAX_SLOTS];
static int   n_regs;
static uint64_t prev_reg[MAX_SLOTS];   /* last seen value per slot index */
static int   regs_inited;
static GByteArray *reg_buf;            /* scratch for read_register */

/* asm dedup: emit each pc's disassembly once */
static GHashTable *asm_seen;

/* strace fd -> path, for the middleware's mmap handling */
static GHashTable *fd_path;
/* syscall being processed (entry -> ret); single-vCPU in this version */
static int64_t sc_num, sc_a[6];

static FILE *basef;             /* <id>_base, kept open to append library mmaps + _env */
static struct qemu_plugin_register *sp_h;  /* stack-pointer handle, for the initial-stack dump */
static int   env_dumped;

/* resolved syscall numbers for the special calls (by name; -1 if the arch lacks one) */
static int64_t sc_read = -1, sc_pread64 = -1, sc_recvfrom = -1, sc_getdents64 = -1,
               sc_getrandom = -1, sc_uname = -1, sc_statx = -1,
               sc_open = -1, sc_openat = -1, sc_mmap = -1, sc_mmap2 = -1,
               sc_stat = -1, sc_lstat = -1, sc_fstat = -1, sc_newfstatat = -1;

#define SIZEOF_UTSNAME 390      /* struct utsname: 6 * 65, identical on every Linux arch */
#define SIZEOF_STATX   256      /* struct statx is a fixed 256 bytes on every arch */
#define SIZEOF_STAT_X86_64 144  /* struct stat on x86_64 (other arches: see record_kernel_writes) */
#define KWRITE_CAP (1u << 20)   /* safety cap on a single kernel-written buffer */

static void write_base(const char *dir, int id);
static void track_mmap(int64_t ret);

static void emit(uint64_t addr, uint64_t data, uint32_t flags)
{
    struct change c = { addr, data, clnum, flags };
    fwrite(&c, sizeof(c), 1, logf);
    count++;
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
static void diff_registers(void)
{
    for (int i = 0; i < n_regs; i++) {
        g_byte_array_set_size(reg_buf, 0);
        if (!qemu_plugin_read_register(regs[i].h, reg_buf) || reg_buf->len == 0) {
            continue;
        }
        uint64_t v = value_from_bytes(reg_buf->data, reg_buf->len, g_be);
        int idx = regs[i].idx;
        if (!regs_inited || v != prev_reg[idx]) {
            emit((uint64_t)idx * g_regsize, v, IS_VALID | IS_WRITE | (g_regsize * 8));
            prev_reg[idx] = v;
        }
    }
    regs_inited = 1;
}

struct insn_info { uint64_t pc; uint32_t size; };

static void insn_exec(unsigned int vcpu, void *udata)
{
    (void)vcpu;
    struct insn_info *ii = udata;
    uint64_t pc = ii->pc;

    if (gate && gate_open == 0) {
        if (pc != gate) {
            return;
        }
        gate_open = 1;          /* reached the gate; start tracing here */
    }

    if (!env_dumped) {
        dump_env();             /* sp still points at the entry stack here */
    }

    /* register writes of the previous instruction become visible now */
    diff_registers();
    clnum++;
    emit(pc, ii->size, IS_VALID | IS_START);
    /* pc at clnum N is pc[N], the instruction being executed; written every instruction so
     * fetch_registers(N) reports the current pc (what a debugger shows). */
    emit((uint64_t)g_arch->pc_index * g_regsize, pc, IS_VALID | IS_WRITE | (g_regsize * 8));
}

static void mem_cb(unsigned int vcpu, qemu_plugin_meminfo_t info,
                   uint64_t vaddr, void *udata)
{
    (void)vcpu;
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
    emit(vaddr, data, flags);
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

static const char *syscall_name(int64_t num)
{
    if (g_sctab && num >= 0 && num <= g_sctab->max) {
        return g_sctab->names[num];
    }
    return NULL;
}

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

/* for a syscall that just returned, record the bytes the kernel wrote into guest memory. The
 * return-length cases (read, getrandom, ...) and uname/statx are arch-independent; struct stat
 * recording is x86_64-only, where its size is known (other arches use statx under musl). */
static void record_kernel_writes(int64_t num, int64_t ret)
{
    if (num == sc_read || num == sc_pread64 || num == sc_recvfrom || num == sc_getdents64) {
        if (ret > 0) kernel_write(sc_a[1], (uint64_t)ret);   /* buf = arg2, len = ret */
    } else if (num == sc_getrandom) {
        if (ret > 0) kernel_write(sc_a[0], (uint64_t)ret);   /* buf = arg1 */
    } else if (num == sc_uname) {
        if (ret == 0) kernel_write(sc_a[0], SIZEOF_UTSNAME);
    } else if (num == sc_statx) {
        if (ret == 0) kernel_write(sc_a[4], SIZEOF_STATX);   /* statxbuf = arg5 */
    } else if (g_strcmp0(g_arch->target_name, "x86_64") == 0) {
        if ((num == sc_stat || num == sc_lstat) && ret == 0) {
            kernel_write(sc_a[1], SIZEOF_STAT_X86_64);       /* statbuf = arg2 */
        } else if (num == sc_fstat && ret == 0) {
            kernel_write(sc_a[1], SIZEOF_STAT_X86_64);
        } else if (num == sc_newfstatat && ret == 0) {
            kernel_write(sc_a[2], SIZEOF_STAT_X86_64);       /* statbuf = arg3 */
        }
    }
}

static void vcpu_syscall(unsigned int vcpu, int64_t num,
                         uint64_t a1, uint64_t a2, uint64_t a3,
                         uint64_t a4, uint64_t a5, uint64_t a6,
                         uint64_t a7, uint64_t a8, void *udata)
{
    (void)vcpu; (void)a7; (void)a8; (void)udata;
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
    const char *nm = syscall_name(num);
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
    (void)vcpu; (void)udata;
    char buf[1100];

    write_syscall_json(num, ret);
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
}

/* ---- register discovery ---- */
static void vcpu_init(unsigned int vcpu, void *udata)
{
    (void)vcpu; (void)udata;
    if (n_regs) {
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
static void track_mmap(int64_t ret)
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
