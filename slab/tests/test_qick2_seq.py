"""labdev's sequence descriptions on QICK II (qick.qick2.seq, board entry q2seq, conductor program s3_seq): what the emulator plays is the
description's, and a simulated qubit behind it gives back the numbers planted in it."""
import json
import os
import sys

import numpy as np
import pytest

from test_qick2_cal import A, BT, B, dry, images, pytestmark                     # noqa: F401
RO = dict(gen="readout.tone", ch="ro0", nqz=1, freq=750.1, gain=0.05, length=1.5, trig_offset=0.2, pulse_length=1.8, phase=0)
F, PI = 3563.6, 0.08
FAKE = dict(f_q=F, f_r=750.4, pi_amp=PI, t1=40.0, t2=20.0, noise=0.05)


def gauss(name, gain=PI, phase=0, freq=F, **k):
    return dict(type="pulse", name=name, gen="qubit.drive", nqz=1, style="gauss", sigma=0.035, freq=freq, gain=gain, phase=phase, **k)


def go(images, tmp_path, cfgs, image=A, rc=0, fake=FAKE, *more):
    f = tmp_path / "cfg.json"
    f.write_text(json.dumps(cfgs))
    r, out = dry(images, tmp_path, image, "q2seq", "--cfg", f, "--fake", json.dumps(fake), *more)
    assert r == rc, out[-4000:]
    if rc:
        return out
    n = len(cfgs) if isinstance(cfgs, list) else 1
    d = [dict(np.load(tmp_path / "o" / ("seq_%d.npz" % k))) for k in range(n)]
    return d if isinstance(cfgs, list) else d[0]


def population(d, ref):
    """Excited fraction along the line from g to e of a reference."""
    z, (g, e) = d["i"] + 1j * d["q"], ref
    return ((z - g) * np.conj(e - g)).real / abs(e - g) ** 2


def levels(images, tmp_path):
    d = go(images, tmp_path, [dict(ro=RO, seq=s, reps=100, relax=5) for s in ([], [gauss("pi", drag=-0.47)])])
    return tuple((x["i"] + 1j * x["q"])[0] for x in d)


def fit(x, y, model, grid):
    """The value of the grid at which model(x, value), with free offset and height, is closest to y."""
    def left(v):
        a = np.column_stack([np.ones(len(x)), *np.atleast_2d(model(x, v))])
        return float(np.sum((y - a @ np.linalg.lstsq(a, y, rcond=None)[0]) ** 2))
    return grid[int(np.argmin([left(v) for v in grid]))]


D = 0.5                                                                          # MHz
SCANS = {
    "rabi": (dict(seq=[gauss("pi", dict(sweep=[0, 0.24]))], steps=61, x=["pulse", "pi", "gain"]), lambda x, v: np.cos(np.pi * x / v), np.linspace(0.06, 0.1, 401), PI, 0.03),
    "t1": (dict(seq=[gauss("pi"), dict(type="delay", t=dict(sweep=[0, 120]), tag="d")], steps=41, x=["time", "d"]), lambda x, v: np.exp(-x / v), np.linspace(15, 100, 851), 40, 0.15),
    "ramsey": (dict(seq=[gauss("a", PI / 2), dict(type="delay", t=dict(sweep=[0, 20]), tag="d"), gauss("b", PI / 2, dict(sweep=[0, 360 * D * 20]))], steps=81, x=["time", "d"]),
               lambda x, v: np.exp(-x / 20) * np.array([np.cos(2 * np.pi * v * x), np.sin(2 * np.pi * v * x)]), np.linspace(0.2, 0.8, 1201), D, 0.02)}


@pytest.mark.parametrize("scan", SCANS)
def test_a_scan_gives_back_what_is_planted(images, tmp_path, scan):
    cfg, model, grid, true, tol = SCANS[scan]
    d = go(images, tmp_path, dict(cfg, ro=RO, reps=240, relax=5))
    y = population(d, levels(images, tmp_path))
    assert abs(fit(d["x"], y, model, grid) / true - 1) < tol and np.ptp(y) > 0.75
    if scan == "rabi":
        assert np.allclose(d["x"], np.linspace(0, 0.24, 61), atol=2e-5)


