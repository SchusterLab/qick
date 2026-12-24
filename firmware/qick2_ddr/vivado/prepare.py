#!/usr/bin/env python3
"""prepare.py BUILD_DIR: a self-contained build directory for the DDR4 benchmark image.

Copies the sources, cuts the PS and DDR4 controller settings out of the stock ZCU216 design, and
writes build.json with the UID (first 4 bytes of a sha256 over every input) that goes into the
bitstream. Prints the UID.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
STOCK = os.path.join(os.path.dirname(TOP), "projects", "qick_tprocv2_216_standard", "bd_2023-1.tcl")


def git(*a):
    return subprocess.run(["git", "-C", HERE] + list(a), capture_output=True, text=True, check=True).stdout.strip()


def main(out):
    os.makedirs(os.path.join(out, "hdl"))
    for f in sorted(os.listdir(os.path.join(TOP, "hdl"))):
        shutil.copy2(os.path.join(TOP, "hdl", f), os.path.join(out, "hdl", f))
    for f in ("shell.tcl", "build.tcl", "ddrb.xdc"):
        shutil.copy2(os.path.join(HERE, f), os.path.join(out, f))
    s = open(STOCK).read()
    for name, cell in (("ps.tcl", "zynq_ultra_ps_e_0"), ("ddr4.tcl", "ddr4_0")):
        m = re.search(r"(  set %s \[ create_bd_cell .*?\] \$%s\n)" % (cell, cell), s, re.S)
        with open(os.path.join(out, name), "w") as f:
            f.write("# cut from firmware/projects/qick_tprocv2_216_standard/bd_2023-1.tcl\n" + m.group(1))
    h = hashlib.sha256()
    for root, dirs, files in os.walk(out):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            h.update(os.path.relpath(p, out).encode() + b"\0" + open(p, "rb").read())
    uid = "0x%s" % h.hexdigest()[:8].upper()
    info = dict(kind="qick2-ddr-bench", name="qick2-ddr-bench", board="ZCU216", uid=uid,
                uid_from="sha256(build inputs)[:4]", date=datetime.date.today().isoformat(), vivado="2024.1",
                source_commit=git("rev-parse", "HEAD"), source_dirty=bool(git("status", "--porcelain", TOP)),
                registers=dict(uid=0x4_0037_0000, status=0x4_0038_0000, generator=0x4_0100_0000), readers=17)
    with open(os.path.join(out, "build.json"), "w") as f:
        json.dump(info, f, indent=1, sort_keys=True)
    print(uid)


if __name__ == "__main__":
    main(sys.argv[1])
