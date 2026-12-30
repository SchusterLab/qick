"""Board tests q2t21_rb (streamed randomized benchmarking) and q2t22_reset (reset decided in the drive player), without a
board: the planted error rate and excited fractions come back, and every planted fault fails the test."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
Q2, BT = os.path.join(REPO, "firmware", "qick2"), os.path.join(REPO, "slab", "board-tests", "qick2")
sys.path[:0] = [Q2, BT, os.path.join(REPO, "qick_lib")]
import q2_shots as S1  # noqa: E402
import q2t21_rb as RB  # noqa: E402
import q2t22_reset as RS  # noqa: E402
from q2_qubit import GCC_BIN  # noqa: E402

needs_gcc = pytest.mark.skipif(not os.path.exists(os.path.join(GCC_BIN, "riscv-none-elf-gcc")), reason="no RISC-V GCC")
COMMON = ["--max-amp", "0.8", "--pi-amp", "0.3"]


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    from q2cfg import gen, schema
    d = tmp_path_factory.mktemp("q") / "img"
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1-branch.toml")))
    gen.generate(c, str(d), uid=1)
    return str(d)


def dry(image, tmp_path, script, *args):
    """(exit code, {check: ok}, {measured: value}, output)"""
    r = subprocess.run([sys.executable, os.path.join(BT, script + ".py"), "--image", image, "--dry-run", "--out", str(tmp_path / "o")]
                       + COMMON + list(args), capture_output=True, text=True, timeout=900,
                       env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
    js = sorted((tmp_path / "o").glob(script + "*.json"))
    assert js, r.stdout[-3000:] + r.stderr[-3000:]
    j = json.load(open(js[-1]))
    return r.returncode, {c["name"]: c["ok"] for c in j["checks"]}, {k: v["value"] for k, v in j["measured"].items()}, r.stdout


# ------------------------------------------------------------------------------------------------ RB
def test_cliffords_exact():
    """24 different rotations, 1.83 gates each; the recovery undoes every sequence exactly (independent product)."""
    words, MUL, INV, gate = g = RB.cliffords()
    nat = RB.native()
    mats = []
    for w in words:
        m = np.eye(3, dtype=int)
        for x in w[w != RB.NONE]:
            m = nat[x] @ m
        mats.append(m)
    assert len({m.tobytes() for m in mats}) == 24 and (words != RB.NONE).sum() == 44
    assert all((mats[MUL[a, b]] == mats[b] @ mats[a]).all() for a in range(24) for b in range(24))
    assert (nat[2] @ [0, 0, 1]).tolist() == [0, -1, 0] and (nat[3] @ [0, 0, 1]).tolist() == [1, 0, 0]       # X90: -y, Y90: +x
    for m in (1, 2, 7, 40):
        for s in RB.sequences(np.random.default_rng(m), m, 20, g):
            p = np.eye(3, dtype=int)
            for x in s:
                p = nat[x] @ p
            assert (p == np.eye(3)).all()


@pytest.mark.parametrize("slot,nseg,n", [(43, 1, 30), (43, 3, 4000), (300, 2, 350), (511, 1, 0)])
def test_sequence_encoding(slot, nseg, n):
    """The bytes hold every gate at its time, as the reference decoder of the streams reads them."""
    from qick.qick2 import stream as S
    step, per = RB.grid(slot)
    assert step < 256 and slot <= step * per < slot + per
    gates = np.random.default_rng(1).integers(0, 6, n)
    data, places = RB.encode(gates, step, per, nseg)
    assert S.check_segments(data) == nseg
    got, t0, length = [], 0, None
    for x in S.decode(data):
        if x[1] == "H":
            t0, length = t0 + (length or 0), x[3]
        elif x[1] == "R":
            got.append((t0 + x[3], x[2]))
    assert got == [(k * step * per, int(v)) for k, v in enumerate(gates)] and t0 + length == places * step


def test_fit_and_limit():
    """The fit's errors are honest, and the coherence limit is the average error of a decaying qubit."""
    g, rng, m = RB.cliffords(), np.random.default_rng(1), np.array([1, 10, 30, 60, 100, 200, 350, 600, 1000, 1600, 2500])
    for r in (4e-4, 3e-3):
        z = []
        for _ in range(60):
            f = RB.fit_decay(m, 0.5 + 0.48 * (1 - 2 * r) ** m + rng.normal(0, 0.014, len(m)), np.full(len(m), 0.014))
            z.append((f["r"] - r) / f["dr"])
        assert abs(np.mean(z)) < 0.4 and 0.7 < np.std(z) < 1.3
    assert RB.gate_error(RB.clifford_p(1.2e-3, g), g) == pytest.approx(1.2e-3, rel=1e-6)
    t, t1, t2 = 100.0, 50.0, 30.0                        # average over the six poles of the Bloch sphere
    d1, d2 = np.exp(-t / t1 / 1e3), np.exp(-t / t2 / 1e3)
    assert RB.gate_error_time(t, t1, t2) == pytest.approx(1 - np.mean([(1 + d2) / 2] * 4 + [1, d1]), rel=1e-9)


