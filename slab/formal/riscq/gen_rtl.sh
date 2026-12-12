#!/bin/bash
# Generate the RISC-Q conductor core with RVFI outputs (rq_np_zicond_mulreg_rvfi.v) and without
# (rq_np_zicond_mulreg.v). Needs git, JDK 21 and mill 1.1.0 (mill fetches the JDK itself).
# Usage: gen_rtl.sh WORKDIR [fix|orig]   (clones RISC-Q into WORKDIR/riscq-<variant>)
#   fix  (default): patches 0001-0006, the fixed core; RvfiPlugin.scala; out conductor_rtl/
#   orig:           patches 0001-0004, the core as measured; RvfiPlugin_pre0006.scala
# Run from a checkout of the lab/riscq-formal branch.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
PATCHES=$(cd "$HERE/../../conductor/riscq-patches" && pwd)
V=${2:-fix}
case $V in
  fix)  SET="0001 0002 0003 0004 0005 0006"; PLUGIN=RvfiPlugin.scala ;;
  orig) SET="0001 0002 0003 0004";           PLUGIN=RvfiPlugin_pre0006.scala ;;
  *) echo "variant must be fix or orig" >&2; exit 1 ;;
esac
mkdir -p "$1"; W=$(cd "$1" && pwd); R=$W/riscq-$V
if [ ! -d "$R" ]; then
  git clone https://github.com/Wu-Quantum-Application-System-Group/RISC-Q.git "$R"
  git -C "$R" checkout 243d814dc2bdb323dbca891f6c6a263d18ab853f
  git -C "$R" submodule update --init
  for n in $SET; do git -C "$R" apply "$PATCHES"/$n-*.patch; done
fi
cp "$HERE/$PLUGIN" "$R/src/riscq/riscv/test/RvfiPlugin.scala"
cd "$R"
CONDUCTOR_ONLY=rq_np_zicond_mulreg CONDUCTOR_OUT=conductor_rtl mill --no-daemon runMain riscq.conductor.ConductorGen
CONDUCTOR_OUT=conductor_rtl mill --no-daemon runMain riscq.riscv.test.RvfiGen
sha256sum conductor_rtl/rq_np_zicond_mulreg.v conductor_rtl/rq_np_zicond_mulreg_rvfi.v
