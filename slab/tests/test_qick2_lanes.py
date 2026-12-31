"""Board test q2t29_lanes (several qubits at once, each with its own sequences): dry runs on the 12-qubit BF1 image with made-up qubits, and planted faults."""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
Q2, BT = os.path.join(REPO, "firmware", "qick2"), os.path.join(REPO, "slab", "board-tests", "qick2")
pytestmark = pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin/riscv-none-elf-gcc")), reason="no RISC-V GCC")


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    sys.path.insert(0, Q2)
    from q2cfg import gen, schema
    d = tmp_path_factory.mktemp("q") / "img"
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "setups", "bf1-four-chips.toml")))
    gen.generate(c, str(d), uid=1)
    lanes = [dict(name="c%dq%d" % (a, b), tone="chip%d.q%d" % (a, b), readout="chip%d.r%d" % (a, b), f_q=3000.0 + 100 * a + 210 * b, pi_amp=0.2, sigma_ns=[40, 80, 160][b], drag_ns=0.0,
                  f_r=6600.0 + 100 * b, amp_r=0.03, read_us=2.0 + 5 * b, woff_ns=400, window_ns=1600 + 5000 * b, t1_us=60.0 + 20 * a, t2_us=12.0 + 4 * b, t2e_us=30.0 + 8 * a,
                  fake_df_khz=4.0 * (a - 2), dac_att=[6, 0], adc_att=20) for a in (1, 2, 3, 4) for b in (0, 1, 2)]
    (d / "lanes.json").write_text(json.dumps(dict(lanes=lanes)))
    return str(d)


def dry(image, tmp_path, *args):
    r = subprocess.run([sys.executable, os.path.join(BT, "q2t29_lanes.py"), "--image", image, "--dry-run", "--out", str(tmp_path / "o"), "--lanes", os.path.join(image, "lanes.json"),
                        "--zone", "1", "--max-amp", "1"] + list(args), capture_output=True, text=True, timeout=600, env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
    return r.returncode, r.stdout + r.stderr


def test_twelve_at_once(image, tmp_path):
    """Pulse by pulse in the emulator, and every planted T1, T2*, offset, echo and gate error comes back."""
    rc, out = dry(image, tmp_path, "--emulate", "2", "--runs", "12")
    assert rc == 0 and "FAIL" not in out and out.count("comes back") == 60 and out.count("ok    emulator") == 3, out[-4000:]


@pytest.mark.parametrize("fault", ["swap", "delay"])
def test_planted_faults_are_seen(image, tmp_path, fault):
    rc, out = dry(image, tmp_path, "--only", "c1q0", "c4q1", "--emulate", "1", "--runs", "40", "--dry-fault", fault)
    assert rc == 1 and "FAIL  c1q0: planted t1 comes back" in out, out[-4000:]


def test_refusals(image, tmp_path):
    """Too much amplitude on one DAC; too little time for the commands."""
    rc, out = dry(image, tmp_path, "--max-amp", "0.5")
    assert rc != 0 and "above the limit" in out and "Traceback" not in out
    rc, out = dry(image, tmp_path, "--relax-us", "20")
    assert rc != 0 and "--relax-us: at least" in out


def test_judge_of_a_real_run():
    """The check of a run on hardware (a dry run does not reach it): a good run passes, a window at a wrong time is named."""
    from types import SimpleNamespace
    import numpy as np
    sys.path.insert(0, BT)
    import q2t29_lanes as LN
    lst = dict(seq=np.zeros((1, 3), int), gap=np.array([0, 5000, 7000]))
    lane = SimpleNamespace(name="q", tones=[dict(name="drive"), dict(name="read")], planned=lambda _: [6, 3])
    rows = [dict(tag=0x4000 | i, A=100 + a, late=False, overlap=False) for i, a in enumerate((0, 2500, 6000))]
    snaps = [[dict(pulses=6), dict(pulses=3)]]
    assert LN.judge([lane], lst, [rows], snaps, [], LN.S1.END | 3, 0.55) == []
    rows[2]["A"] += 1
    assert LN.judge([lane], lst, [rows], snaps, [], LN.S1.END | 3, 0.55) == ["q: windows not at their times"]


def test_gaps_and_half_pi_gates_only(image, tmp_path):
    """RB with a rest after every gate, and without 180 degree gates: identities still, and the planted gate error comes back."""
    sys.path.insert(0, BT)
    import q2t21_rb as RB
    h = RB.halves(RB.cliffords())
    assert h[0][h[0] != RB.NONE].min() > 1 and (RB.net_clifford(h[0], h) == range(24)).all()
    L = json.load(open(os.path.join(image, "lanes.json")))["lanes"]
    f = tmp_path / "l.json"
    f.write_text(json.dumps(dict(lanes=[dict(L[0], gap_ns=40, pi_phase_deg=0.3), dict(L[3], half_only=True), dict(L[6], gap_ns=20, half_only=True)])))
    rc, out = dry(image, tmp_path, "--lanes", str(f), "--exp", "rb", "--emulate", "2", "--runs", "40")
    assert rc == 0 and out.count("planted rb comes back") == 3, out[-4000:]
