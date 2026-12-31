"""What the examples share: an image's description without a board, and measurements run in the emulator.

The image is setups/bf5.toml (ten tones, one readout). Its design files and conductor programs are generated once and kept in
$QICK2_EXAMPLES (default ~/.cache/qick2-examples). Needs the RISC-V compiler (firmware/qick2/sw/build.sh)."""
import glob
import json
import os
import subprocess
import sys
import tempfile

import numpy as np

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *[".."] * 4))
Q2 = os.path.join(REPO, "firmware", "qick2")
sys.path[:0] = [os.path.join(REPO, "qick_lib"), Q2]
CACHE = os.environ.get("QICK2_EXAMPLES", os.path.expanduser("~/.cache/qick2-examples"))


def image(name="bf5"):
    """(directory, description) of an image generated for the emulator: everything but the bitstream."""
    from q2cfg import deliver, gen, schema
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "setups", name + ".toml")))
    d = os.path.join(CACHE, "%s-%s" % (name, gen.cfg_hash(c)))
    if not os.path.exists(os.path.join(d, "done")):
        gen.generate(c, d, uid=1)
        desc = json.load(open(glob.glob(d + "/*.q2.json")[0]))
        for p, extra in deliver.programs(desc, d):
            deliver.build_program(desc, d, p, extra)
        open(os.path.join(d, "done"), "w").close()
    return d, json.load(open(glob.glob(d + "/*.q2.json")[0]))


def measure(cfgs, qubit):
    """Run sequence descriptions in the emulator, with a simulated qubit on the readout. Returns one dict of arrays per description."""
    d, _ = image()
    with tempfile.TemporaryDirectory() as t:
        cfg = os.path.join(t, "cfg.json")
        json.dump(cfgs, open(cfg, "w"))
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2seq.py"), "--image", d, "--dry-run", "--out", t,
                            "--cfg", cfg, "--fake", json.dumps(qubit)], capture_output=True, text=True,
                           env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
        if r.returncode:
            raise RuntimeError(r.stdout[-3000:] + r.stderr[-3000:])
        return [dict(np.load(os.path.join(t, "seq_%d.npz" % k))) for k in range(len(cfgs))]
