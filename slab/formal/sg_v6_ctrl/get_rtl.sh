#!/bin/bash
# Extract the two versions of ctrl_sg_v6.sv from git into rtl/, renamed so both can be loaded
# together: ctrl_sg_v6_orig (upstream b2abda7b) and ctrl_sg_v6_fix (84d0fd661, branch
# feat/fw-sg-v6-short-pulse). The RTL itself is not changed, only the module name.
set -e
cd "$(dirname "$0")"
ORIG=${ORIG:-b2abda7b8}
FIX=${FIX:-84d0fd661}
P=firmware/ip/axis_signal_gen_v6/src/ctrl_sg_v6.sv
mkdir -p rtl
git show "$ORIG:$P" | sed 's/^module ctrl_sg_v6 /module ctrl_sg_v6_orig /' > rtl/ctrl_sg_v6_orig.sv
git show "$FIX:$P"  | sed 's/^module ctrl_sg_v6 /module ctrl_sg_v6_fix /'  > rtl/ctrl_sg_v6_fix.sv
grep -c '^module ctrl_sg_v6_\(orig\|fix\) ' rtl/*.sv
