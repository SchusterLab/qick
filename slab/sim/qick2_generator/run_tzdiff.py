"""Differential check of the drop-in datapath (sg_b_top + cand_gen_core) against an earlier
commit: tb_tzdiff.sv runs both on the same stimulus (dense tProc time-zero edges, wave words
in the same clocks, phase resets, periodic words, empty-FIFO gaps, resets, some right after a
time-zero edge) and compares every output word in every clock.

    python run_tzdiff.py WORKDIR [REF]      # REF: git commit of the reference (default c2015d2a,
                                            #      the RTL before the step-2 timing changes)
Prints the bench's TZDIFF line; WORKDIR is then the TZ_WORK of mut_step2.py.
"""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.normpath(f"{here}/../../..")
# TZF=1 in the environment: the new sg_b_top with TZ_FLAG = 1 (zero flag from the bench)
TZG = "-generic_top TZF=%d" % int(os.environ.get("TZF", "0"))
work = os.path.abspath(sys.argv[1]); ref = sys.argv[2] if len(sys.argv) > 2 else "c2015d2a"
os.makedirs(work, exist_ok=True)
fw = f"{repo}/firmware"; src = f"{fw}/ip/axis_sg_b_v1/src"; v6 = f"{fw}/ip/axis_signal_gen_v6/src"
for p in [f"{src}/cand_gen_pkg.sv", f"{src}/cand_gen_core.sv", f"{src}/sg_b_top.sv", f"{src}/sg_b_envmem.sv",
          f"{fw}/hdl/fifo_xpm.sv", f"{fw}/hdl/fifo_dc_axi_xpm.sv", f"{v6}/data_writer.vhd", f"{v6}/synchronizer_n.vhd",
          f"{here}/tb_tzdiff.sv"]:
    t = open(p).read()
    if p.endswith(".sv") and "`timescale" not in t:
        t = "`timescale 1ns/1ps\n" + t
    open(f"{work}/{os.path.basename(p)}", "w").write(t)
def old(path):
    return subprocess.run(["git", "-C", repo, "show", f"{ref}:{path}"], capture_output=True, text=True, check=True).stdout
t = old("firmware/ip/axis_sg_b_v1/src/sg_b_top.sv").replace("module sg_b_top #", "module sg_b_top_old #", 1)
t = t.replace("\ncand_gen_core #", "\ncand_gen_core_old #", 1)
open(f"{work}/sg_b_top_old.sv", "w").write("`timescale 1ns/1ps\n" + t)
t = old("firmware/ip/axis_sg_b_v1/src/cand_gen_core.sv").replace("module cand_gen_core\n", "module cand_gen_core_old\n", 1)
open(f"{work}/cand_gen_core_old.sv", "w").write("`timescale 1ns/1ps\n" + t)
script = (f"set -e; cd {work}; xvhdl synchronizer_n.vhd data_writer.vhd > xvhdl.log 2>&1; "
          "xvlog -sv cand_gen_pkg.sv cand_gen_core.sv cand_gen_core_old.sv sg_b_envmem.sv fifo_xpm.sv "
          "fifo_dc_axi_xpm.sv sg_b_top.sv sg_b_top_old.sv tb_tzdiff.sv > xvlog.log 2>&1; "
          "xvlog $XILINX_VIVADO/data/verilog/src/glbl.v > glbl.log 2>&1; "
          "xelab -debug off -L xpm -L unisims_ver " + TZG + " tb_tzdiff glbl -s tb > xelab.log 2>&1; xsim tb -R > xsim.log 2>&1")
subprocess.run(["nice", "-n", "15", "/opt/xilinx/vivado-shell", "bash", "-c", script], check=True)
print("".join(l for l in open(f"{work}/xsim.log") if l.startswith(("TZDIFF", "MISMATCH"))), end="")