def test_resonator_scan(images, tmp_path):
    d = go(images, tmp_path, dict(ro=dict(RO, freq=dict(sweep=[748, 752])), seq=[], steps=61, x=["pulse", "ro", "freq"], reps=60, relax=5))
    assert abs(d["x"][np.argmin(abs(d["i"] + 1j * d["q"]))] - 750.4) < 0.15


def test_active_reset(images, tmp_path):
    """The reset's pulse comes only where its readout says e, the reads come back in their own arrays, both branches keep one timeline."""
    g, e = levels(images, tmp_path)
    turn = -np.degrees(np.angle(e - g))                                                # the readout pulse's phase that puts e - g on +I
    c = np.exp(1j * np.radians(turn))
    r = dict(threshold=float(((g + e) / 2 * c).real), phase=float(turn), rounds=2, pi=gauss("rst_pi", drag=-0.47))
    prep = [dict(type="pulse", name="prep", gen="qubit.drive", nqz=1, style="gauss", sigma=0.035, freq=F, gain=PI, phase=0)]
    base = dict(ro=RO, reps=150, relax=5, shots=True, reset=r)
    d, h = go(images, tmp_path, [dict(base, seq=prep + [dict(type="reset")]), dict(base, seq=prep + [dict(type="measure"), dict(type="delay", t=0.5), dict(type="reset")])])
    pe = lambda z: float(np.mean(((z - g) * np.conj(e - g)).real / abs(e - g) ** 2 > 0.5))       # noqa: E731
    assert d["shots_reset_i"].shape == (150, 2) and d["reset_i"].shape == (2, 1) and "shots_i" not in d
    turned = (d["shots_reset_i"] + 1j * d["shots_reset_q"]) / c
    assert pe(turned[:, 0]) > 0.85 and pe(turned[:, 1]) < 0.12 and pe(d["si"] + 1j * d["sq"]) < 0.06
    assert h["shots_i"].shape == (150, 2) and pe(h["shots_i"][:, 0] + 1j * h["shots_q"][:, 0]) > 0.85 and pe(h["si"] + 1j * h["sq"]) < 0.06


def test_shapes_of_the_results(images, tmp_path):
    """Heralds, windows, the inner sweep, rounds and pulses at the same time have qexp's arrays."""
    base = dict(ro=RO, reps=20, relax=20, steps=5, shots=True)
    two = dict(type="pulse", name="tone", gen="storage.drive", nqz=1, style="const", freq=1000.0, gain=0.1, length=3.0)
    cfgs = [dict(base, seq=[dict(type="measure"), dict(type="delay", t=1.0), gauss("pi", dict(sweep=[0, PI]))], x=["pulse", "pi", "gain"]),
            dict(base, seq=[gauss("pi", dict(sweep=[0, PI]), phase=dict(sweep2=[0, 90]))], steps2=3, x=["pulse", "pi", "gain"]),
            dict(base, seq=[gauss("pi", dict(sweep=[0, PI]))], ro=dict(RO, windows=4, length=0.4, window_gap=0.03, pulse_length=None), x=["pulse", "pi", "gain"]),
            dict(base, seq=[two, gauss("pi", dict(sweep=[0, PI]), at=1.0)], shots=False, rounds=3, x=["pulse", "pi", "gain"]),
            dict(base, seq=[dict(two, gen="qubit.drive", freq=3400.0, length=dict(sweep=[0.05, 40.0]))], x=["pulse", "tone", "length"])]
    a, b, w, t, c = go(images, tmp_path, cfgs)
    assert a["shots_i"].shape == (20, 5, 2) and a["reads_i"].shape == (2, 5) and a["si"].shape == (100,) and np.allclose(a["reads_i"][-1], a["i"])
    assert b["si"].shape == (20 * 5 * 3,) and b["x"].shape == (5,) and "shots_i" not in b
    assert w["win_i"].shape == (4, 5) and w["shots_win_i"].shape == (20, 5, 4) and w["win_gap"] >= 0.03 - 1e-9 and np.allclose(w["win_i"].mean(0), w["i"])
    assert t["i"].shape == (5,) and t["round_i"].shape == (3, 5) and np.allclose(t["round_i"].mean(0), t["i"]) and np.allclose(c["x"], np.linspace(0.05, 40, 5), atol=0.002)


