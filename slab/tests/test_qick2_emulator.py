"""QICK II fast emulator (qick.qick2.emu) against the reference emulator and the Lean model.

Every fast backend (pure Python, C core; each with and without closed-form loops) must
reproduce the reference's records, flags and first fault exactly.

* Lean traces (``data/qick2_player_traces.json.gz``, the runs the RTL replays record for
  record) and the worked examples of ``slab/sim/qick2_player/examples.py`` (also replayed
  through the RTL);
* random programs from ``slab/sim/qick2_emulator/randprog.py`` (the model generator's
  distributions; long mode with loops and waits for the shortcuts);
* directed cases: every fault record kind (and therefore every flag) must occur in the
  corpus, and hand-built cases for overlap and each underrun;
* the system layer: measurement feedback deterministic given the seed, the C and Python
  lockstep loops identical, keep=False identical to keep=True;
* sample level against the generator model's formulas.

Quick by default (about a minute). ``-m long`` (or QICK_EMU_LONG=1) adds the long run:
100,000 programs from the Lean model's generator and 10,000 long random programs.

Run:  .venv/bin/python -m pytest slab/tests/test_qick2_emulator.py [-m long]
"""
import gzip
import json
import os
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))
EMU = os.path.join(REPO, "slab", "sim", "qick2_emulator")
sys.path.insert(0, EMU)
sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_player"))

from qick.qick2.player_emu import (Player, Tables, Cfg, Inp, Cmd, Fixed, Stop, Loop, Lookup,  # noqa: E402
                                   tables_from_json, inputs_from_json, Fault)
from qick.qick2.emu import backend as B  # noqa: E402
from qick.qick2.emu.records import iter_records, EV_FIELDS  # noqa: E402
import randprog  # noqa: E402
import diff  # noqa: E402

BACKENDS = ["py", "py+macro"] + (["c", "c+macro"] if B.available()["c"][0] else [])
TRACES = os.path.join(HERE, "data", "qick2_player_traces.json.gz")


def _ref(tb, ins, n):
    r = Player(tb).run(n, ins)
    fl = [r.flags.late, r.flags.overlap, r.flags.stale, r.flags.underrun]
    return list(iter_records(r.log)), fl, r.first


def _check(tb, ins, n, backends=BACKENDS):
    want, fl, first = _ref(tb, ins, n)
    err = diff.compare(want, fl, first, tb, ins, n, backends)
    assert err is None, err
    return want, fl, first


def test_c_core_present_or_reported():
    ok, why = B.available()["c"]
    if not ok:
        pytest.skip(f"C core unavailable here ({why}); the Python engine is used")


# ------------------------------------------------------------------ Lean traces, examples
def _lean_cases():
    with gzip.open(TRACES, "rt") as f:
        return json.load(f)


@pytest.mark.parametrize("chunk", range(6))
def test_lean_traces(chunk):
    cases = _lean_cases()
    for case in cases[chunk::6]:
        tb, ins = tables_from_json(case), inputs_from_json(case)
        ex = case["expect"]
        want = [("pulse", tuple(r[1][x] for x in EV_FIELDS)) if r[0] == "pulse" else tuple(r)
                for r in ex["log"]]
        fl = [ex["flags"][x] for x in ("late", "overlap", "stale", "underrun")]
        first = None if ex["first"] is None else Fault(**ex["first"])
        err = diff.compare(want, fl, first, tb, ins, case["ncycles"], BACKENDS)
        assert err is None, (case["name"], err)


def test_examples():
    import examples
    for case in examples.all_cases():
        tb, ins = tables_from_json(case), inputs_from_json(case)
        _check(tb, ins, case["ncycles"])


# ------------------------------------------------------------------ random programs
@pytest.mark.parametrize("seed0", [1, 1001])
def test_random_short(seed0):
    assert diff.main_random(150, seed0, False, BACKENDS) == 0


@pytest.mark.parametrize("seed0", [1, 2001])
def test_random_long(seed0):
    assert diff.main_random(60, seed0, True, BACKENDS) == 0


def test_closed_form_loops_are_taken():
    """The macro layer must actually take loops in closed form on the long programs."""
    from qick.qick2.emu.macro import MacroEngine
    periods = 0
    for seed in range(1, 80):
        tb, ins, n = randprog.case(2 * seed, False, True)
        e = B.engine(tb, backend="py", macro=True)
        e.run_until(n, ins)
        if isinstance(e, MacroEngine):
            periods += sum(ch.M for ch in e.log if hasattr(ch, "M"))
    assert periods > 1000


