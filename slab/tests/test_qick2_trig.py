"""Trigger outputs ([[triggers]], slab/notes/qick2-triggers.md): configuration, generated files, the driver on the fake window, the
emulator's edges and sequences with trigger items. The RTL against the emulator: firmware/qick2/sim/run_core.py, case "trig"."""
import copy
import json
import os
import re
import sys

import numpy as np
import pytest

from test_qick2_cal import Q2, dry, pytestmark                                  # noqa: F401
from test_qick2_seq import FAKE, RO, gauss
sys.path.insert(0, Q2)
from q2cfg import board, deliver, estimate, gen, schema                         # noqa: E402
from qick.qick2 import player_drv as drv, seq, top, top_emu, trig                # noqa: E402
from qick.qick2.player_emu import Slot                                       # noqa: E402
from qick.qick2.top_fake import FakeWindow                                      # noqa: E402

TWO = [dict(name="trig0", pins=["PMOD0_0", "PMOD0_1"]), dict(name="gate", pins=["PMOD1_3"], invert=["PMOD1_3"])]
IMG = "bf5-trig"


def raw(name="bf5", triggers=TWO):
    c = copy.deepcopy(schema.load(os.path.join(Q2, "setups", name + ".toml")))
    if triggers is not None:
        c["triggers"] = copy.deepcopy(triggers)
    return c


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("t") / IMG)
    c, _ = schema.normalize(dict(raw(), name=IMG))
    desc = gen.generate(c, d, uid=1)["desc"]
    for p, extra in deliver.programs(desc, d):
        deliver.build_program(desc, d, p, extra)
    return dict(dir=d, desc=json.loads(json.dumps(desc)), images={IMG: d})


def test_without_triggers_nothing_changes():
    c0, _ = schema.normalize(raw(triggers=None))
    c1, _ = schema.normalize(raw(triggers=[]))
    assert c0 == c1 and gen.cfg_hash(c0) == gen.cfg_hash(c1) and "triggers" not in c0
    P = gen.plan(c0)
    for text in (gen.gen_core(c0, P), gen.gen_top(c0, P), gen.gen_xdc(c0, P), gen.gen_c_header(c0, P)):
        assert "trig" not in text.lower() and "PMOD" not in text and "q2_dig" not in text


@pytest.mark.parametrize("triggers, says", [
    ([dict(pins=["PMOD0_8"])], "not a pin for triggers"), ([dict(pins=["PMOD0_0", "PMOD0_0"])], "used twice"),
    ([dict(pins=["PMOD0_0"]), dict(pins=["PMOD0_0"])], "also in triggers[0]"), ([dict(pins=[])], "1 to 8 pins"), ([dict()], "1 to 8 pins"),
    ([dict(pins=["PMOD0_%d" % k for k in range(8)] + ["PMOD1_0"])], "1 to 8 pins"), ([dict(pins=["PMOD0_%d" % k]) for k in range(8)] + [dict(pins=["PMOD1_0"])], "at most 8"),
    ([dict(pins=["PMOD0_0"], invert=["PMOD0_1"])], "invert"), ([dict(pins=["PMOD0_0"], colour=1)], "colour"), ([dict(pins=["PMOD0_0"], name="ro0")], "by another block"),
    ([dict(pins=["PMOD0_0"], name="a"), dict(pins=["PMOD0_1"], name="a")], "used twice"), ("PMOD0_0", "array of tables")])
def test_what_is_wrong_is_said(triggers, says):
    with pytest.raises(schema.ConfigErrors) as e:
        schema.normalize(raw(triggers=triggers))
    assert says in str(e.value) and len(e.value.problems) == 1


def test_pins_are_the_stock_images():
    """The names and package pins of the stock evaluation-board design: PMOD0_k is its tProc trigger k."""
    x = open(os.path.join(gen.FW, "projects", "qick_tprocv1_216_standard", "ios.xdc")).read()
    stock = {n: p for p, n in re.findall(r"PACKAGE_PIN\s+(\w+)\s+\[get_ports\s+\"?(PMOD[01]_\d)", x)}
    assert stock and all(board.PMOD_PINS[k] == v for k, v in stock.items())
    lab = open(gen.IOS_XDC).read()
    led = dict((n, p) for p, n in re.findall(r"PACKAGE_PIN\s+(\w+)\s+\[get_ports\s+\"?(PMOD_LED\d)", lab))
    if led:
        assert set(led.values()) == {board.PMOD_PINS["PMOD0_%d" % k] for k in range(8)}