def test_long_sequence_and_many_points(images, tmp_path):
    """300 pulses in a shot, and a sweep of 401 points: chunks as needed, nothing late."""
    clifford = [gauss("x"), gauss("h", PI / 2), gauss("y", PI, 90)]
    seq = clifford + [dict(type="pulse", same_as=n) for n in np.random.default_rng(1).choice(["x", "h", "y"], 297)]
    go(images, tmp_path, [dict(ro=RO, seq=seq, reps=2, relax=20)])
    d = go(images, tmp_path, dict(ro=RO, seq=[gauss("pi", freq=dict(sweep=[3540, 3580]))], steps=401, reps=2, relax=20, x=["pulse", "pi", "freq"]))
    assert d["i"].shape == (401,) and abs(np.diff(d["x"]).mean() - 0.1) < 1e-4


@pytest.mark.parametrize("change, says", [
    (dict(decimated=True, shots=True, trace_dt=0.05), "at least 0.0"), (dict(ro=dict(RO, weights={"i": [1]})), "weights"), (dict(ro=dict(RO, weights={"i": [1] * 7, "q": [1] * 7})), "415"),
    (dict(decimated=True, steps=3), "no sweep"), (dict(ro=dict(RO, gen="nothing")), "no tone"),
    (dict(seq=[gauss("pi", phrst=1)]), "phrst"), (dict(seq=[gauss("a"), gauss("b", at=0.05)]), "overlap"), (dict(seq=[dict(type="acquire", at=0)]), "acquire"),
    (dict(seq=[gauss("a", colour=1)]), "colour"), (dict(seq=[gauss("a", gain=1.2)]), "full scale")])
def test_what_is_not_made_is_refused_before_anything_plays(images, tmp_path, change, says):
    out = go(images, tmp_path, dict(dict(ro=RO, seq=[], reps=2, relax=5), **change), rc=3)
    assert says in out and "will drive" not in out and "Traceback" not in out


def test_one_player_for_gates_and_readout(images, tmp_path):
    d = json.load(open(next(os.path.join(images[B], f) for f in os.listdir(images[B]) if f.endswith(".q2.json"))))
    tone = next(t for t in d["tones"] if not t.get("multi"))
    ro = dict(RO, gen=tone["name"], ch=d["readouts"][0]["name"], freq=1000.0)
    x = go(images, tmp_path, dict(ro=ro, seq=[dict(gauss("pi", freq=2000.0), gen=tone["name"])], reps=5, relax=5), image=B, fake=dict(FAKE, f_q=2000.0))
    assert x["i"].shape == (1,)


def test_what_labdev_calls(images, tmp_path):
    """--cfg-z TEXT gives out.npz; a refusal is the last line on stderr."""
    import base64
    import subprocess
    import zlib
    z = lambda c: base64.b64encode(zlib.compress(json.dumps(c).encode())).decode()       # noqa: E731
    run = lambda c, o: subprocess.run([sys.executable, os.path.join(BT, "q2seq.py"), "--image", images[A], "--dry-run", "--out", str(tmp_path / o), "--cfg-z", z(c)],      # noqa: E731
                                      capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=os.path.join(BT, "..", "..", "..", "qick_lib")))
    a = run(dict(ro=RO, seq=[gauss("pi")], reps=10, relax=5, shots=True), "a")
    assert a.returncode == 0 and np.load(tmp_path / "a" / "out.npz", allow_pickle=False)["si"].shape == (10,)
    b = run(dict(ro=RO, seq=[gauss("pi", phrst=1)], reps=10, relax=5), "b")
    assert b.returncode != 0 and "phrst" in b.stderr.strip().splitlines()[-1] and not (tmp_path / "b" / "out.npz").exists()