# ------------------------------------------------------------------ directed: every fault
FAULT_KINDS = {"late:pulse", "overlap", "late:bound", "late:cmd", "slotLate", "queued", "short",
               "gap", "order", "late:decide", "stale", "miss:block", "miss:entry", "miss:pulse"}
# "miss:target" (a lookup with fewer targets than 2^bits) is rare there: directed below


def _kinds(cfg, log):
    out = set()
    for r in log:
        k = r[0]
        if k == "pulse":
            ev = r[1]
            if ev[0] != ev[1]:
                out.add("late:pulse")
            if ev[16] < ev[17] and not cfg.overlapOK:
                out.add("overlap")
        elif k in ("bound", "cmd"):
            if r[3] + cfg.kE != r[2]:
                out.add("late:" + k)
        elif k == "decide":
            if r[3] + cfg.dlead != r[2]:
                out.add("late:decide")
            if not r[4]:
                out.add("stale")
        elif k == "miss":
            out.add("miss:" + r[1])
        else:
            out.add(k)
    return out


def test_every_fault_kind_is_exercised():
    """Every fault record kind (hence every flag and first-fault source) occurs in random
    fault-injecting programs on which every backend agrees with the reference."""
    seen = set()
    for seed in range(1, 400):
        tb, ins, n = randprog.case(2 * seed + 1, True, seed % 2 == 0)
        want, fl, first = _check(tb, ins, n)
        new = _kinds(tb.cfg, want) - seen
        seen |= new
        if seen >= FAULT_KINDS:
            break
    assert FAULT_KINDS <= seen, FAULT_KINDS - seen


def _one_block(entries, length, cfg=None, **pulse):
    tb = Tables(cfg or Cfg())
    p = tb.pulse(**({"freq": 1, "gain": 100, "env": 0, "dur": 16} | pulse))
    tb.block([(p, dt) for dt in entries], length)
    return tb


def test_overlap_flag_and_first_fault():
    tb = _one_block([0, 1], 4, dur=32)              # 32 samples, next start one clock later
    want, fl, first = _check(tb, {0: Inp([Cmd.start(0)])}, 80)
    assert fl == [False, True, False, False] and first.kind == "overlap"


def test_underrun_pulse_entry_block_target():
    # entry naming a missing pulse
    tb = _one_block([0, 4], 8)
    tb.sched[1] = type(tb.sched[1])(5, 4, 0)
    _, fl, first = _check(tb, {0: Inp([Cmd.start(0)])}, 80)
    assert fl[3] and first.kind == "underrun"
    # block start beyond the loaded schedule
    tb = _one_block([0, 4], 8)
    tb.nS = 1
    _, fl, first = _check(tb, {0: Inp([Cmd.start(0)])}, 80)
    assert fl[3] and first.kind == "underrun"
    # a start command for a block that is not loaded
    tb = _one_block([0], 8)
    _, fl, first = _check(tb, {0: Inp([Cmd.start(3)])}, 80)
    assert fl[3] and first.kind == "underrun"
    # a lookup whose table has no target for the bits seen
    from qick.qick2.player_emu import Block
    c = Cfg()
    tb = Tables(c)
    p = tb.pulse(freq=1, gain=100, env=0, dur=16)
    from qick.qick2.player_emu import Entry
    tb.sched.append(Entry(p, 0, 0))
    tb.blocks.append(Block(0, 1, 12, 1, None, Lookup((0,), (0,))))
    want, fl, first = _check(tb, {0: Inp([Cmd.start(0)]), 10: Inp(bus=[(0, True)])}, 120)
    assert ("miss:target" in _kinds(c, want)) and fl[3]


