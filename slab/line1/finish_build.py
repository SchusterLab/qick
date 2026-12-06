#!/usr/bin/env python3
"""Complete build.json after a build: timing, utilisation, recipe, sha256 of .bit and .hwh.

    python3 finish_build.py <outdir> --bit X.bit --hwh X.hwh --timing T.rpt --util U.rpt [--recipe "..."]

<outdir>/build.json must exist (make_bd.py --info). The .bit and .hwh are copied
to <outdir> unless they are already there.
"""
import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("outdir")
ap.add_argument("--bit", required=True)
ap.add_argument("--hwh", required=True)
ap.add_argument("--timing", required=True, help="report_timing_summary output")
ap.add_argument("--util", required=True, help="report_utilization output")
ap.add_argument("--recipe", default="")
ap.add_argument("--name", default=None, help="base name for the copied .bit/.hwh (default: keep)")
a = ap.parse_args()

out = Path(a.outdir)
info = json.loads((out / "build.json").read_text())
files = {}
for kind in ("bit", "hwh"):
    srcf = Path(getattr(a, kind))
    dst = out / ((a.name + "." + kind) if a.name else srcf.name)
    if srcf.resolve() != dst.resolve():
        shutil.copyfile(srcf, dst)
    files[kind] = dict(file=dst.name, sha256=hashlib.sha256(dst.read_bytes()).hexdigest())

t = Path(a.timing).read_text()
# "Design Timing Summary" table: WNS TNS ... WHS THS ... WPWS TPWS ...
m = re.search(r"WNS\(ns\)\s+TNS\(ns\).*?\n\s*-+.*?\n\s*(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)", t, re.S)
timing = dict(wns_ns=float(m.group(1)), tns_ns=float(m.group(2)), setup_failing_endpoints=int(m.group(3)),
              whs_ns=float(m.group(5)), ths_ns=float(m.group(6)), hold_failing_endpoints=int(m.group(7)),
              wpws_ns=float(m.group(9)),
              met="All user specified timing constraints are met" in t)

u = Path(a.util).read_text()
util = {}
for label, key in (("CLB LUTs", "lut"), ("CLB Registers", "ff"), ("Block RAM Tile", "bram_tile"),
                   ("URAM", "uram"), ("DSPs", "dsp")):
    m = re.search(r"^\|\s*%s\s*\|\s*([\d.]+)\s*\|\s*\d+\s*\|\s*\d+\s*\|\s*(\d+)\s*\|\s*([\d.]+)\s*\|" % re.escape(label), u, re.M)
    if m:
        util[key] = dict(used=float(m.group(1)), available=int(m.group(2)), percent=float(m.group(3)))

info.update(files=files, timing=timing, utilization=util)
if a.recipe:
    info["recipe"] = a.recipe
(out / "build.json").write_text(json.dumps(info, indent=1, sort_keys=True) + "\n")
print(json.dumps(dict(files=files, timing=timing, utilization=util), indent=1))
