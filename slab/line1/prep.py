#!/usr/bin/env python3
"""Line 1 BASELINE (stock, same flow, only the PFB build fix) build preparation, adapted from lab/line1's;
line 1 (stock plus bug fixes) build preparation for the RF-board ZCU216 standard design.

Line 1 is upstream's qick_tprocv2_216_rfbv2_standard design as committed on this branch (upstream main
plus the feat/ fix branches, each a pull-request candidate), built with Vivado 2024.1. The only change
made here is the one the tool version needs: the block design's version check (2023.1 -> 2024.1),
written to new files beside the stock ones; the stock files are not touched.

    python3 slab/line1/prep.py <build dir>      (from the git checkout)

<build dir> gets a copy of firmware/ (git archive of HEAD) and in the project directory:
bd_2024-1.tcl, proj_2024.tcl, build.tcl, reports.tcl, polish.tcl, finish_build.py and build.json
(line, source commit, UID = first 4 bytes of sha256 of {"line": 1, "source_commit": ...}).
Then, inside the Vivado container, in that project directory:
    vivado -mode batch -source build.tcl -tclargs 0x<uid> [jobs]
"""
import datetime, hashlib, json, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent
repo = here.parent.parent
PROJ = "qick_tprocv2_216_rfbv2_standard"
out = Path(sys.argv[1]).resolve()
git = lambda *a: subprocess.run(["git", "-C", str(repo)] + list(a), check=True, capture_output=True, text=True).stdout.strip()
commit = git("rev-parse", "HEAD")
dirty = bool(git("status", "--porcelain", "--", "firmware", "slab/line1", "qick_lib"))
branches = [l.split()[3] for l in git("log", "--merges", "--format=%s", "upstream/main..HEAD").splitlines()
            if l.startswith("Line 1: merge ")]
out.mkdir(parents=True, exist_ok=True)
subprocess.run("git -C %s archive HEAD firmware | tar -x -C %s" % (repo, out), shell=True, check=True)
pd = out / "firmware" / "projects" / PROJ
bd = (pd / "bd_2023-1.tcl").read_text()
assert bd.count("set scripts_vivado_version 2023.1") == 1
(pd / "bd_2024-1.tcl").write_text(bd.replace("set scripts_vivado_version 2023.1", "set scripts_vivado_version 2024.1"))
pj = (pd / "proj.tcl").read_text()
assert pj.count('"$origin_dir/bd_2023-1.tcl"') == 1
(pd / "proj_2024.tcl").write_text(pj.replace('"$origin_dir/bd_2023-1.tcl"', '"$origin_dir/bd_2024-1.tcl"'))
for f in ("build.tcl", "reports.tcl", "polish.tcl", "finish_build.py"):
    (pd / f).write_text((here / f).read_text())
ident = json.dumps({"baseline": True, "line": 1, "source_commit": commit}, sort_keys=True, separators=(",", ":"))
uid = int.from_bytes(hashlib.sha256(ident.encode()).digest()[:4], "big")
info = dict(line=1, variant="line1-baseline", baseline=True, board="ZCU216", stock_design=PROJ, source_commit=commit,
            source_dirty=dirty, fix_branches=branches, date=datetime.date.today().isoformat(), vivado="2024.1",
            uid="0x%08X" % uid, uid_from=ident,
            note="baseline: upstream main's design with only the build fix feat/pfb-v4-vivado2024, none of the line-1 fixes; reference for the line-1 board run, not for use. uid is in the bitstream's USR_ACCESS only (readable over JTAG)")
(pd / "build.json").write_text(json.dumps(info, indent=1, sort_keys=True) + "\n")
print("line 1: %s, UID 0x%08X, fixes %s%s" % (pd, uid, branches, " (uncommitted changes)" if dirty else ""))