def test_generated_files(image):
    d, n = image["desc"], IMG.replace("-", "_")
    nt, nr = len(d["tones"]), len(d["readouts"])
    assert [t["target"] for t in d["triggers"]] == [nt + nr, nt + nr + 1] and [r["target"] for r in d["readouts"]] == [nt + k for k in range(nr)]
    core, tp, xdc, h = (open(os.path.join(image["dir"], f)).read() for f in ("q2_core_%s.sv" % n, "q2_top_%s.sv" % n, IMG + ".xdc", "q2_build.h"))
    assert core.count("q2_dig #(") == 2 and ".INV(1'd1)" in core and "q2_bits #(.NT(%d)" % (nt + 2) in core and "q2_cmd_sw #(.NT(%d))" % (nt + nr + 2) in core
    assert "PMOD0_1, PMOD0_0" in tp and "output wire PMOD1_3" in tp and "PACKAGE_PIN N14 [get_ports PMOD1_3]" in xdc and "LVCMOS18" in xdc
    assert "#define Q2_TRIG_GATE %d" % (nt + nr + 1) in h and "#define Q2_NTRIG 2" in h
    assert "qick2/hdl/q2_dig.sv" in gen.SOURCES_TRIG and "src/q2_dig.sv" in open(os.path.join(image["dir"], "sources_%s.f" % n)).read()
    assert d["triggers"][1]["invert"] == ["PMOD1_3"] and d["triggers"][0]["dac_minus_pin_ns"]["measured"] is False
    text, _ = estimate.report(schema.normalize(raw())[0])
    assert "trigger" in text


@pytest.mark.parametrize("name", ["s2-bf1ch-cond", "x16-slim", "s3-bf1-chip-chirp", "x16-bfg1"])
def test_pins_follow_the_dac_latency(name):
    """Whatever the image's players and generators add, the pins get the same latency (slim or not, pipeline options, ramps)."""
    c, _ = schema.normalize(dict(schema.load(os.path.join(Q2, "configs", name + ".toml")), triggers=[dict(pins=["PMOD0_0"])]))
    prm, dly = gen.trigger_params(c)
    assert prm["SLIM"] == 1 and prm["CHIRP"] == 0 and prm["T_OFF"] - 5 == gen.timing(c)["player_time_offset"]
    assert dly == gen.timing(c)["dac_latency"] - gen.TRIG_FIXED and dly >= 4


def test_merge_and_edges():
    rng = np.random.default_rng(3)
    for _ in range(200):
        pu = [(int(rng.integers(0, 60)), int(rng.integers(1, 30)), int(rng.integers(1, 16))) for _ in range(int(rng.integers(1, 7)))]
        lv = np.zeros(120, int)
        for a, n, m in pu:
            lv[a:a + n] |= m
        rec = trig.merge(pu)
        got = np.zeros(120, int)
        for a, n, m in rec:
            assert not got[a:a + n].any() and m
            got[a:a + n] = m
        assert np.array_equal(got, lv)
        want = [(t, lv[t]) for t in range(120) if lv[t] != (lv[t - 1] if t else 0)]
        assert trig.edges(rec, 4) == want
    assert [n for _, n, _ in trig.merge([(0, 150000, 1)])] == [59000, 59000, 32000]


def run(desc, tb, t, slots=()):
    """Pins on the emulator: a block started from the PS at system time t (a conductor program that only ends)."""
    em = top_emu.Q2Emu(desc)
    off = desc["timing"]["player_time_offset"]
    em.tables("trig0", (tb.cfg, tb))
    k = trig.find(desc, "trig0")["target"]
    for i, v in slots:
        em.ps_push(100, k, drv.cmd_slot(i, v))
    em.ps_push(200, k, drv.cmd_start_at(0, t + off))
    return em.run_conductor([0x0000006F], until=t + 5000)


