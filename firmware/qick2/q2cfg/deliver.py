"""Deliver a finished QICK II build: the files the board tests load, with their checksums.

    q2.py deliver BUILD_DIR OUT_DIR [--force]

Copies the bitstream, .hwh, description, C header, constraints and reports from a build
directory (one `generate` wrote and Vivado finished), builds the conductor programs against
the build's q2_build.h (s2_test.hex when there is a conductor, s3_reset.hex when there is also
a readout, s3_avg.hex when there is an averager), and writes build.json with the `files` and `sha256` entries that
slab/board-tests/qick2/q2_harness.py checks before loading, plus the timing result. Refuses a
build whose timing was not met (BUILD_TIMING ... met in build.log) unless forced; a forced
delivery records it.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess

SW = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sw")
REPORTS = ("timing_summary.rpt", "utilization.rpt", "utilization_hier.rpt", "route_status.rpt",
           "cdc.rpt", "clock_interaction.rpt", "worst_paths.rpt")


class DeliverError(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def timing(build_dir):
    """(WNS, WHS, met) from the last BUILD_TIMING line of build.log, or None."""
    log = os.path.join(build_dir, "build.log")
    if not os.path.exists(log):
        return None
    m = None
    for line in open(log, errors="replace"):
        x = re.match(r"BUILD_TIMING WNS=(\S+) WHS=(\S+) (met|NOT_MET)", line)
        if x:
            m = x
    return (float(m.group(1)), float(m.group(2)), m.group(3) == "met") if m else None


def deliver(build_dir, out_dir, force=False, build_programs=True):
    info = json.load(open(os.path.join(build_dir, "build.json")))
    if info.get("kind") != "qick2":
        raise DeliverError(f"{build_dir}: build.json is not a QICK II build")
    n = info["name"].replace("-", "_")
    bit, hwh = os.path.join(build_dir, f"q2_{n}.bit"), os.path.join(build_dir, f"q2_{n}.hwh")
    for f in (bit, hwh):
        if not os.path.exists(f):
            raise DeliverError(f"{f} is missing: the build did not finish")
    t = timing(build_dir)
    if t is None:
        raise DeliverError(f"{build_dir}/build.log has no BUILD_TIMING line")
    if not t[2] and not force:
        raise DeliverError(f"timing not met (WNS {t[0]} ns, WHS {t[1]} ns): not delivered (--force to override)")
    os.makedirs(out_dir, exist_ok=True)
    desc_name = info["description"]
    copies = [os.path.basename(bit), os.path.basename(hwh), desc_name, "q2_build.h", "COMMIT"]
    copies += [os.path.basename(x) for x in glob.glob(os.path.join(build_dir, "*.xdc"))]
    copies += [r for r in REPORTS if os.path.exists(os.path.join(build_dir, r))]
    for f in copies:
        if os.path.exists(os.path.join(build_dir, f)):
            shutil.copy2(os.path.join(build_dir, f), os.path.join(out_dir, f))
    desc = json.load(open(os.path.join(build_dir, desc_name)))
    files = {"bit": os.path.basename(bit), "hwh": os.path.basename(hwh)}
    if build_programs and desc.get("conductor"):
        kb = str(desc["conductor"].get("memory_kb", 16))
        progs = [("s2_test", [])]
        if desc.get("readouts"):
            progs.append(("s3_reset", [f"-I{out_dir}"]))
        if desc.get("averagers"):
            progs.append(("s3_avg", [f"-I{out_dir}"]))
        for p, extra in progs:
            pre = os.path.join(out_dir, p)
            subprocess.run([os.path.join(SW, "build.sh"), pre, os.path.join(SW, p + ".c"), kb] + extra,
                           check=True, stdout=subprocess.DEVNULL)
            for ext in (".elf", ".bin"):
                if os.path.exists(pre + ext):
                    os.remove(pre + ext)
            files[p] = p + ".hex"
    out = dict(info)
    out["files"] = files
    out["sha256"] = {k: sha256(os.path.join(out_dir, v)) for k, v in files.items()}
    out["sha256"]["description"] = sha256(os.path.join(out_dir, desc_name))
    out["timing"] = dict(wns_ns=t[0], whs_ns=t[1], met=t[2], forced=bool(force and not t[2]))
    with open(os.path.join(out_dir, "build.json"), "w") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    with open(os.path.join(out_dir, "SHA256SUMS"), "w") as f:
        for k in sorted(files):
            f.write(f"{out['sha256'][k]}  {files[k]}\n")
        f.write(f"{out['sha256']['description']}  {desc_name}\n")
    return out