def test_the_process_stays_for_the_next_acquisition(images, tmp_path):
    """The board server's side (class Kept) and the entry's: the same data as from new processes, a refusal and wrong arguments in between."""
    import base64
    import time
    import zlib
    from qick.boardserver.server import Kept
    z = lambda c: base64.b64encode(zlib.compress(json.dumps(c).encode())).decode()       # noqa: E731
    env = dict(os.environ, PYTHONPATH=os.path.join(BT, "..", "..", "..", "qick_lib"))
    good = [dict(ro=RO, seq=s, reps=20, relax=5) for s in ([gauss("pi")], [])]
    kept, secs = None, []

    def run(k, *args):
        nonlocal kept
        o, t0 = tmp_path / str(k), time.time()
        o.mkdir()
        cmd = [sys.executable, os.path.join(BT, "q2seq.py"), "--image", images[A], "--dry-run", "--out", str(o), *args]
        with open(o / "stdout", "ab") as fo, open(o / "stderr", "ab") as fe:
            if kept is None:
                kept = Kept((), cmd, str(tmp_path), env, fo, fe)
            else:
                assert kept.ask(cmd, {"QICK_SERVE_RUN": str(k)}, fo.name, fe.name)
        while True:
            rc = kept.wait(0.1)
            assert time.time() < t0 + 60 and (rc is not None or kept.proc.poll() is None), (o / "stderr").read_text()
            if rc is not None:
                secs.append(time.time() - t0)
                return rc, o, (o / "stdout").read_text(), (o / "stderr").read_text()
    try:
        got = [run(0, "--cfg-z", z(good[0])), run(1, "--cfg-z", z(good[1])), run(2, "--cfg-z", z(dict(good[0], ro=dict(RO, phrst=1)))), run(3, "--nonsense"),
               run(4, "--cfg-z", z(good[0]))]
        assert [g[0] for g in got] == [0, 0, 3, 2, 0], [g[3][-500:] for g in got]
        d = [np.load(got[k][1] / "out.npz") for k in (0, 1, 4)]
        assert np.array_equal(d[0]["i"], d[2]["i"]) and abs(d[0]["i"] - d[1]["i"]).max() > 0
        assert "phrst" in got[2][3].strip().splitlines()[-1] and "nonsense" in got[3][3]
        assert all(g[2].count("identity checked") == (k != 3) for k, g in enumerate(got)) and "nonsense" not in got[4][3]
        r = [json.load(open(next(got[k][1].glob("q2seq_*.json")))) for k in (0, 4)]
        assert set(r[0]["firmware"]) == set(r[1]["firmware"]) and "still attached" in json.dumps(r[1]["measured"])
        print("seconds per run:", [round(s, 2) for s in secs])
    finally:
        kept.close()
    assert kept.proc.returncode is not None


@pytest.mark.parametrize("again", [False, True])
def test_a_cancel_switches_the_outputs_off(images, tmp_path, again):
    """SIGTERM in a run (what the board server sends): every player is held before the process ends, in a first run and in a later one."""
    import signal
    import time
    code = """
import sys, time
sys.path.insert(0, %r)
import q2_harness as Q
def body(board, args, res):
    if args.long:
        board.will_drive(board.desc['tones'][:1])
        held, player = set(), board.q2.player
        def watched(i):
            p = player(i)
            hold = p.hold
            p.hold = lambda on=True: (hold(on), (held.add if on else held.discard)(i))
            return p
        board.q2.player = watched
        board.q2.player(0).hold(False)
        off = board.safe_off
        def safe_off():
            print('before', 0 in held, flush=True)
            off()
            print('held', held == {t['index'] for t in board.desc['tones']}, flush=True)
        board.safe_off = safe_off
        print('playing', flush=True)
        time.sleep(60)
Q.main_again(lambda argv, held: Q.main('t', 'd', lambda p: p.add_argument('--long', action='store_true'), body, argv=argv, held=held))
""" % BT
    from qick.boardserver.server import Kept
    script = tmp_path / "t.py"
    script.write_text(code)
    env = dict(os.environ, PYTHONPATH=os.path.join(BT, "..", "..", "..", "qick_lib"))
    cmd = [sys.executable, str(script), "--image", images[A], "--dry-run", "--out", str(tmp_path / "o")]
    with open(tmp_path / "out", "ab") as f:
        k = Kept((), cmd + ([] if again else ["--long"]), str(tmp_path), env, f, f)
    try:
        if again:
            while k.wait(0.1) is None:
                assert k.proc.poll() is None, (tmp_path / "out").read_text()
            assert k.ask(cmd + ["--long"], {}, str(tmp_path / "out"), str(tmp_path / "out"))
        end = time.time() + 30
        while "playing" not in (tmp_path / "out").read_text():
            assert time.time() < end and k.proc.poll() is None, (tmp_path / "out").read_text()
            time.sleep(0.05)
        k.proc.send_signal(signal.SIGTERM)
        assert k.proc.wait(timeout=4) != 0                                      # the server kills after 5 s
    finally:
        k.close()
    out = (tmp_path / "out").read_text()
    assert "before False" in out and "held True" in out and "cancelled" in out, out


