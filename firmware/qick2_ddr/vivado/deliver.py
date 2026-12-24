#!/usr/bin/env python3
"""deliver.py BUILD_DIR OUT_DIR: check a finished DDR4 benchmark build and package it for the board.

Refuses the build unless setup, hold, pulse width and every bus-skew bound are met, the design is
fully routed, and the memory controller's settings in the .hwh equal the reference (hash below).
Writes OUT_DIR/delivery (what the test checks before it runs) and OUT_DIR/serve: image.bit,
image.hwh, bundle.tgz, entries.json and manifest.json for the board server.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path[:0] = [os.path.join(REPO, "firmware", "qick2"), os.path.join(REPO, "slab", "board-tests", "qick2")]
import make_serve_bundle as M  # noqa: E402
from q2cfg.deliver import sha256  # noqa: E402

N = "q2_ddr_bench"
# what the stock ZCU216 images use (the test and the note rest on these)
DDR = {"C0.DDR4_TimePeriod": "750", "C0.DDR4_DataWidth": "32", "C0.DDR4_MemoryPart": "MT40A1G8WE-075E",
       "C0.DDR4_CasLatency": "18", "C0.DDR4_CasWriteLatency": "14", "C0.DDR4_Clamshell": "true",
       "C0.DDR4_AxiDataWidth": "256", "C0.DDR4_AxiAddressWidth": "32", "C0.DDR4_AxiArbitrationScheme": "RD_PRI_REG",
       "C0.DDR4_Mem_Add_Map": "ROW_COLUMN_BANK", "C0.DDR4_Ordering": "Normal", "C0.DDR4_AutoPrecharge": "false",
       "C0.DDR4_AxiNarrowBurst": "false"}


def checks(b):
    rpt = lambda f: open(os.path.join(b, f), errors="replace").read()
    t = rpt("timing_summary.rpt")
    m = re.search(r"WNS\(ns\).*?\n[ -]+\n\s*(.+)", t)
    f = m.group(1).split()                  # WNS TNS fails total WHS THS fails total WPWS TPWS fails total
    out = dict(wns_ns=float(f[0]), whs_ns=float(f[4]), wpws_ns=float(f[8]), failing=int(f[2]) + int(f[6]) + int(f[10]))
    sk = [float(x) for x in re.findall(r"^.*\b(?:Slow|Fast)\s+-?[\d.]+\s+-?[\d.]+\s+(-?[\d.]+)\s*$",
                                       rpt("bus_skew.rpt").split("\n2. Bus Skew Report Per Constraint\n-")[0], re.M)]
    out["bus_skew_slack_ns"], out["bus_skew_bounds"] = (min(sk) if sk else None), len(sk)
    route = rpt("route_status.rpt")
    err = re.search(r"# of nets with routing errors\.*\s*:\s*(\d+)", route)
    out["routing_errors"] = int(err.group(1)) if err else None
    s = rpt(N + ".hwh")
    i = s.find('MODTYPE="ddr4"')
    par = dict(re.findall(r'<PARAMETER NAME="([^"]*)" VALUE="([^"]*)"', s[s.rfind("<MODULE", 0, i):s.find("</MODULE>", i)]))
    out["ddr4_differs"] = {k: par.get(k) for k, v in DDR.items() if par.get(k) != v}
    out["rf_converter"] = "usp_rf_data_converter" in s
    out["met"] = (min(out["wns_ns"], out["whs_ns"], out["wpws_ns"]) >= 0 and out["failing"] == 0 and bool(sk) and min(sk) >= 0
                  and out["routing_errors"] == 0 and not out["ddr4_differs"] and not out["rf_converter"])
    return out


def main(b, out):
    t = checks(b)
    print(json.dumps(t))
    if not t["met"]:
        sys.exit("not delivered: a bound is not met")
    info = json.load(open(os.path.join(b, "build.json")))
    # the commit is recorded only if it reproduces the build's inputs (the UID is their hash)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, os.path.join(HERE, "prepare.py"), os.path.join(tmp, "b")], check=True)
        now = json.load(open(os.path.join(tmp, "b", "build.json")))
    if now["uid"] != info["uid"] or now["source_dirty"]:
        sys.exit("not delivered: the committed sources are not what was built")
    info["source_commit"], info["source_dirty"] = now["source_commit"], False
    d, s = os.path.join(out, "delivery"), os.path.join(out, "serve")
    for x in (d, s):
        shutil.rmtree(x, ignore_errors=True)
        os.makedirs(x)
    files = dict(bit=N + ".bit", hwh=N + ".hwh")
    for f in list(files.values()) + [f for f in os.listdir(b) if f.endswith(".rpt")] + ["command.txt", "ddrb.xdc"]:
        shutil.copyfile(os.path.join(b, f), os.path.join(d, f))
    info.update(files=files, sha256={k: sha256(os.path.join(d, f)) for k, f in files.items()}, timing=t)
    json.dump(info, open(os.path.join(d, "build.json"), "w"), indent=1, sort_keys=True)
    M.TESTS = ["q2ddr_bench"]
    M.main(d, s)
    e = json.load(open(os.path.join(s, "entries.json")))
    commit = subprocess.run(["git", "-C", REPO, "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True).stdout.strip()
    e["q2ddr_bench"].update(timeout_s=600, outputs=["*.json"], note="PL DDR4 benchmark (lab/qick2-ddr-bench %s), about 2 minutes" % commit)
    json.dump(e, open(os.path.join(s, "entries.json"), "w"), indent=1)
    man = dict(name="qick2-ddr-bench", kind="other", bit="image.bit", hwh="image.hwh", bundle="bundle.tgz", entries=e,
               sha256={k: sha256(os.path.join(s, f)) for k, f in (("bit", "image.bit"), ("hwh", "image.hwh"), ("bundle", "bundle.tgz"))},
               note="PL DDR4 benchmark for QICK II streaming, UID %s; no RF converters" % info["uid"])
    json.dump(man, open(os.path.join(s, "manifest.json"), "w"), indent=1)
    print(json.dumps(man["sha256"], indent=1))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
