# Lab changes to the RISC-Q core (measurement copy)

The RISC-Q repository (MIT licence, "Copyright (c) 2026 RISC-Q contributors";
github.com/Wu-Quantum-Application-System-Group/RISC-Q) is not vendored here. These are
patches against its commit `243d814dc2bdb323dbca891f6c6a263d18ab853f` (2026-11-02), used
by the conductor measurements (`slab/notes/qick2-conductor-cores.md`). The patches keep
RISC-Q's licence; files they add carry the same MIT terms.

| Patch | What |
|---|---|
| 0001 | `RvTestSim`: `RISCQ_PREDICT=none|btb|full` selects the predictor set; an argument containing `/` is run as an ELF path; a store to 0x1000001C (the bench's DONE) ends a run; `RISCQ_MAXCYC` |
| 0002 | `riscq.conductor.ConductorGen`: writes the measured configurations (`rq_{pred,nopred}_{mul,nomul}.v`) |

Use (on a machine with the RISC-Q toolchain: JDK 21, mill 1.1.0, Verilator):

```bash
git clone https://github.com/Wu-Quantum-Application-System-Group/RISC-Q.git ext/riscq
cd ext/riscq && git checkout 243d814dc2bdb323dbca891f6c6a263d18ab853f && git submodule update --init
git apply ../../slab/conductor/riscq-patches/*.patch
CONDUCTOR_OUT=conductor_rtl mill runMain riscq.conductor.ConductorGen
```

Verilator 5.054 needs `SPINAL_VERILATOR_FLAGS="-Wno-UNOPTPUBLIC -Wno-fatal"` (and lz4/zlib
headers for the FST writer) for RISC-Q's SpinalSim benches; RVLS needs Spike from
SpinalHDL/riscv-isa-sim and builds without `-lboost_regex` (header-only boost).