def test_late_and_stale():
    tb = _one_block([0], 8)
    cmds = {0: Inp([Cmd.start_at(0, 5)])}           # less notice than cnotice: late
    _, fl, first = _check(tb, cmds, 80)
    assert fl[0] and first.kind == "late"
    # lookup on a result bit that arrives after the decision: stale
    c = Cfg()
    tb = Tables(c)
    p = tb.pulse(freq=1, gain=100, env=0, dur=16)
    tb.block([(p, 0)], c.dlead - c.kE + 2, next=Lookup((0,), (1, 2)))
    tb.block([(p, 0)], 4)
    tb.block([(p, 1)], 4)
    ins = {0: Inp([Cmd.start(0)]), 60: Inp(bus=[(0, True)])}
    _, fl, first = _check(tb, ins, 200)
    assert fl[2] and first.kind == "stale"


# ------------------------------------------------------------------ system layer
def _rb(backend, shots=60, keep=True, seed=3):
    import programs as P
    s, n = P.rb_reset(shots=shots, backend=backend, macro=False, seed=seed)
    r = s.run(n, keep=keep)
    return r, [(m.window.ch, m.window.t, m.window.n, m.bit) for m in r.measurements]


def test_feedback_deterministic_and_backends_agree():
    ref, mref = _rb("ref")
    for be in [b for b in ("py", "c") if b in BACKENDS]:
        r, m = _rb(be)
        assert m == mref
        for ch in r.chans:
            assert list(r[ch].records()) == list(ref[ch].records())
            assert vars(r[ch].flags) == vars(ref[ch].flags)
        _, m2 = _rb(be, keep=False)
        assert m2 == mref
    _, again = _rb("ref")
    assert again == mref                             # deterministic given the seed
    _, other = _rb("ref", seed=4)
    assert other != mref


def test_reset_bits_act():
    """Active reset: the drive plays the pi pulse exactly when the readout said 1."""
    import programs as P
    s, n = P.rb_reset(shots=40, backend="auto", macro=False, seed=1)
    r = s.run(n)
    npi = int((r["q"].pulses()["pulse"] == 0).sum())            # pulse 0: the pi pulse
    ones = sum(m.bit for m in r.measurements if m.window.bit == 0)  # reset windows saying 1
    assert npi > 0 and npi == ones


def test_measurement_without_feedback_post_hoc():
    import programs as P
    s, n = P.sweep2d(nd=3, nf=3, navg=2, backend="auto")
    r = s.run(n)
    assert len(r.measurements) == 18
    ts = [m.window.last for m in r.measurements]
    assert ts == sorted(ts)


# ------------------------------------------------------------------ sample level
def test_carrier_matches_generator_numerics():
    sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
    import numerics
    from qick.qick2.emu import samples as S
    th = np.random.default_rng(0).integers(0, 1 << 32, 200_000)
    for a, b in zip(S.carrier(th), numerics.cand_rtl_carrier(th)):
        assert (a == b).all()