@needs_gcc
def test_rb_dry_run(image, tmp_path):
    rc, ok, meas, out = dry(image, tmp_path, "q2t21_rb", "--idle-ns", "80", "--fake-gate-error", "0.0015")
    assert rc == 0, out[-3000:]
    assert sum("the planted error per gate comes back" in k for k in ok) == 2 and "coherence limit" in out
    assert any("emulator: one shot of each of 24 rows" in k for k in ok)
    c, e = meas["idle sets: error per gate at zero time, and per us of time"][0]
    assert abs(c - 0.0015) < 3 * e


@needs_gcc
@pytest.mark.parametrize("fault,what", [("swap", ("survival at length 0", "is resolved")), ("recovery", ("survival at length 0",)),
                                        ("missing", ("every pulse counted",))])
def test_rb_faults(image, tmp_path, fault, what):
    """Caught in the memory before anything plays, and again from what the qubit or the pulse counter shows."""
    rc, ok, _, out = dry(image, tmp_path, "q2t21_rb", "--seqs", "100", "--shots", "400", "--dry-fault", fault)
    assert rc == 1 and not ok["every sequence in the memory multiplies out to the identity"], out[-3000:]
    assert any(w in k and not v for k, v in ok.items() for w in what), out[-3000:]


@needs_gcc
def test_rb_own_gates(image, tmp_path):
    """A qubit whose Y drive is 10 % weak: bad with equal amplitudes, right with Y's own ones. Also gates further apart
    than one grid step, and an amplitude above a readout limit that was set is refused."""
    a = ["--seqs", "100", "--shots", "500", "--fake-y-gain", "0.9"]
    assert dry(image, tmp_path, "q2t21_rb", *a)[0] == 1
    rc, _, _, out = dry(image, tmp_path, "q2t21_rb", *a, "--spacing-ns", "450", "--gate", "y180", "0.33333", "90", "0",
                        "--gate", "y90", "0.166667", "90", "0.5", "--lengths", "1", "5", "10", "20", "40", "80", "160", "320", "600")
    assert rc == 0, out[-3000:]
    rc, _, _, out = dry(image, tmp_path, "q2t21_rb", "--amp-r", "0.3", "--max-amp-r", "0.22")
    assert rc not in (0, 1) and "readout limit" in out


# ------------------------------------------------------------------------------------------------ the flags of a run
def runner():
    seen = []
    res = SimpleNamespace(check=lambda name, ok, *a, **k: seen.append((bool(ok), str(a))) or bool(ok))
    board = SimpleNamespace(q2=None, desc=dict(clocks=dict(G_MHz=500.0), tones=[dict(name="drive"), dict(name="readout")]))
    st = SimpleNamespace(ro=dict(index=0), t_drv=dict(index=0), t_read=dict(index=1))
    return S1.Runner(board, None, res, st, [], []), seen


@pytest.mark.parametrize("change,word", [
    (None, None), (("snap", "late"), "late"), (("snap", "stale"), "stale"), (("snap", "underrun"), "underrun"), (("snap", "cmd_lost"), "cmd_lost"),
    (("snap", "overlap"), "overlap"), (("faults", "readout lost"), "readout lost"), (("time", 1), "planned time"), (("pulses", -1), "pulses"),
    (("mark", 0), "end mark"), (("drop", 0), "results")])
