#!/usr/bin/env python3
"""Generate ``tracers/qemu-plugin/arch_layout.h`` from ``qira.core.arch``.

The QEMU plugin's register layout is data-driven (Task 12): instead of the old hardcoded
``X64_BY_INDEX`` it reads, for the live target, which gdb register maps to which QIRA register
slot. ``core/arch.py`` is the single source of that mapping; this tool renders it as a C header
the plugin includes. A unit test (``tests/unit/test_plugin_arch_layout.py``) fails if the
committed header no longer matches, so the two never drift.

  python tools/gen_plugin_arch.py            # write the header
  python tools/gen_plugin_arch.py --check    # exit non-zero if it is stale
"""

from __future__ import annotations

import argparse
import os
import sys

# Run from a checkout without installing: make ``src`` importable.
_HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

from qira.core import arch  # noqa: E402

HEADER_PATH = os.path.join(_HERE, os.pardir, "tracers", "qemu-plugin", "arch_layout.h")


def _c_str(s: str) -> str:
  return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def render() -> str:
  lines: list[str] = [
    "/*",
    " * arch_layout.h -- per-target register layouts for the QIRA QEMU plugin.",
    " *",
    " * GENERATED from src/qira/core/arch.py by tools/gen_plugin_arch.py. Do not edit by hand;",
    " * run that tool (or `uv run python tools/gen_plugin_arch.py`) and commit the result.",
    " * tests/unit/test_plugin_arch_layout.py checks that this file matches arch.py.",
    " */",
    "#ifndef QIRA_ARCH_LAYOUT_H",
    "#define QIRA_ARCH_LAYOUT_H",
    "",
    "#include <stddef.h>",
    "",
    "/* a gdb register name and the QIRA register slot it is read into (address = index*regsize) */",
    "struct qira_reg_slot {",
    "    const char *gdb_name;",
    "    int index;",
    "};",
    "",
    "struct qira_arch_layout {",
    "    const char *target_name;  /* qemu_info_t.target_name */",
    "    int regsize;              /* bytes per register slot */",
    "    int big_endian;           /* 1 if the guest is big-endian */",
    "    int pc_index;             /* slot written from the instruction address */",
    "    int sp_index;             /* stack-pointer slot, or -1 */",
    "    const struct qira_reg_slot *regs;  /* registers read via the plugin API */",
    "    int n_regs;",
    "};",
    "",
  ]

  for a in arch.ALL_ARCHES:
    slots = [(name, i) for i, name in enumerate(a.plugin_register_names) if name is not None]
    cname = "QIRA_REGS_%s" % a.qemu_target
    if slots:
      body = ", ".join("{%s, %d}" % (_c_str(n), i) for n, i in slots)
      lines.append("static const struct qira_reg_slot %s[] = { %s };" % (cname, body))
    else:
      # mips exposes no registers through the plugin API; keep a valid (empty) array symbol.
      lines.append("static const struct qira_reg_slot %s[] = { {0, 0} };" % cname)
    lines.append("")

  lines.append("static const struct qira_arch_layout QIRA_ARCH_LAYOUTS[] = {")
  for a in arch.ALL_ARCHES:
    n = sum(1 for name in a.plugin_register_names if name is not None)
    sp = -1 if a.sp_index is None else a.sp_index
    lines.append(
      "    { %s, %d, %d, %d, %d, QIRA_REGS_%s, %d },"
      % (
        _c_str(a.qemu_target),
        a.register_size,
        int(a.big_endian),
        a.pc_index,
        sp,
        a.qemu_target,
        n,
      )
    )
  lines.append("};")
  lines.append("")
  lines.append(
    "#define QIRA_N_ARCH_LAYOUTS (int)(sizeof(QIRA_ARCH_LAYOUTS) / sizeof(QIRA_ARCH_LAYOUTS[0]))"
  )
  lines.append("")
  lines.append("#endif /* QIRA_ARCH_LAYOUT_H */")
  return "\n".join(lines) + "\n"


def main() -> int:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--check", action="store_true", help="fail if the committed header is stale")
  args = ap.parse_args()

  text = render()
  if args.check:
    try:
      with open(HEADER_PATH) as f:
        current = f.read()
    except OSError:
      current = ""
    if current != text:
      print("arch_layout.h is stale; run: python tools/gen_plugin_arch.py", file=sys.stderr)
      return 1
    return 0

  with open(HEADER_PATH, "w") as f:
    f.write(text)
  print("wrote %s" % HEADER_PATH)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