def test_traces(images, tmp_path):
    """The averaged trace shows the tone where it is played, in bins that join; its mean is the plain window's; every shot's trace likewise, with a herald before it."""
    quiet = dict(FAKE, noise=0.0)
    ro = dict(RO, length=4.0, pulse_length=1.0, trig_offset=0.0)
    a, b, c, plain, s = go(images, tmp_path, [
        dict(ro=ro, seq=[], reps=1, rounds=3, relax=5, decimated=True), dict(ro=ro, seq=[], reps=2, relax=5, decimated=True, trace_dt=0.1), dict(ro=dict(ro, length=1.0), seq=[gauss("pi")], reps=4, relax=5, decimated=True, shots=True),
        dict(ro=dict(ro, length=1.0), seq=[], reps=4, relax=5), dict(ro=dict(ro, length=1.0), seq=[dict(type="measure"), gauss("pi")], reps=4, relax=5, decimated=True, shots=True)], fake=quiet)
    assert 64 < len(a["x"]) <= 128 and np.allclose(np.diff(a["x"]), a["dt"]) and len(a["x"]) * a["dt"] >= 4.0 - 1e-9 > (len(a["x"]) - 1) * a["dt"]
    assert abs(b["dt"] - 0.1) < 0.002 and len(b["x"]) == 40
    for d in (a, b):                                                             # the simulated resonator answers until 1200 G after the tone
        y, on = abs(d["i"] + 1j * d["q"]), d["x"] < 1.0 + 1200 / 552.96
        assert np.allclose(y[on], y[0], rtol=1e-2) and y[0] > 5 and np.all(y[~on] == 0)
        assert np.allclose((d["i"] + 1j * d["q"])[on], (plain["i"] + 1j * plain["q"])[0], rtol=2e-2)
    assert c["trace_i"].shape == (4, 16) == c["trace_q"].shape and np.allclose(c["trace_i"].mean(0), c["i"]) and c["dt"] * 16 >= 1.0 - 1e-9
    assert s["trace_i"].shape[1] <= 15 and s["x"][0] == 0


