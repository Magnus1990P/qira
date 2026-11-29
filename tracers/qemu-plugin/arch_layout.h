/*
 * arch_layout.h -- per-target register layouts for the QIRA QEMU plugin.
 *
 * GENERATED from src/qira/core/arch.py by tools/gen_plugin_arch.py. Do not edit by hand;
 * run that tool (or `uv run python tools/gen_plugin_arch.py`) and commit the result.
 * tests/unit/test_plugin_arch_layout.py checks that this file matches arch.py.
 */
#ifndef QIRA_ARCH_LAYOUT_H
#define QIRA_ARCH_LAYOUT_H

#include <stddef.h>

/* a gdb register name and the QIRA register slot it is read into (address = index*regsize) */
struct qira_reg_slot {
    const char *gdb_name;
    int index;
};

struct qira_arch_layout {
    const char *target_name;  /* qemu_info_t.target_name */
    int regsize;              /* bytes per register slot */
    int big_endian;           /* 1 if the guest is big-endian */
    int pc_index;             /* slot written from the instruction address */
    int sp_index;             /* stack-pointer slot, or -1 */
    const struct qira_reg_slot *regs;  /* registers read via the plugin API */
    int n_regs;
};

static const struct qira_reg_slot QIRA_REGS_x86_64[] = { {"rax", 0}, {"rcx", 1}, {"rdx", 2}, {"rbx", 3}, {"rsp", 4}, {"rbp", 5}, {"rsi", 6}, {"rdi", 7}, {"r8", 8}, {"r9", 9}, {"r10", 10}, {"r11", 11}, {"r12", 12}, {"r13", 13}, {"r14", 14}, {"r15", 15}, {"eflags", 17}, {"cs", 22}, {"ss", 23}, {"ds", 24}, {"es", 25}, {"fs", 26}, {"gs", 27}, {"fs_base", 28}, {"gs_base", 29} };

static const struct qira_reg_slot QIRA_REGS_i386[] = { {"eax", 0}, {"ecx", 1}, {"edx", 2}, {"ebx", 3}, {"esp", 4}, {"ebp", 5}, {"esi", 6}, {"edi", 7} };

static const struct qira_reg_slot QIRA_REGS_arm[] = { {"r0", 0}, {"r1", 1}, {"r2", 2}, {"r3", 3}, {"r4", 4}, {"r5", 5}, {"r6", 6}, {"r7", 7}, {"r8", 8}, {"r9", 9}, {"r10", 10}, {"r11", 11}, {"r12", 12}, {"sp", 13}, {"lr", 14}, {"cpsr", 16} };

static const struct qira_reg_slot QIRA_REGS_aarch64[] = { {"x0", 8}, {"x1", 9}, {"x2", 10}, {"x3", 11}, {"x4", 12}, {"x5", 13}, {"x6", 14}, {"x7", 15}, {"x8", 16}, {"x9", 17}, {"x10", 18}, {"x11", 19}, {"x12", 20}, {"x13", 21}, {"x14", 22}, {"x15", 23}, {"x16", 24}, {"x17", 25}, {"x18", 26}, {"x19", 27}, {"x20", 28}, {"x21", 29}, {"x22", 30}, {"x23", 31}, {"x24", 32}, {"x25", 33}, {"x26", 34}, {"x27", 35}, {"x28", 36}, {"x29", 37}, {"x30", 38}, {"sp", 39}, {"cpsr", 41} };

static const struct qira_reg_slot QIRA_REGS_mips[] = { {0, 0} };

static const struct qira_reg_slot QIRA_REGS_mipsel[] = { {0, 0} };

static const struct qira_reg_slot QIRA_REGS_ppc[] = { {"r0", 0}, {"r1", 1}, {"r2", 2}, {"r3", 3}, {"r4", 4}, {"r5", 5}, {"r6", 6}, {"r7", 7}, {"r8", 8}, {"r9", 9}, {"r10", 10}, {"r11", 11}, {"r12", 12}, {"r13", 13}, {"r14", 14}, {"r15", 15}, {"r16", 16}, {"r17", 17}, {"r18", 18}, {"r19", 19}, {"r20", 20}, {"r21", 21}, {"r22", 22}, {"r23", 23}, {"r24", 24}, {"r25", 25}, {"r26", 26}, {"r27", 27}, {"r28", 28}, {"r29", 29}, {"r30", 30}, {"r31", 31}, {"lr", 64}, {"ctr", 65}, {"msr", 75}, {"cr", 76}, {"xer", 77} };

static const struct qira_reg_slot QIRA_REGS_riscv64[] = { {"zero", 0}, {"ra", 1}, {"sp", 2}, {"gp", 3}, {"tp", 4}, {"t0", 5}, {"t1", 6}, {"t2", 7}, {"fp", 8}, {"s1", 9}, {"a0", 10}, {"a1", 11}, {"a2", 12}, {"a3", 13}, {"a4", 14}, {"a5", 15}, {"a6", 16}, {"a7", 17}, {"s2", 18}, {"s3", 19}, {"s4", 20}, {"s5", 21}, {"s6", 22}, {"s7", 23}, {"s8", 24}, {"s9", 25}, {"s10", 26}, {"s11", 27}, {"t3", 28}, {"t4", 29}, {"t5", 30}, {"t6", 31} };

static const struct qira_arch_layout QIRA_ARCH_LAYOUTS[] = {
    { "x86_64", 8, 0, 16, 4, QIRA_REGS_x86_64, 25 },
    { "i386", 4, 0, 8, 4, QIRA_REGS_i386, 8 },
    { "arm", 4, 0, 15, 13, QIRA_REGS_arm, 16 },
    { "aarch64", 8, 0, 40, 39, QIRA_REGS_aarch64, 33 },
    { "mips", 4, 1, 32, 29, QIRA_REGS_mips, 0 },
    { "mipsel", 4, 0, 32, 29, QIRA_REGS_mipsel, 0 },
    { "ppc", 4, 1, 74, 1, QIRA_REGS_ppc, 37 },
    { "riscv64", 8, 0, 32, 2, QIRA_REGS_riscv64, 32 },
};

#define QIRA_N_ARCH_LAYOUTS (int)(sizeof(QIRA_ARCH_LAYOUTS) / sizeof(QIRA_ARCH_LAYOUTS[0]))

#endif /* QIRA_ARCH_LAYOUT_H */