def test_edges_on_the_emulator(image):
    d = image["desc"]
    lat = d["timing"]["dac_latency"]
    r = run(d, trig.tables([(0, 50, [0]), (20, 100, [1]), (50, 1, [0]), (300, 1, [0])]), 1000)
    assert r.pins == {"PMOD0_0": [(1000 + lat, 1), (1051 + lat, 0), (1300 + lat, 1), (1301 + lat, 0)], "PMOD0_1": [(1020 + lat, 1), (1120 + lat, 0)]}
    assert not any(r.flags["trig0"].values())
    tb = trig.tables([(0, 10, [0])], reps=3, length=20)
    tb.pulses[0] = type(tb.pulses[0])(gain=Slot(2), dur=160)
    r = run(d, tb, 1000, [(2, 2)])
    assert "PMOD0_0" in r.pins and not r.pins["PMOD0_0"] and [t for t, _ in r.pins["PMOD0_1"]] == [x + lat for x in (1000, 1010, 1020, 1030, 1040, 1050)]


def test_driver(image):
    d = image["desc"]
    w = FakeWindow(d)
    q2 = top.Qick2Core(w, d)
    assert q2.check_identity() == []
    tb = trig.tables([(0, 50, [0])], cfg=q2.player_cfg("trig0"))
    q2.load_tables("trig0", tb)
    q2.start_at("gate", 0, q2.time() + 100000)
    q2.trigger_force("trig0", [0, "PMOD0_1"], [1])
    dig = {o: v for (k, o), v in w.dig.items() if k == 0}
    assert dig[trig.REGS["FORCE"]] == 0x20003
    q2.trigger_force("trig0")
    assert w.dig[0, trig.REGS["FORCE"]] == 0
    q2.trigger_invert("trig0", ["PMOD0_1"])
    assert w.dig[0, trig.REGS["INVERT"]] == 2 and set(q2.trigger_levels("trig0")) == {"PMOD0_0", "PMOD0_1"}
    assert q2.queue_limits()["starts"][d["triggers"][0]["target"]] == d["triggers"][0]["player"]["start_queue"]
    with pytest.raises(KeyError):
        q2.trigger("nothing")
    with pytest.raises(ValueError, match="no pin 2"):
        q2.trigger_force("trig0", [2])
    with pytest.raises(RuntimeError, match="no streams"):
        q2.load_tables("trig0", tb, stream=[1])


def plan(d, s, **k):
    return seq.Plan(d, dict(dict(ro=RO, seq=s, reps=1, relax=1), **k), top.Qick2Core(None, d).player_cfg)


def test_trigger_items_move_nothing_and_are_where_they_say(image):
    d = image["desc"]
    g, k = d["clocks"]["G_MHz"], trig.find(d, "trig0")["target"]
    T = lambda **x: dict(dict(type="trigger", out="trig0", pins=[0], length=0.1), **x)       # noqa: E731
    base = [dict(type="delay", t=0.5), gauss("a"), gauss("b"), dict(type="delay", t=1.0), dict(type="measure"), gauss("c")]
    with_ = [base[0], T(at=-0.3), base[1], T(), base[2], T(at={"sweep": [0.1, 0.3]}, name="s"), base[3], T(length=0.5), base[4], T(), base[5]]
    ro = dict(RO, **{"with": [T(at=-0.2, pins=[1])]})
    p0, p1 = plan(d, base), plan(d, with_, ro=ro, steps=3)
    a = [x for x in p0.rows[0]["pulses"]]
    for j, r in enumerate(p1.rows):
        assert [x for x in r["pulses"] if x[0] != k] == a and [w["t"] for w in r["wins"]] == [w["t"] for w in p0.rows[0]["wins"]]
        drive = [x[1] for x in a if x[0] == 0] if a[0][0] == 0 else [x[1] for x in a if x[0] == a[0][0]]
        final = r["wins"][-1]["t"] - 2 * round(RO["trig_offset"] * g / 2)
        up = [at for at, _, m in ((x[1], x[2]["dur"], x[2]["gain"]) for x in r["pulses"] if x[0] == k)]
        cyc = lambda us: int(round(us * g))                                         # noqa: E731
        assert cyc(0.5) - cyc(0.3) in up and drive[0] in up and drive[1] + cyc(0.1 + 0.1 * j) in up and drive[2] in up
        assert final - cyc(0.2) in up and r["played"]["s"]["at"] == pytest.approx(0.1 + 0.1 * j, abs=1e-3)
    with pytest.raises(ValueError, match="put a delay first"):
        plan(d, [T(at=-0.1), gauss("a")])
    for x, says in ((dict(out="t9"), "no trigger output 't9'"), (dict(pins=[7]), "no pin 7"), (dict(gain=1), "gain")):
        with pytest.raises(ValueError, match=says):
            plan(d, [T(**x)])
    with pytest.raises(ValueError, match="none"):
        plan({k: v for k, v in d.items() if k != "triggers"}, [T()])