def test_any_flag_fails_the_run(change, word):
    r, seen = runner()
    rr = [dict(tag=k, A=100 * k, late=0, overlap=0) for k in range(3)]
    snaps = {0: dict(pulses=7), 1: dict(pulses=3)}
    plan, mark, faults = dict(tag=[0, 1, 2], t=[0, 200, 400], drive=lambda rr: 7, read=3), S1.END | 3, []
    kind = change and change[0]
    if kind == "snap":
        snaps[0][change[1]] = True
    elif kind == "faults":
        faults = [change[1]]
    elif kind == "time":
        rr[1]["A"] += 1
    elif kind == "pulses":
        snaps[0]["pulses"] -= 1
    elif kind == "mark":
        mark = S1.END | 2
    elif kind == "drop":
        rr = rr[:2]
    got = r.judge([3], plan, "run", mark, rr, snaps, faults)
    r.finish()
    if change is None:
        assert got is rr and all(s[0] for s in seen)
    else:
        assert got is None and not seen[0][0] and word in seen[0][1] and not seen[-1][0]


def test_clean_start_clears_the_lost_flag():
    """The readout's lost flag has its own clear bit: clean_start uses it, and stops when a flag stays."""
    import q2_harness as Q
    from qick.qick2 import top

    class Core:
        def __init__(self, stuck=False):
            self.lost, self.stuck = True, stuck
            self._ro = lambda ro: SimpleNamespace(write=self.write)

        def write(self, reg, v):
            if reg == top.RO_REGS["CTRL"] and v & 2 and not self.stuck:
                self.lost = False

        def ro_results(self, ro):
            return []

        def ro_status(self, ro):
            return dict(late=False, overlap=False, dropped=False, lost=self.lost, badcmd=False, template_race=False)

        def flags(self):
            return dict(ro0=self.lost)

        def clear_flags(self):
            pass
    res = SimpleNamespace(measure=lambda *a: None, check=lambda *a: True)
    S1.clean_start(SimpleNamespace(q2=Core()), res, 0)
    with pytest.raises(Q.Abort, match="do not clear"):
        S1.clean_start(SimpleNamespace(q2=Core(stuck=True)), res, 0)


# ------------------------------------------------------------------------------------------------ reset
@needs_gcc
def test_reset_dry_run(image, tmp_path):
    rc, ok, meas, out = dry(image, tmp_path, "q2t22_reset", "--read-us", "5", "--window-ns", "4000")
    assert rc == 0, out[-3000:]
    assert ok["the planted excited fractions come back in every row (4 errors, or 0.02 for decays inside the window)"]
    assert ok["emulator: one shot of each of 18 rows plays the pulses that the bits ask for, at their times"]
    assert 50 <= meas["emulator: shortest window end to conditional pulse"][0] <= 58          # 54 G on a board
    # the shortest latency: the pulse right after the decision
    rc, _, meas, out = dry(image, tmp_path, "q2t22_reset", "--ringdown-ns", "0", "--read-us", "2", "--window-ns", "1350", "--shots", "200", "--rounds", "2")
    assert rc == 0 and meas["window end to conditional pulse, used"][0] in (60, 61), out[-3000:]


@needs_gcc
@pytest.mark.parametrize("fault,what", [("inverted", "from g, 1 rounds"), ("missing", "every pulse counted"), ("ways", "every pulse counted")])
def test_reset_faults(image, tmp_path, fault, what):
    rc, ok, _, out = dry(image, tmp_path, "q2t22_reset", "--shots", "200", "--dry-fault", fault)
    assert rc == 1 and any(what in k and not v for k, v in ok.items()), out[-3000:]


@needs_gcc
def test_reset_decision_too_early(image, tmp_path):
    """A pulse sooner than the image can decide: the player's stale flag, seen in the emulator."""
    rc, ok, _, out = dry(image, tmp_path, "q2t22_reset", "--ringdown-ns", "0", "--read-us", "2", "--window-ns", "1350", "--shots", "100",
                         "--latency-g", "44")
    assert rc == 1 and not ok["the latency used is one the image can make"] and not ok["emulator: no late, stale, underrun or overlap flag"], out[-3000:]


def test_excited_weight():
    rng, z = np.random.default_rng(3), []
    for _ in range(100):
        x = np.where(rng.random(1000) < 0.03, 4, 0) + rng.normal(size=1000)
        w, d = RS.excited_weight(x, (0, 4), (1, 1))
        z.append((w - 0.03) / d)
    w, d = RS.excited_weight(rng.normal(size=100) * 0.5, (0, 8), (1, 1))        # nothing there: 0, and up to about 0.5 / n
    assert w == 0 and 0.003 < d < 0.008
    assert abs(np.mean(z)) < 0.4 and 0.7 < np.std(z) < 1.3


