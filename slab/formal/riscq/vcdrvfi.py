#!/usr/bin/env python3
"""Print the RVFI outputs (and extra signals whose names end in the given suffixes) at every
value change of a riscv-formal counterexample trace.vcd. Usage: vcdrvfi.py trace.vcd [suffix ...]"""
import sys, re
fn = sys.argv[1]; extra = sys.argv[2:]
ids = {}; scope = []; vals = {}; t = None; rows = []
want = re.compile(r'^rvfi_testbench\.wrapper\.rvfi_(valid|order|insn|trap|rs1_addr|rs2_addr|rs1_rdata|rs2_rdata|rd_addr|rd_wdata|pc_rdata|pc_wdata|mem_addr|mem_rmask|mem_wmask|mem_rdata|mem_wdata)$')
def name_ok(n):
    return want.match(n) or any(n.endswith(e) for e in extra)
with open(fn) as f:
    for line in f:
        p = line.split()
        if not p: continue
        if p[0] == '$scope': scope.append(p[2])
        elif p[0] == '$upscope': scope.pop()
        elif p[0] == '$var':
            n = '.'.join(scope + [p[4]])
            if name_ok(n): ids.setdefault(p[3], []).append(n)
        elif p[0].startswith('#'):
            if t is not None: rows.append((t, dict(vals)))
            t = int(p[0][1:])
        elif p[0][0] == 'b' and len(p) == 2 and p[1] in ids:
            for n in ids[p[1]]: vals[n] = int(p[0][1:].replace('x','0'), 2)
        elif p[0][0] in '01' and p[0][1:] in ids:
            for n in ids[p[0][1:]]: vals[n] = int(p[0][0])
    rows.append((t, dict(vals)))
for i, (t, v) in enumerate(rows):
    s = ' '.join(f"{k.split('.')[-1].replace('rvfi_','')}={v[k]:x}" for k in sorted(v) if v.get('rvfi_testbench.wrapper.rvfi_valid') or not k.startswith('rvfi_testbench.wrapper.rvfi_') or k.endswith('valid'))
    print(f"t={t}: {s}")