def test_readout_weights(images, tmp_path):
    """labdev's columns and scale: (0, 32766) is half the plain result, (32766, 0) that turned by -90 degrees; a reset decides on the same scale."""
    import hashlib
    n = int(round(1.5 * 2211.84 / 8))
    w = lambda i, q, m=n: {"i": [i] * m, "q": [q] * m, "scale": 2.0}             # noqa: E731
    p, a, b, c = go(images, tmp_path, [dict(ro=r, seq=[], reps=50, relax=5) for r in (RO, dict(RO, weights=w(0, 32766)), dict(RO, weights=w(32766, 0)), dict(RO, weights=w(0, 32766, 104)))], fake=dict(FAKE, noise=0.0))
    z = [x["i"][0] + 1j * x["q"][0] for x in (p, a, b, c)]
    assert np.allclose(z[1], z[0] * 32766 / 65536, atol=0.01) and np.allclose(z[2], -1j * z[1], atol=0.01) and np.allclose(z[3], z[1], atol=0.01)
    assert str(a["weights_hash"]) == hashlib.sha256(np.tile(np.array([0, 32766], "<i2"), n).tobytes()).hexdigest()[:16]
    assert a["weights_n"] == n and c["weights_n"] == 104 and a["weights_scale"] == 2.0 and a["weights_readouts"] == 1 and "weights_hash" not in p
    g, e = levels(images, tmp_path)                                              # weights that turn the line from g to e onto I
    f = np.conj(e - g) / abs(e - g)
    ww = {"i": [int(round(-f.imag * 32000))] * n, "q": [int(round(f.real * 32000))] * n}
    s = 32000 / 65536
    thr = ((g + e) / 2 * f).real * s
    d = go(images, tmp_path, dict(ro=dict(RO, weights=ww), seq=[gauss("pi"), dict(type="reset")], reset=dict(threshold=thr, pi=gauss("pi"), rounds=2), reps=300, relax=5))
    assert (d["i"][0] - (g * f).real * s) / (abs(e - g) * s) < 0.15              # back in g


