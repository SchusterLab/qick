"""Board test q2t28_track (frequency and charge-parity tracking): dry runs on a small image, with planted faults."""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
Q2, BT = os.path.join(REPO, "firmware", "qick2"), os.path.join(REPO, "slab", "board-tests", "qick2")
pytestmark = pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin/riscv-none-elf-gcc")), reason="no RISC-V GCC")
LINES = "--freq-q 1924 --ef-freq 1825 --ef-amp 0.2 --fh-freq 1713 --fh-amp 0.17 --hi-freq 1586 --hi-amp 0.14 --pi-amp 0.3 --max-amp 0.8 --sigma-ns 20 --window-ns 3000 --read-us 3.6 --woff-ns 400".split()


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    sys.path.insert(0, Q2)
    from q2cfg import gen, schema
    d = tmp_path_factory.mktemp("q") / "img"
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1-branch.toml")))
    gen.generate(c, str(d), uid=1)
    return str(d)


def dry(image, tmp_path, *args):
    r = subprocess.run([sys.executable, os.path.join(BT, "q2t28_track.py"), "--image", image, "--dry-run", "--out", str(tmp_path / "o")] + LINES + list(args),
                       capture_output=True, text=True, timeout=900, env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
    return r.returncode, r.stdout + r.stderr


def test_levels_slope_split(image, tmp_path):
    rc, out = dry(image, tmp_path, "--stages", "levels", "slope", "split", "--shots-log", "2000")
    assert rc == 0 and "FAIL" not in out and out.count("emulator, ") == 12, out[-3000:]


def test_tracking_helps(image, tmp_path):
    """The planted wander goes, the planted jump rate and splitting come back (checks of the test itself in a dry run)."""
    rc, out = dry(image, tmp_path, "--stages", "freq", "--passes", "2", "--shots-log", "2500")
    assert rc == 0 and "ok    tracking keeps the contrast longer" in out, out[-3000:]
    rc, out = dry(image, tmp_path, "--stages", "parity", "steer", "--parity-runs", "3", "--passes", "2", "--shots-log", "3000")
    assert rc == 0 and "ok    the planted jump rate comes back" in out and "ok    the tracked parity gives more contrast" in out, out[-3000:]


@pytest.mark.parametrize("fault, stage", [("order", "levels"), ("sign", "freq")])
def test_planted_faults_are_seen(image, tmp_path, fault, stage):
    rc, out = dry(image, tmp_path, "--stages", stage, "--passes", "1", "--shots-log", "600", "--dry-fault", fault)
    assert rc != 0 and "FAIL  emulator" in out, out[-3000:]