def test_play_on_the_simulated_registers(image):
    """Runner.play, which the dry runs do not use, through every register access of a run. The simulated conductor starts
    nothing, so the run must be refused for its missing results; windows put into the FIFO beforehand must be gone."""
    from qick.qick2 import top, top_fake
    from qick.qick2.player_emu import Tables
    desc = top.load_description(os.path.join(image, "g1-bfg1-branch.q2.json"))
    q2 = top.Qick2Core(top_fake.FakeWindow(desc), desc)
    seen = []
    res = SimpleNamespace(check=lambda n, ok, *a, **k: seen.append((ok, str(a))) or ok, measure=lambda *a: None)
    st = SimpleNamespace(ro=desc["readouts"][0], t_drv=desc["tones"][0], t_read=desc["tones"][1])
    tb = Tables(q2.player_cfg())
    tb.pulse(gain=1, dur=16)
    tb.block([(0, 0)], length=8)
    board = SimpleNamespace(q2=q2, desc=desc)
    q2.ro_template(0, 0, 1000, 0, 128)
    q2.ro_window(0, 0, 100000)
    S1.clean_start(board, res, 0)
    r = S1.Runner(board, SimpleNamespace(max_min=1), res, st, [0x13] * 8, [(0, tb, (), None), (1, tb, (), None)])
    plan = dict(tag=[1], t=[0], seconds=0.01, drive=lambda rr: 1, read=1)
    assert r.play([1, 1000], plan, "run") is None and "0 results, 1 planned" in seen[-1][1]


# ------------------------------------------------------------------------------------------------ three levels (--ef-freq)
def test_populations_from_tails():
    """The four tails give back g, e, f, the misread and the ef error from exact weights; the misread changes only the sum."""
    import q2_levels as LV
    m = LV.Rounds((0, 1), (1, 1), 1e9, 1e9, 0, 1, 0, 0, 0)
    for u, x in ((0, 0), (0.05, 0.1)):
        p = dict(e=0.2, f=0.11, misread=u, g_to_e=0, e_to_g=0, pi_error=0, pi_error_reset=0, ef_error=x)
        w = [m.patterns(p, dict(tail=LV.TAILS[t], policy=None, rounds=0), 0.5)[1] for t in ("none", "ge", "ef ge", "ge ef ge")]
        r = LV.populations(w, [0.01] * 4)
        assert np.allclose([r["g"], r["e"], r["f"], r["total"], r["x"]], [0.69, 0.2, 0.11, 1 - u, x], atol=1e-3)


def test_rounds_model_sums_to_one():
    import q2_levels as LV
    m = LV.Rounds((0, 4), (1, 1), 220, 110, 1, 3.5, 0.5, 0.4, 0.2)
    p = dict(e=0.2, f=0.1, misread=0.02, g_to_e=0.02, e_to_g=0.01, pi_error=0.01, pi_error_reset=0.03, ef_error=0.02)
    q, w = m.patterns(p, dict(tail=("ge",), policy=("ge", "ef"), rounds=4), 2.0)
    assert len(q) == 32 and abs(q.sum() - 1) < 1e-9 and q.min() > 0 and 0 < w < 1
    left, parts = m.budget(p, ("ge",), 1, 2.0)
    assert parts["f at rest (not moved by a ge pulse)"] > 0.08 and all(v > 0 for v in parts.values()) and left > 0.15


PLANTS = {"shelf": ["--fake-shelf", "0.12"], "misread": ["--fake-misread", "0.08"], "readout": ["--fake-up", "0.05", "--fake-down", "0.03"],
          "pulse": ["--fake-cond-error", "0.1"], "ef": ["--fake-shelf", "0.12", "--fake-ef-error", "0.08"], "overlap": ["--fake-separation", "3"]}


