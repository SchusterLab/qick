#!/bin/bash
# Generate the RISC-Q conductor core with RVFI outputs (rq_np_zicond_mulreg_rvfi.v) and without
# (rq_np_zicond_mulreg.v, the configuration as measured). Needs git, JDK 21 and mill 1.1.0 (mill
# fetches the JDK itself). Usage: gen_rtl.sh WORKDIR   (clones RISC-Q into WORKDIR/riscq)
# Run from a checkout of the lab/riscq-formal branch.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
PATCHES=$(cd "$HERE/../../conductor/riscq-patches" && pwd)
mkdir -p "$1"; W=$(cd "$1" && pwd)
if [ ! -d "$W/riscq" ]; then
  git clone https://github.com/Wu-Quantum-Application-System-Group/RISC-Q.git "$W/riscq"
  git -C "$W/riscq" checkout 243d814dc2bdb323dbca891f6c6a263d18ab853f
  git -C "$W/riscq" submodule update --init
  git -C "$W/riscq" apply "$PATCHES"/000[1-4]-*.patch
fi
cp "$HERE/RvfiPlugin.scala" "$W/riscq/src/riscq/riscv/test/"
cd "$W/riscq"
CONDUCTOR_ONLY=rq_np_zicond_mulreg CONDUCTOR_OUT=conductor_rtl mill runMain riscq.conductor.ConductorGen
CONDUCTOR_OUT=conductor_rtl mill runMain riscq.riscv.test.RvfiGen
sha256sum conductor_rtl/rq_np_zicond_mulreg.v conductor_rtl/rq_np_zicond_mulreg_rvfi.v
