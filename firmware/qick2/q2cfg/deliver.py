"""Deliver a finished QICK II build: the files the board tests load, with their checksums.

    q2.py deliver BUILD_DIR OUT_DIR [--force]

Copies the bitstream, .hwh, description, C header, constraints and reports from a build
directory (one `generate` wrote and Vivado finished), builds the conductor programs against
the build's q2_build.h (s2_test.hex when there is a conductor, s3_reset.hex and s3_shots.hex when
there is also a readout, s3_avg.hex, s3_sweep.hex, s3_rows.hex and s3_rbseq.hex when there is an averager), and writes build.json with the `files` and `sha256` entries that
slab/board-tests/qick2/q2_harness.py checks before loading, plus the timing result. Refuses a
build whose timing was not met (BUILD_TIMING ... met in build.log, no violation in bus_skew.rpt) unless forced; a forced
delivery records it.

    q2.py deliver --add-programs DELIVERY OUT_DIR

copies an existing delivery to a new directory byte for byte and adds the conductor programs it
lacks (built against its own q2_build.h); the programs it has are kept as they are, and the
bitstream and .hwh are checked against the checksums it recorded. build.json then names the
delivery it came from (`from_delivery`).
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
           "cdc.rpt", "clock_interaction.rpt", "worst_paths.rpt", "bus_skew.rpt")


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
        x = re.match(r"BUILD_TIMING (?:SKEW_VIOLATED=\d+ )?WNS=(\S+) WHS=(\S+) (met|NOT_MET)", line)
        if x:
            m = x
    return (float(m.group(1)), float(m.group(2)), m.group(3) == "met") if m else None


def bus_skew(build_dir):
    """Constraints bus_skew.rpt lists as violated, or None without the report (older builds)."""
    p = os.path.join(build_dir, "bus_skew.rpt")
    return open(p, errors="replace").read().count("(VIOLATED)") if os.path.exists(p) else None


def programs(desc, out_dir):
    """(name, extra flags) of the conductor programs an image with this description gets."""
    if not desc.get("conductor"):
        return []
    progs = [("s2_test", [])]
    if desc.get("stream") and any(((t.get("player") or {}).get("params") or {}).get("FRAMES") for t in desc["tones"]):
        progs.append(("s3_frames", [f"-I{out_dir}"]))
    if desc.get("readouts"):
        progs.append(("s3_reset", [f"-I{out_dir}"]))
        progs.append(("s3_shots", [f"-I{out_dir}"]))
    if desc["conductor"].get("stream"):
        progs.append(("s3_stream", [f"-I{out_dir}"]))
    if desc.get("bits"):
        progs.append(("s3_bits", [f"-I{out_dir}"]))
    if desc.get("averagers"):
        progs.append(("s3_avg", [f"-I{out_dir}"]))
        progs.append(("s3_sweep", [f"-I{out_dir}"]))
        progs.append(("s3_rows", [f"-I{out_dir}"]))
        progs.append(("s3_rbseq", [f"-I{out_dir}"]))
    return progs


def build_program(desc, out_dir, p, extra):
    kb = str(desc["conductor"].get("memory_kb", 16))
    pre = os.path.join(out_dir, p)
    subprocess.run([os.path.join(SW, "build.sh"), pre, os.path.join(SW, p + ".c"), kb] + extra,
                   check=True, stdout=subprocess.DEVNULL)
    for ext in (".elf", ".bin"):
        if os.path.exists(pre + ext):
            os.remove(pre + ext)
    return p + ".hex"


def write_sums(out_dir, out, files, desc_name):
    with open(os.path.join(out_dir, "build.json"), "w") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    with open(os.path.join(out_dir, "SHA256SUMS"), "w") as f:
        for k in sorted(files):
            f.write(f"{out['sha256'][k]}  {files[k]}\n")
        f.write(f"{out['sha256']['description']}  {desc_name}\n")


def add_programs(src, out_dir):
    """Copy delivery src to out_dir (which must not exist) and add the programs it lacks."""
    info = json.load(open(os.path.join(src, "build.json")))
    if os.path.exists(out_dir):
        raise DeliverError(f"{out_dir} exists")
    for k in ("bit", "hwh"):
        if sha256(os.path.join(src, info["files"][k])) != info["sha256"][k]:
            raise DeliverError(f"{src}: {info['files'][k]} does not match its recorded checksum")
    shutil.copytree(src, out_dir, copy_function=shutil.copy2)
    desc_name = info["description"]
    desc = json.load(open(os.path.join(out_dir, desc_name)))
    files = dict(info["files"])
    added = []
    for p, extra in programs(desc, out_dir):
        if p not in files:
            files[p] = build_program(desc, out_dir, p, extra)
            added.append(p)
    out = dict(info)
    out["files"] = files
    out["sha256"] = dict(info["sha256"])
    for p in added:
        out["sha256"][p] = sha256(os.path.join(out_dir, files[p]))
    out["from_delivery"] = dict(name=os.path.basename(os.path.normpath(src)), added=added)
    write_sums(out_dir, out, files, desc_name)
    return out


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
    skew = bus_skew(build_dir)
    if skew and not force:
        raise DeliverError(f"bus skew not met ({skew} constraints): not delivered (--force to override)")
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
    if build_programs:
        for p, extra in programs(desc, out_dir):
            files[p] = build_program(desc, out_dir, p, extra)
    out = dict(info)
    out["files"] = files
    out["sha256"] = {k: sha256(os.path.join(out_dir, v)) for k, v in files.items()}
    out["sha256"]["description"] = sha256(os.path.join(out_dir, desc_name))
    out["timing"] = dict(wns_ns=t[0], whs_ns=t[1], met=t[2], forced=bool(force and (skew or not t[2])),
                         bus_skew_violations=skew)
    write_sums(out_dir, out, files, desc_name)
    return out