@needs_gcc
@pytest.mark.parametrize("plant", PLANTS)
def test_reset_mechanisms(image, tmp_path, plant):
    """Every mechanism planted alone comes back, and none of the others is blamed for it."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t22_reset", "--ef-freq", "4400", "--fake-thermal", "0.2", "--read-us", "5", "--window-ns", "4000",
                            *PLANTS[plant])
    assert rc == 0 and sum(k.startswith("planted:") for k in ok) == 8, out[-4000:]
    assert ok["emulator: one shot of each of 13 rows plays the pulses that the bits ask for, at their times"]
    b = meas["budget of one round from rest, plain reset"]
    assert abs(b["f at rest (not moved by a ge pulse)"]) < 0.02 or plant in ("shelf", "ef")


@needs_gcc
@pytest.mark.parametrize("plant", [["--fake-shelf", "0.12", "--fake-thermal", "0.2"], ["--fake-leak", "4e-4", "--fake-ef-error", "0.05"],
                                   ["--fake-misread", "0.08", "--fake-thermal", "0.2"]])
def test_rb_three_levels(image, tmp_path, plant):
    """Heating, leakage per gate, and a misread: the gate error, the leakage and the populations come back."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t21_rb", "--ef-freq", "4400", "--idle-ns", "80", "--lengths", "1", "60", "200", "600", "1000", "1600",
                            "2500", "--fake-gate-error", "2e-4", *plant)
    assert rc == 0 and sum("comes back" in k for k in ok) == 4 and ok["planted: misread"], out[-4000:]


# ------------------------------------------------------------------------------------------------ readout scan
SCAN = ["--ef-freq", "4400", "--fake-thermal", "0.2", "--fake-shelf", "0.08", "--fake-up", "0.012", "--fake-down", "0.01", "--windows-ns", "3500", "6500"]


@needs_gcc
def test_readout_scan(image, tmp_path):
    """Separation, driven transitions and populations come back at every point; the printed best is the table's first."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t23_readout", *SCAN, "--amps-r", "0.05", "0.1", "--shots", "2000", "--cycles", "10")
    assert rc == 0 and sum(k.startswith("planted:") for k in ok) == 6, out[-4000:]
    assert ok["emulator: one shot of each of 4 rows plays the pulses that the bits ask for, at their times"]
    t = meas["points, best first"]
    assert len(t) == 4 and [r["left"] for r in t] == sorted(r["left"] for r in t) and t[0]["amp"] == 0.1
    assert meas["best point"]["leftover"] == t[0]["left"] and meas["best point"]["window_ns"] == t[0]["window"]


@needs_gcc
def test_readout_scan_pulse_ends_early(image, tmp_path):
    """Window start and pulse end are scanned too: a pulse that ends before its window is played at that length, the window stays."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t23_readout", *SCAN[:-3], "--windows-ns", "3500", "--amps-r", "0.1", "--woffs-ns", "600", "1000",
                            "--read-extra-ns", "-250", "100", "--shots", "1000", "--cycles", "5")
    assert rc == 0 and "moved inside" not in out, out[-4000:]
    assert {(r["woff"], r["extra"], r["window"]) for r in meas["points, best first"]} == {(w, x, 3500.0) for w in (600.0, 1000.0) for x in (-250.0, 100.0)}


@needs_gcc
def test_readout_scan_f_near_g(image, tmp_path):
    """A readout that shows f near g: the f cloud is found there, and the reset is predicted to leave more than one with f at e."""
    left = []
    for i, shift in enumerate((("0", "0"), ("-3.5", "1"))):
        rc, ok, meas, out = dry(image, tmp_path / str(i), "q2t23_readout", *SCAN[:-3], "--windows-ns", "3500", "--amps-r", "0.1", "--fake-separation", "4.5",
                                "--fake-f-shift", *shift, "--shots", "2000", "--cycles", "10")
        assert rc == 0 and ok["planted: the f cloud lies where it was put"], out[-4000:]
        left.append(meas["best point"]["leftover"])
    assert left[1] > left[0] + 0.03


@needs_gcc
def test_readout_scan_two_levels(image, tmp_path):
    rc, ok, _, out = dry(image, tmp_path, "q2t23_readout", "--fake-thermal", "0.2", "--fake-up", "0.012", "--amps-r", "0.1", "--windows-ns", "3500", "--shots", "2000",
                         "--cycles", "10")
    assert rc == 0 and ok["planted: transitions g to e come back at every point"], out[-4000:]


@needs_gcc
def test_readout_scan_with_a_pulse_in_pieces(image, tmp_path):
    """20 us of readout are longer than the envelope memory: the pulse is played in pieces."""
    rc, _, _, out = dry(image, tmp_path, "q2t23_readout", "--windows-ns", "3500", "20000")
    assert rc == 0 and "do not fit" not in out, out[-3000:]