def _gen_model():
    """gen_model.py from lab/qick2-generator, if this checkout can see that branch."""
    try:
        src = subprocess.run(["git", "-C", REPO, "show",
                              "origin/lab/qick2-generator:slab/sim/qick2_generator/gen_model.py"],
                             capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    if src.returncode:
        return None
    import types
    sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
    m = types.ModuleType("gen_model")
    exec(compile(src.stdout, "gen_model.py", "exec"), m.__dict__)
    return m


def _sample_ref(recs, env, s0, s1, hold):
    """Straight-line reference: each sample from the Ev formulas and numerics."""
    sys.path.insert(0, os.path.join(REPO, "slab", "sim", "qick2_generator"))
    import numerics
    R, M48 = 1 << 16, (1 << 48) - 1
    out = np.zeros(s1 - s0, dtype=np.int64)
    last = 0
    held = False
    starts = [int(r["tAbs"]) for r in recs]
    for s in range(s1):
        cur = None
        for k in range(len(recs)):
            end = min(starts[k] + int(recs[k]["dur"]), starts[k + 1] if k + 1 < len(recs) else 1 << 60)
            if starts[k] <= s < end:
                cur = k
        if cur is None:
            v = last if held else 0
        else:
            p = recs[cur]
            n = s - starts[cur]
            th = ((p["phase"] * R + p["freq"] * R * n + p["frate"] * (n * (n - 1) // 2)) & M48) // R
            g = max(-32768, min(32767, (int(p["gain"]) * R + int(p["grate"]) * n) >> 16))
            w = (int(p["env"]) + n // 16) % env.shape[0]
            c, si = numerics.cand_rtl_carrier(np.array([int(th) & 0xffffffff]))
            x = (int(c[0]) * int(env[w, n % 16, 0]) - int(si[0]) * int(env[w, n % 16, 1]) + 65536) >> 17
            v = max(-32768, min(32767, (x * g + 16384) >> 15))
            last, held = v, hold
        if s >= s0:
            out[s - s0] = v
    return out


def test_samples_of_a_run():
    """Samples of a real run (sub-clock starts, a chirp, a gain ramp, a truncated pulse)
    against a sample-by-sample evaluation of the formulas."""
    from qick.qick2.emu.system import System
    c = Cfg()
    tb = Tables(c)
    p0 = tb.pulse(freq=0x12345678, gain=20000, env=0, dur=40)
    p1 = tb.pulse(freq=0x0abcdef0, gain=8000, env=3, dur=50, frate=1 << 30, grate=-(1 << 18))
    p2 = tb.pulse(freq=0x40000000, phase=0x1000, gain=30000, env=1, dur=64)
    tb.block([(p0, 0, 3), (p1, 3, 0), (p2, 6, 5)], 12, reps=2)
    s = System()
    s.tone("q", tb)
    s.send(0, "q", Cmd.start(0))
    r = s.run(80)
    env = np.random.default_rng(5).integers(-30000, 30000, (16, 16, 2))
    recs = r["q"].pulses()
    t0, t1 = int(recs["t"][0]), int(recs["t"][-1]) + 6
    got = r["q"].samples(env, t0, t1)
    want = _sample_ref(recs, env, 16 * t0, 16 * t1, False)
    assert (got == want).all()


def test_samples_against_generator_model():
    G = _gen_model()
    if G is None:
        pytest.skip("lab/qick2-generator not reachable from this checkout")
    from qick.qick2.emu import samples as S
    from qick.qick2.emu.records import _dtype
    rng = np.random.default_rng(1)
    for trial in range(100):
        env = rng.integers(-32768, 32768, (64, 16, 2))
        n = int(rng.integers(1, 6))
        K = 40
        ks = np.sort(rng.choice(np.arange(1, K - 2), n, replace=False))
        recs = np.zeros(n, dtype=_dtype())
        pl = []
        hd, os_, dcs = {}, {}, {}
        for j, k in enumerate(ks):
            sub, dur = int(rng.integers(0, 16)), int(rng.integers(1, 80))
            freq, ph = int(rng.integers(0, 1 << 32)), int(rng.integers(0, 1 << 32))
            frate = int(rng.integers(0, 1 << 48)) if rng.random() < .5 else 0
            gain = int(rng.integers(-32768, 32768))
            grate = int(rng.integers(-2 ** 20, 2 ** 20)) if rng.random() < .5 else 0
            tabs, addr = 16 * int(k) + sub, int(rng.integers(0, 64))
            hd[j], os_[j] = bool(rng.random() < .3), int(rng.integers(0, 4)) if rng.random() < .3 else 0
            dcs[j] = int(rng.integers(-100, 100)) if rng.random() < .3 else 0
            for f, v in dict(t=k, tAbs=tabs, dur=dur, freq=freq, frate=frate, gain=gain, grate=grate,
                             phase=ph, env=addr, pulse=j).items():
                recs[j][f] = v
            pl.append((int(k), sub, dict(pinc=freq, phase=(ph - freq * tabs) % (1 << 32), gain=gain,
                                         grate=grate, frate=frate, dc=dcs[j], addr=addr, dur=dur,
                                         outsel=os_[j], hold=hd[j], toframe=False)))
        want, _ = G.expected(pl, K, env, 6, dict(SR=1, RAMPS=1))
        s0 = int(rng.integers(0, 200))
        s1 = int(rng.integers(s0 + 1, 16 * K + 1))
        got = S.render(recs, env, s0, s1, outsel=os_, dc=dcs, hold=hd)
        assert (got == want.reshape(-1)[s0:s1]).all(), trial


# ------------------------------------------------------------------ the long run
@pytest.mark.long
def test_long_lean_100k():
    if not os.path.exists(diff.LEAN_BIN):
        pytest.skip("Lean model not built (lake build player in slab/verify/qick2-player)")
    assert diff.main_lean(100_000, 101, 5000, BACKENDS) == 0


@pytest.mark.long
def test_long_random_10k():
    assert diff.main_random(5000, 1000, True, BACKENDS) == 0