SEQ = [dict(type="delay", t=0.5), dict(type="trigger", out="trig0", length=0.05, at=-0.2), gauss("pi"),
       dict(type="trigger", out="trig0", pins=["PMOD0_0"], length=0.3, at=dict(sweep=[0, 0.3])), dict(type="trigger", out="gate", length=200.0)]


def test_a_sequence_with_triggers_on_the_dry_board(image, tmp_path):
    """The whole path of an experiment: the conductor's program on the emulator plays the planned triggers (q2seq compares them, pulse by
    pulse), the simulated qubit does not notice them."""
    f = tmp_path / "cfg.json"
    f.write_text(json.dumps([dict(ro=RO, seq=SEQ, steps=5, reps=3, relax=5), dict(ro=RO, seq=[SEQ[0], SEQ[2]], reps=3, relax=5)]))
    r, out = dry(image["images"], tmp_path, IMG, "q2seq", "--cfg", f, "--fake", json.dumps(dict(FAKE, noise=0.0)))
    assert r == 0, out[-3000:]
    a, b = (dict(np.load(tmp_path / "o" / ("seq_%d.npz" % k))) for k in range(2))
    assert np.allclose(a["i"], b["i"], atol=40) and "Traceback" not in out


def test_a_wrong_edge_is_seen(image, monkeypatch, tmp_path):
    """The comparison of plan and emulator fails when the emulator's pattern or time is off by one."""
    d = image["desc"]
    p = plan(d, SEQ[:3])
    ch, k = p.chunks[0], trig.find(d, "trig0")["target"]

    def pins():
        em = top_emu.Q2Emu(d)
        for i, tb in ch.tables.items():
            em.tables(i, (tb.cfg, tb))
        for i, (_, at, x) in enumerate([x for x in p.rows[0]["pulses"] if x[0] == k]):
            em.ps_push(10 + i, k, drv.cmd_start_at(0, 5000 + at + d["timing"]["player_time_offset"]))
        return em.run_conductor([0x0000006F], until=20000).pins["PMOD0_1"]
    good, lat = pins(), d["timing"]["dac_latency"]
    (_, at, x), = [x for x in p.rows[0]["pulses"] if x[0] == k]
    want = [(5000 + at + lat, 1), (5000 + at + x["dur"] // 16 + lat, 0)]
    assert good == want
    tb = ch.tables[k]
    tb.pulses[0].dur += 16
    assert pins() != want
    tb.pulses[0].dur -= 16
    tb.pulses[0].gain = 1
    assert pins() != want


def test_the_scope_test_runs_dry(image, tmp_path):
    r, out = dry(image["images"], tmp_path, IMG, "q2t31_trig", "--tone", "readout.tone", "--freq", "750")
    assert r == 0 and "Traceback" not in out and "will drive DAC" in out, out[-3000:]
    r, out = dry(image["images"], tmp_path, IMG, "q2t31_trig", "--trig", "gate", "--pins", "PMOD1_3")
    assert r == 0 and "Traceback" not in out and "will drive no DAC" in out, out[-3000:]


def test_trains_run_dry_and_a_lost_pulse_or_row_is_seen(image, tmp_path):
    a = ("--tones", "coupler.a", "coupler.d", "--slots", "44", "8", "--cycles", "30")
    r, out = dry(image["images"], tmp_path, IMG, "q2t32_trains", *a)
    assert r == 0 and "fault" not in out and "will drive no DAC" in out, out[-3000:]
    for fault in ("drop", "row"):
        r, out = dry(image["images"], tmp_path, IMG, "q2t32_trains", *a, "--dry-fault", fault)
        assert r != 0 and "frames off by" in out, out[-3000:]