@needs_gcc
@pytest.mark.parametrize("args,what", [(["--amps-r", "0.1", "0.3", "--max-amp-r", "0.22"], "above the readout limit")])
def test_readout_scan_refuses(image, tmp_path, args, what):
    rc, _, _, out = dry(image, tmp_path, "q2t23_readout", *args)
    assert rc == 3 and what in out, out[-3000:]


# ------------------------------------------------------------------------------------------------ e-f pulse
def test_ef_pulse_equation():
    """On the line: sin^2 of half the angle, for one pulse and for five; off the line: the formula of a square pulse."""
    import q2t24_ef as EF
    env = np.exp(-0.5 * ((np.arange(640) - 319.5) / 160) ** 2)
    for n in (1, 5):
        for x in (0.3, 0.8, 1.0, 1.1):
            assert abs(EF.p_flip(env, 672, n, x, 0.0, 1.0) - np.sin(n * np.pi * x / 2) ** 2) < 1e-9
    d = 0.7 / 640                                              # cycles per sample
    w, dd = np.pi, 2 * np.pi * 0.7
    assert abs(EF.p_flip(np.ones(640), 640, 1, 1.0, d, 1.0) - w ** 2 / (w ** 2 + dd ** 2) * np.sin(np.hypot(w, dd) / 2) ** 2) < 1e-9


@needs_gcc
@pytest.mark.parametrize("plant", [["--fake-ef-scale", "1.2", "--fake-ef-df", "0.4"], ["--fake-ef-scale", "0.85", "--fake-ef-df", "-0.7"]])
def test_ef_calibration(image, tmp_path, plant):
    rc, ok, meas, out = dry(image, tmp_path, "q2t24_ef", "--ef-freq", "4400", "--fake-thermal", "0.2", "--fake-shelf", "0.08", *plant)
    assert rc == 0 and ok["planted: amplitude comes back"] and ok["planted: frequency comes back"], out[-4000:]
    assert ok["emulator: one shot of each of 27 rows plays the pulses that the bits ask for, at their times"]


@needs_gcc
def test_fh_calibration(image, tmp_path):
    rc, ok, meas, out = dry(image, tmp_path, "q2t24_ef", "--ef-freq", "4400", "--fh-freq", "4290", "--fh-amp", "0.2", "--fake-thermal", "0.2", "--fake-shelf",
                            "0.08", "--fake-h", "0.04", "--fake-ef-scale", "0.9", "--fake-ef-df", "0.5")
    assert rc == 0 and ok["planted: amplitude comes back"] and ok["planted: frequency comes back"] and meas["fh pi pulse"], out[-4000:]


@needs_gcc
def test_hi_calibration(image, tmp_path):
    """One level higher: a line with two values comes back with its split."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t24_ef", "--ef-freq", "4400", "--fh-freq", "4290", "--hi-freq", "4160", "--hi-amp", "0.2", "--fake-thermal", "0.2", "--fake-shelf",
                            "0.08", "--fake-h", "0.03", "--fake-ef-df", "0.5", "--span-mhz", "6", "--many", "3")
    assert rc == 0 and ok["planted: amplitude comes back"] and ok["planted: split comes back"] and meas["hi pi pulse"], out[-4000:]


@needs_gcc
def test_reset_four_levels(image, tmp_path):
    """A planted h population comes back; the pulse on f-h takes it out of what the reset leaves."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t22_reset", "--ef-freq", "4400", "--fh-freq", "4290", "--fake-thermal", "0.2", "--fake-shelf", "0.09", "--fake-h",
                            "0.05", "--fake-up", "0.01", "--read-us", "5", "--window-ns", "4000")
    assert rc == 0 and sum(k.startswith("planted:") for k in ok) == 10, out[-4000:]
    t = meas["e cloud at each readout"]
    a, b = (t["reset %s, prepared rest, threshold +0.50 sigma" % k][4][0] for k in ("ge+ef", "ge+ef+fh"))
    assert b < a - 0.02, (a, b)


HIST = ("--ef-freq", "4400", "--fh-freq", "4290", "--fake-thermal", "0.2", "--fake-shelf", "0.08", "--fake-h", "0.03", "--fake-up", "0.01", "--fake-misread",
        "0.04", "--read-us", "5", "--window-ns", "4000", "--rounds", "6", "--history", "--shots", "1000")


