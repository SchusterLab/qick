#!/usr/bin/env python3
"""Make a qick-serve image (bit, hwh, bundle.tgz, entries.json, manifest.json) from a delivered QICK II build.

    make_serve_bundle.py DELIVERY OUTDIR [--keep=SECONDS]

The bundle holds the delivery (img/), this branch's board tests (board-tests/) and its QICK library
without the stock bitstreams (lib/qick), so the tests run on a board whatever library it has installed.
--keep: the process of q2seq and qexp stays that long between runs (keep_s; needs a board server that knows it, older ones refuse the bundle).
For an image with streams from the conductor it also holds the conductor programs of sw/ next to this file,
built for the image (board-tests/qick2/programs/<configuration hash>; needs the RISC-V GCC). Import on the board with:

    python3 -m qick.boardserver import-image NAME --bit OUTDIR/image.bit --hwh OUTDIR/image.hwh \
        --kind qick2 --bundle OUTDIR/bundle.tgz --entries OUTDIR/entries.json
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
TESTS = ["q2t00_identify", "q2t01_tone", "q2t02_overlap", "q2t03_conductor", "q2t04_feedback",
         "q2t05_avg", "q2t06_sweep", "q2t07_floor", "q2t08_startslip", "q2t09_qubit", "q2t10_phase",
         "q2t11_envelopes", "q2t12_chirp", "q2t13_frames", "q2t14_reset",
         "q2t15_rb", "q2t16_stress", "q2t17_stream",
         "q2t18_condstream", "q2t19_frames", "q2t20_bits", "q2t26_follow",
         "q2t21_rb", "q2t22_reset", "q2t23_readout", "q2t24_ef", "q2t25_until", "q2t27_qutrit", "q2t28_track", "q2t29_lanes", "q2t30_cal", "q2t31_trig", "q2t32_trains", "q2seq", "q2seqlog"]
PROGRAMS = ["s3_rbstream", "s3_rounds", "s3_until", "s3_track", "s3_lanes", "s3_cal", "s3_seq", "s3_seqlog"]   # sw/: of q2t21, q2t22 to 24, q2t25, q2t28, q2t29, q2t30 and q2seq
OUTPUTS = ["*.json", "*.npz", "*.png"]


def main(delivery, out, keep=0):
    delivery = os.path.realpath(delivery)                  # an archived delivery is a link; the board refuses links in a bundle
    info = json.load(open(os.path.join(delivery, "build.json")))
    os.makedirs(out, exist_ok=True)
    shutil.copy2(os.path.join(delivery, info["files"]["bit"]), os.path.join(out, "image.bit"))
    shutil.copy2(os.path.join(delivery, info["files"]["hwh"]), os.path.join(out, "image.hwh"))
    skip_lib = lambda p: p.endswith((".bit", ".hwh", ".pyc")) or "__pycache__" in p or "/docs/" in p
    commit = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    with tarfile.open(os.path.join(out, "bundle.tgz"), "w:gz") as t:
        t.add(delivery, "img")
        for d, arc in ((os.path.join(REPO, "slab", "board-tests"), "board-tests"),
                       (os.path.join(REPO, "qick_lib", "qick"), "lib/qick")):
            for root, dirs, files in os.walk(d):
                dirs[:] = [x for x in dirs if x not in ("__pycache__", "docs", "board-test-results", "mock")]
                for f in files:
                    p = os.path.join(root, f)
                    if not skip_lib(p) and not os.path.islink(p):
                        t.add(p, os.path.join(arc, os.path.relpath(p, d)), recursive=False)
        desc = json.load(open(os.path.join(delivery, info["description"])))
        if (desc.get("conductor") or {}).get("stream"):
            with tempfile.TemporaryDirectory() as tmp:
                for p in PROGRAMS:
                    subprocess.run(["bash", os.path.join(REPO, "firmware", "qick2", "sw", "build.sh"), os.path.join(tmp, p),
                                    os.path.join(HERE, "sw", p + ".c"), str(desc["conductor"]["memory_kb"]),
                                    "-I" + os.path.abspath(delivery)], check=True, stdout=subprocess.DEVNULL)
                    t.add(os.path.join(tmp, p + ".hex"), "board-tests/qick2/programs/%s/%s.hex" % (desc["cfg_hash"], p))
    entries = {}
    for name in TESTS:
        entries[name] = {"cmd": ["env", "PYTHONPATH={image}/lib", "BOARD=ZCU216", "{python}",
                                 "{image}/board-tests/qick2/%s.py" % name, "--image", "{image}/img", "--out", "{out}"],
                         "timeout_s": 3600, "outputs": OUTPUTS,
                         "note": "QICK II board test %s (source %s); add its arguments" % (name, commit[:9])}
    entries["qexp"] = dict(entries["q2seq"], note="labdev's sequence descriptions (--cfg-z TEXT; out.npz), source %s" % commit[:9])
    if keep:
        for name in ("q2seq", "qexp"):
            entries[name] = dict(entries[name], keep_s=keep)
    json.dump(entries, open(os.path.join(out, "entries.json"), "w"), indent=1)
    sha = lambda f: hashlib.sha256(open(os.path.join(out, f), "rb").read()).hexdigest()   # noqa: E731
    json.dump(dict(name=os.path.basename(os.path.abspath(out)), kind="qick2", bit="image.bit", hwh="image.hwh", bundle="bundle.tgz", entries=entries,
                   sha256=dict(bit=sha("image.bit"), hwh=sha("image.hwh"), bundle=sha("bundle.tgz")),
                   note="QICK II test image %s" % info["name"]), open(os.path.join(out, "manifest.json"), "w"), indent=1)
    print("wrote %s: image.bit, image.hwh, bundle.tgz (%d bytes), entries.json (%d entries), manifest.json"
          % (out, os.path.getsize(os.path.join(out, "bundle.tgz")), len(entries)))


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--keep=")]
    if len(a) != 2:
        sys.exit(__doc__)
    main(*a, keep=max([int(x[7:]) for x in sys.argv[1:] if x.startswith("--keep=")] or [0]))