def test_flat_top(images):
    """Ramps and flat part follow each other without a gap or a step in amplitude, at every length of a sweep."""
    from qick.qick2 import seq
    desc = json.load(open(next(os.path.join(images[A], f) for f in os.listdir(images[A]) if f.endswith(".q2.json"))))
    p = dict(type="pulse", name="s", gen="coupler.a", style="flat_top", freq=868.68, gain=0.1, sigma=0.005, nsigma=6, length=dict(sweep=[0.04, 10.0]))
    c = seq.Compiler(desc, dict(ro=RO, seq=[gauss("pi"), p], steps=5, reps=1, relax=5, x=["pulse", "s", "length"]))
    c._scan() if not c.names else None
    k = next(t["index"] for t in desc["tones"] if t["name"] == "coupler.a")
    for i, L in enumerate(np.linspace(0.04, 10.0, 5)):
        r = c.row(i)
        env = np.concatenate(c.env[k]["data"])
        rec = [(at, x) for t, at, x in r["pulses"] if t == k]
        assert all(b[0] == a[0] + a[1]["dur"] // 16 for a, b in zip(rec, rec[1:])) and len({(x["freq"], x["phase"], x["gain"]) for _, x in rec}) == 1
        y = np.concatenate([env[16 * x["env"]:16 * x["env"] + x["dur"]] for _, x in rec]).real
        up = 16 * int(round(0.015 * c.g))
        assert abs(len(y) / c.fs - L) < 1.0 / c.g and np.allclose(y, y[::-1]) and np.all(y[up:-up] == 32767) and np.abs(np.diff(y)).max() < 700
        assert abs(y[0] / 32767 - np.exp(-4.5)) < 0.01
    with pytest.raises(ValueError, match="no flat part"):
        seq.Compiler(desc, dict(ro=RO, seq=[dict(p, length=0.02)], reps=1, relax=5)).row(0)


def test_flat_top_with_drag(images):
    """The ramps carry Q = drag x dI/dt, the flat part none, and nothing jumps where they meet."""
    from qick.qick2 import seq
    desc = json.load(open(next(os.path.join(images[A], f) for f in os.listdir(images[A]) if f.endswith(".q2.json"))))
    c = seq.Compiler(desc, dict(ro=RO, seq=[dict(type="pulse", name="s", gen="coupler.a", style="flat_top", freq=868.68, gain=0.1, sigma=0.005, nsigma=6, length=0.2, drag=-0.8)], reps=1, relax=5))
    r = c.row(0)
    k = next(t["index"] for t in desc["tones"] if t["name"] == "coupler.a")
    env = np.concatenate(c.env[k]["data"])
    y = np.concatenate([env[16 * x["env"]:16 * x["env"] + x["dur"]] for t, _, x in r["pulses"] if t == k])
    want = -0.8e-3 * c.fs * np.gradient(y.real)
    assert np.abs(y.imag[1:-1] - want[1:-1]).max() < 60 and np.abs(y.imag).max() > 2500 and np.abs(np.diff(y.imag)).max() < 200
    up = 16 * int(round(0.015 * c.g))
    assert np.all(y.imag[up:-up] == 0) and np.allclose(y.imag, -y.imag[::-1])


def train(**k):
    p = dict(style="flat_top", gain=0.06, length=0.0741, sigma=0.0025, nsigma=6)
    return dict(dict(type="train", name="tr", gen="coupler.a", pulses=[dict(p, freq=868.4), dict(p, freq=1044.5, length=0.06, drag=-0.4), dict(p, freq=513.0)], order=[0, 1, 2], cycles=dict(sweep=[0, 60]),
                     slot=0.08, matrix=[[0.1, 1.36, -0.5], [-1.415, 0, 2.0], [3.0, 0, 0]]), **k)


def test_a_long_train_is_one_block_repeated(images, tmp_path):
    """Far more pulses than the tables hold; before it and after it, pulses of the same tone that belong to the same event."""
    on = dict(gauss("near"), gen="coupler.a", freq=868.4)
    c = lambda n, order=[0, 1, 2]: dict(ro=RO, seq=[gauss("pi"), on, train(cycles=n, order=order), dict(on, name="far"), train(cycles=3, name="tr2"), gauss("back")], reps=2, relax=5)      # noqa: E731
    d = go(images, tmp_path, [c(500), c(700, [0, 1, 2, 2, 1, 0]), c(1)])          # (q2seq compares pulse by pulse and counts them)
    assert len(d) == 3


def test_trains_without_a_gap_are_refused_clearly(images):
    from qick.qick2 import seq
    desc = json.load(open(next(os.path.join(images[A], f) for f in os.listdir(images[A]) if f.endswith(".q2.json"))))
    c = lambda t: dict(ro=RO, seq=[gauss("pi"), train(cycles=5), dict(type="delay", t=t), train(cycles=5, name="tr2")], reps=2, relax=5)      # noqa: E731
    k = seq.Compiler(desc, c(0))
    with pytest.raises(ValueError, match="short delay"):
        k.blocks(k.row(0))
    k = seq.Compiler(desc, c(0.1))
    assert k.blocks(k.row(0))


def test_two_trains_at_once(images, tmp_path):
    """'at' puts a train on another tone beside the one before it; what follows waits for the longer one."""
    from qick.qick2 import seq
    desc = json.load(open(next(os.path.join(images[A], f) for f in os.listdir(images[A]) if f.endswith(".q2.json"))))
    c = lambda **k: dict(ro=RO, seq=[gauss("pi"), train(cycles=40), dict(train(name="tr2", gen="coupler.b", cycles=60), **k), gauss("back")], reps=2, relax=5)      # noqa: E731
    go(images, tmp_path, [c(at=0), c(at=0.04)])                                 # (q2seq compares pulse by pulse)
    t = {n["name"]: n["index"] for n in desc["tones"]}
    for k, gap in ((dict(at=0), 0), (dict(at=0.04), 22)):
        p = [x for x in seq.Compiler(desc, c(**k)).row(0)["pulses"] if x[2]["dur"]]
        a, b, q = (sorted(at for i, at, _ in p if i == t[n]) for n in ("coupler.a", "coupler.b", "qubit.drive"))
        assert b[0] - a[0] == gap and q[-1] > b[-1] > a[-1]
    with pytest.raises(ValueError, match="offset"):
        seq.Compiler(desc, c(at=-0.1)).row(0)


def test_a_train_with_its_phases_in_the_frames(images, tmp_path):
    """The emulator plays every pulse with the phase that is written out here by hand; the phases in the tables come to the same."""
    from qick.qick2 import seq
    desc = json.load(open(next(os.path.join(images[A], f) for f in os.listdir(images[A]) if f.endswith(".q2.json"))))
    cfg = lambda **k: dict(ro=RO, seq=[gauss("pi"), train(**k), gauss("back")], steps=4, reps=2, relax=5, x=["pulse", "tr", "cycles"])      # noqa: E731
    d = go(images, tmp_path, [cfg(), cfg(keep="table", cycles=dict(sweep=[0, 12])), cfg(order=[0, 1, 2, 2, 1, 0])])            # (q2seq compares pulse by pulse)
    assert d[0]["x"].tolist() == [0, 20, 40, 60]
    a, b = (seq.Compiler(desc, cfg(cycles=9, **k)) for k in ({}, dict(keep="table")))
    ra, rb = a.row(0), b.row(0)
    k = next(t["index"] for t in desc["tones"] if t["name"] == "coupler.a")
    pa = [ra["ledger"].get((t, at), p.get("phase")) for t, at, p in ra["pulses"] if t == k and p["dur"]]
    pb = [p["phase"] for t, at, p in rb["pulses"] if t == k]
    assert pa == pb and len(set(pb)) > 20
    led, m, want = np.zeros(3), np.array(train()["matrix"]), []
    for i in range(27):
        want.append(led[i % 3])
        led = led + m[:, i % 3]
    first = sorted((at, p["phase"]) for t, at, p in rb["pulses"] if t == k)[::3]
    assert np.allclose([(x[1] / 2 ** 32 * 360 - w + 180) % 360 - 180 for x, w in zip(first, want)], 0, atol=1e-4)
    for bad, says in ((dict(slot=0.05), "the slot has"), (dict(order=[3]), "order"), (dict(keep="x"), "keep"), (dict(gen="qubit.drive", pulses=train()["pulses"] * 2, matrix=None), "phase frames")):
        with pytest.raises(ValueError, match=says):
            c = seq.Compiler(desc, cfg(**bad))
            c.row(3)


@pytest.mark.parametrize("before", ["s3_until", "nothing known"])
def test_a_decision_uses_its_own_windows_bit(images, tmp_path, before):
    """Shot after shot, with another outcome every time, and the RAM as an earlier program left it. (On a board s3_seq's counters held
    words of s3_until, and every reset pulse went by the outcome of a shot long ago: BFG1, 2 January 2027.)"""
    import glob
    from qick.qick2 import seq, top, top_emu
    sys.path.insert(0, BT)
    import q2_shots as S1
    d = json.load(open(glob.glob(os.path.join(images[A], "*.q2.json"))[0]))
    plan = seq.Plan(d, dict(ro=RO, reps=90, relax=5, shots=True, reset=dict(threshold=0.0, phase=0.0, rounds=2, pi=gauss("rst_pi")), seq=[dict(type="reset")]),
                    top.Qick2Core(None, d).player_cfg)
    ch, kb, n = plan.chunks[0], d["conductor"]["memory_kb"], 90
    built = {}
    for p in ("s3_seq", "s3_until"):
        S1.build_program(images[A], p, str(tmp_path), kb)
        built[p] = top.read_hex(os.path.join(str(tmp_path), p + ".hex"))
    ram = np.random.default_rng(3).integers(0, 1 << 32, 1024).tolist()
    if before == "s3_until":
        ram[:len(built["s3_until"])] = built["s3_until"]
    ram[:len(built["s3_seq"])] = built["s3_seq"]
    em = top_emu.Q2Emu(d)
    for i, tb in ch.tables.items():
        em.tables(i, (tb.cfg, tb))
    for i, (pinc, phase, length, thr, wen) in enumerate(ch.templates):
        em.template(plan.c.adc["name"], i, pinc, phase, length - 1, thr=thr, wen=wen)
    bit = np.random.default_rng(1).integers(0, 2, n * ch.nwin)
    seen = iter(bit.tolist())
    em.measure_with(lambda w: (0, 0, next(seen)))
    period = ch.rows[0]["period"]
    r = em.run_conductor(ram + ch.events, params=ch.params(n), until=n * period + 20000, max_instr=3_000_000)
    _, _, _, cond, _ = ch.expected(n)
    assert len(cond) == 2 * n
    name = [t["name"] for t in d["tones"] if t["index"] == cond[0][1]][0]
    play = r.tones[name]
    shots = [(e.t + play.t0 - r.marks[0]) // period for e in play.pulses]
    want = [w // ch.nwin for w, _, _, need in cond if bit[w] == need]
    assert shots == want