@needs_gcc
def test_reset_history(image, tmp_path):
    """Six rounds; after a 0 only the ge pulse: misreads no longer lift g to h, and the reset leaves less."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t22_reset", *HIST)
    assert rc == 0 and sum(k.startswith("planted:") for k in ok) == 10, out[-4000:]
    t = meas["e cloud at each readout"]
    a, b = (np.mean([t["%s, prepared %s, threshold +0.50 sigma" % (k, p)][6][0] for p in ("rest", "ge", "ge ef")]) for k in ("reset ge+ef+fh", "reset ge after 0, else all"))
    assert b < a - 0.02, (a, b)


@needs_gcc
def test_reset_history_forgotten(image, tmp_path):
    """A player that forgets the last bit plays other pulses: caught."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t22_reset", *HIST, "--dry-fault", "forget")
    assert rc == 1, out[-3000:]


UNTIL = ("--ef-freq", "4400", "--fh-freq", "4290", "--fake-thermal", "0.2", "--fake-shelf", "0.08", "--fake-h", "0.03", "--read-us", "5", "--window-ns", "4000", "--shots", "1000",
         "--period-us", "1500")


@needs_gcc
@pytest.mark.parametrize("args", [(), ("--random",), ("--hi-freq", "4160"), ("--g-sigma", "0.5", "--checks", "1", "--e-sigma", "3")])
def test_until_clearly_g(image, tmp_path, args):
    """The conductor stops at a clear g, pulses after a clear e and only reads again in between, as the emulator shows; little is left from any start."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t25_until", *UNTIL, *args)
    assert rc == 0 and sum(k.startswith("emulator: ") for k in ok) == 3, out[-4000:]
    v = meas["per threshold and row"]
    for k, r in v.items():
        assert r["gave_up"] < 0.02 and (r["rounds"] == 0) == ("no reset" in k), (k, r)
    assert ("left" in r) == ("--checks" not in args)


@needs_gcc
def test_until_two_levels(image, tmp_path):
    rc, ok, meas, out = dry(image, tmp_path, "q2t25_until", "--read-us", "5", "--window-ns", "4000", "--shots", "600", "--g-sigma", "0", "--fake-shelf", "0", "--fake-jump", "0",
                            "--period-us", "1500")
    assert rc == 0, out[-3000:]
    assert max(r["checks"][0][0] for k, r in meas["per threshold and row"].items() if "reset from" in k) < 0.03


@needs_gcc
@pytest.mark.parametrize("fault,what", [("early", "emulator: no late"), ("order", "play the pulses")])
def test_until_faults(image, tmp_path, fault, what):
    rc, ok, _, out = dry(image, tmp_path, "q2t25_until", *UNTIL, "--shots", "200", "--dry-fault", fault)
    assert rc == 1 and any(what in k and not v for k, v in ok.items()), out[-3000:]


@needs_gcc
@pytest.mark.parametrize("use", [("check",), ("confirm", "check")])
def test_until_checked_by_a_gentler_readout(image, tmp_path, use):
    """The readouts after the reset are the gentler ones: they add less, and what the reset left comes out all the same."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t25_until", *UNTIL, "--confirm-freq", "5494", "--confirm-amp", "0.15", "--gentle-for", *use, "--g-sigma", "0", "--freq-q", "1500",
                            "--freq-r", "5494", "--shots", "1500")
    assert rc == 0 and ok["emulator: the gentle readout where it belongs"] and ok["g+0.00: the planted leftover comes back"], out[-4000:]


@needs_gcc
def test_until_confirmed_by_a_gentler_readout(image, tmp_path):
    """A clear g counts only when one readout at another frequency, its axis turned towards f, confirms it."""
    rc, ok, meas, out = dry(image, tmp_path, "q2t25_until", *UNTIL, "--confirm-freq", "5486", "--confirm-turn", "33", "--fake-f-shift", "-3.1", "-1.35", "--g-sigma", "0", "--freq-q", "1500", "--freq-r", "5494",
                            "--read-us", "5", "--window-ns", "4400")
    assert rc == 0 and ok["emulator: the gentle readout where it belongs"], out[-4000:]
    assert ok["the axis that confirms is turned as asked"] and meas["the readout that confirms"]["freq"] == 5486
