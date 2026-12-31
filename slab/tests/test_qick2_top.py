"""QICK II configurator (firmware/qick2/q2cfg): every check fires on a configuration that breaks
it, with a message that says what to do; good configurations generate; the board tests' dry runs
pass. Mutation check of the configurator: slab/tests/qick2_top_mutants.py."""
import copy
import json
import os
import re
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
Q2 = os.environ.get("Q2_DIR") or os.path.join(REPO, "firmware", "qick2")   # Q2_DIR: a mutated copy (qick2_top_mutants.py)
sys.path.insert(0, Q2)
from q2cfg import schema, estimate, gen  # noqa: E402

GOOD = {"name": "t1", "channels": [{"name": "q0", "dac": "00", "tones": [{"name": "drive"}, {"name": "ro"}]}],
        "captures": [{"name": "c0", "adc": "20"}]}


def bad(**edits):
    c = copy.deepcopy(GOOD)
    for k, v in edits.items():
        cur = c
        path = k.split("__")
        for p in path[:-1]:
            cur = cur[int(p)] if p.isdigit() else cur[p]
        if v is DEL:
            del cur[path[-1]]
        else:
            cur[path[-1] if not path[-1].isdigit() else int(path[-1])] = v
    return c


DEL = object()

# (configuration, a phrase the error must contain)
CASES = [
    (bad(extra=1), "'extra': not a field"),
    (bad(schema=2), "this configurator reads schema 1"),
    (bad(name="Bad Name"), "lower-case letters"),
    (bad(name=DEL), "give the build a name"),
    (bad(board="zcu111"), "only zcu216-rfbv2"),
    (bad(clocks={"N": 41}), "use 35..40"),
    (bad(clocks={"N": 34}), "use 35..40"),
    (bad(clocks={"plan": "standard"}), "only \"integer\""),
    (bad(clocks={"M": 1}), "clocks.M: not a field"),
    (bad(rf_board={"dac_slots": ["rf_out"]}), "four entries"),
    (bad(rf_board={"adc_slots": ["rf_in", "x", "rf_in", "rf_in"]}), "four entries"),
    (bad(rf_board={"dac_slots": ["none", "dc_out", "rf_out", "none"]}), "which has no card"),
    (bad(channels__0__dac="0"), "two digits"),
    (bad(channels__0__dac="44"), "two digits"),
    (bad(channels=[{"dac": "00"}, {"dac": "00"}]), "already used by channels[0]"),
    (bad(channels__0__kind="multi-tone"), "not built by this configurator yet"),
    (bad(channels__0__kind="weird"), "one of full-band"),
    (bad(channels__0__tones=[]), "1 to 8 tones"),
    (bad(channels__0__tones=[{}] * 9), "1 to 8 tones"),
    (bad(channels__0__tones=["x"]), "each tone is a table"),
    (bad(channels=["x"]), "each channel is a table"),
    (bad(channels__0__tones__0__envelope_words=100), "one of 32, 64, 128"),
    (bad(channels__0__tones__0__envelope_words=8192), "only up to 4096 is built"),
    (bad(channels__0__tones__0__colour=1), "colour: not a field"),
    (bad(channels=[{"dac": "%d%d" % (t, b), "tones": [{}] * 4} for t in (0, 2) for b in range(3)]), "UltraRAMs"),
    (bad(channels=[], captures=[]), "no DAC channel and no capture"),
    (bad(captures__0__adc="2"), "two digits, ADC tile"),
    (bad(captures__0__adc="00"), "only ADC tiles 1 and 2"),
    (bad(captures__0__adc="12"), "which has no card"),
    (bad(captures__0__words=100), "512, 1024, 2048 or 4096"),
    (bad(captures=[{"adc": "20"}, {"adc": "20"}]), "already captured by captures[0]"),
    (bad(captures=["x"]), "each capture is a table"),
    (bad(captures__0__name="q0"), "names used twice"),
    (bad(floorplan="left"), "one of tone-rows"),
    (bad(readouts=["x"]), "each readout is a table"),
    (bad(readouts=[{"adc": "2"}]), "two digits, ADC tile"),
    (bad(readouts=[{"adc": "12"}]), "which has no card"),
    (bad(channels__0__tones__1__kind="multi", channels__0__tones__1__count=1), "2..16 tones in a multi-tone block"),
    (bad(channels__0__tones__1__kind="multi", channels__0__tones__1__count=17), "2..16 tones in a multi-tone block"),
    (bad(channels__0__tones__1__kind="multi", channels__0__tones__1__sets=3), "a power of two, 1..256"),
    (bad(channels__0__tones__1__kind="multi", channels__0__tones__1__count=8), "at most 8"),
    (bad(channels__0__tones__1__count=3), "only for kind = \"multi\""),
    (bad(channels__0__tones__1__kind="many"), "single (a player and a generator) or multi"),
    (bad(channels__0__tones__1__kind="multi", channels__0__tones__1__band="half"), "full (q2_mtone"),
    (bad(channels__0__tones__1__band="limited"), "band: only for kind"),
    (bad(readouts=[{"adc": "20", "kind": "ddc"}]), "candidate B"),
    (bad(readouts=[{"adc": "20", "kind": "pfb"}]), "one of full-band, ddc"),
    (bad(readouts=[{"adc": "20", "weight_clocks": 100}]), "256, 512, 1024, 2048 or 4096"),
    (bad(readouts=[{"adc": "20", "templates": 5}]), "4, 8, 16, 32 or 64"),
    (bad(readouts=[{"adc": "20", "results": 100}]), "512, 1024, 2048 or 4096."),
    (bad(readouts=[{"adc": "20", "colour": 1}]), "readouts[0].colour: not a field"),
    (bad(readouts=[{"adc": "20", "name": "q0"}]), "readout names used twice"),
    (bad(readouts=[{"adc": "2%d" % (k % 4)} for k in range(33)]), "at most 32"),
    (bad(conductor=[{}, {}]), "one conductor per build"),
    (bad(conductor="riscq"), "a table"),
    (bad(conductor={"core": "ibex"}), "only \"riscq\""),
    (bad(conductor={"memory_kb": 12}), "4, 8, 16, 32 or 64"),
    (bad(conductor={"cache": 1}), "conductor.cache: not a field"),
    (bad(channels=[], conductor={}), "needs at least one tone"),
    (bad(conductor={"cmd_slice": 1}), "conductor.cmd_slice = 1: true or false"),
]


@pytest.mark.parametrize("cfg,phrase", CASES, ids=[p for _, p in CASES])
def test_check_fires(cfg, phrase):
    with pytest.raises(schema.ConfigErrors) as e:
        schema.normalize(cfg)
    assert phrase in str(e.value), str(e.value)


def test_not_a_table():
    with pytest.raises(schema.ConfigErrors):
        schema.normalize([1, 2])


def test_good_and_defaults():
    c, w = schema.normalize(GOOD)
    assert w == []
    assert c["clocks"] == {"plan": "integer", "N": 39}
    assert c["rf_board"]["dac_slots"] == ["rf_out", "dc_out", "rf_out", "none"]
    assert c["channels"][0]["tones"][0]["envelope_words"] == 4096
    assert c["conductor"] is None


def test_warnings():
    c, w = schema.normalize(bad(channels__0__dac="10"))         # slot 1: DC Out card
    assert any("dc_out card" in x for x in w)


def test_warning_shared_adc_readouts():
    """Several full-band readouts on one ADC: allowed, one warning per extra readout."""
    c, w = schema.normalize(bad(readouts=[{"adc": "20"}, {"adc": "20"}, {"adc": "21"}]))
    assert [x for x in w if "also read out by readouts[0]" in x] == [
        x for x in w if x.startswith("readouts[1].adc")] and len([x for x in w if "also read out" in x]) == 1


def test_warning_floorplan_with_multi_tone():
    c, w = schema.normalize(bad(channels__0__tones__1__kind="multi"))
    assert any("multi-tone block like one generator" in x for x in w)
    c, w = schema.normalize(bad(channels__0__tones__1__kind="multi", floorplan="none"))
    assert not any("multi-tone block like one generator" in x for x in w)


@pytest.mark.parametrize("cfgfile", sorted(f for f in os.listdir(os.path.join(Q2, "configs")) if f.endswith(".toml")))
def test_configs_generate(cfgfile, tmp_path):
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", cfgfile)))
    text, e = estimate.report(c)
    assert "total" in text
    r = gen.generate(c, str(tmp_path), uid=0x12345678)
    d = json.load(open(tmp_path / ("%s.q2.json" % c["name"])))
    assert d["uid"] == "0x12345678" and d["cfg_hash"] == "0x%08X" % gen.cfg_hash(c)
    regions = [x["region"] for x in d["regions"]]
    assert len(set(regions)) == len(regions)
    core = open(tmp_path / ("q2_core_%s.sv" % c["name"].replace("-", "_"))).read()
    assert core.count("qick2_player_axi #(") == sum(len(ch["tones"]) for ch in c["channels"]) + len(c.get("triggers", []))
    assert ("q2_cond #(" in core) == bool(c.get("conductor"))
    shell = open(tmp_path / ("shell_%s.tcl" % c["name"].replace("-", "_"))).read()
    assert "M_AXI_Q2/Reg" in shell
    assert ("create_hier_cell_rfb_control" in shell) == bool(c.get("rf_board", {}).get("present"))
    for f in open(tmp_path / ("sources_%s.f" % c["name"].replace("-", "_"))).read().split():
        assert os.path.exists(tmp_path / f), f


def test_same_config_same_hash():
    a, _ = schema.normalize(GOOD)
    b, _ = schema.normalize(json.loads(json.dumps(GOOD)))
    assert gen.cfg_hash(a) == gen.cfg_hash(b)
    c, _ = schema.normalize(bad(captures__0__words=2048))
    assert gen.cfg_hash(c) != gen.cfg_hash(a)


def test_cli(tmp_path):
    r = subprocess.run([sys.executable, os.path.join(Q2, "q2.py"), "check", os.path.join(Q2, "configs", "s1-bf1ch.toml")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    p = tmp_path / "bad.toml"
    p.write_text('name = "x"\n[[channels]]\ndac = "0"\n[[captures]]\nadc = "00"\n')
    r = subprocess.run([sys.executable, os.path.join(Q2, "q2.py"), "check", str(p)], capture_output=True, text=True)
    assert r.returncode == 2 and "2 problem(s)" in r.stderr, r.stderr
    r = subprocess.run([sys.executable, os.path.join(Q2, "q2.py"), "schema"], capture_output=True, text=True)
    assert "channels[].dac" in r.stdout


GCC = os.path.join(os.environ.get("GCC_BIN", os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin")),
                   "riscv-none-elf-gcc")


def test_stream_check_segments():
    from qick.qick2 import stream as S
    d = S.segment(S.GRID8, 20, [1, 2, 255, 0, 1], 4) + S.segment(S.SHORT32, 50, [(1, 3, 0), (2, 9, 0), (0, 12, 5)]) \
        + S.segment(S.FULL64, 50, [(1, 3, 0, 1, 7)]) + S.segment(S.SHORT32, 6, [])
    assert S.check_segments(d) == 4 and S.check_segments(b"") == 0
    for bad in (d[:-16], d[:8], b"\0" * 8 + d, d + b"\0" * 4):
        with pytest.raises(ValueError):
            S.check_segments(bad)


@pytest.mark.parametrize("extra,status,what", [
    ([], 0, None), (["--dry-fault", "drop", "--parts", "play"], 1, "every pulse counted"),
    (["--dry-fault", "order", "--parts", "pattern"], 1, "pattern: "),
    (["--dry-fault", "noflag", "--parts", "underrun"], 1, "underrun flagged")])
def test_stream_board_test_dry_run(extra, status, what, tmp_path):
    """q2t17 on the emulator with the tables and streams the test wrote; its checks catch a dropped
    gate, a wrong order and a missing underrun flag."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1-stream.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t17_stream.py"),
                        "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--gates", "5000"] + extra,
                       capture_output=True, text=True, env=env, timeout=600)
    assert r.returncode == status, r.stdout + r.stderr
    js = json.load(open(next((tmp_path / "out").glob("q2t17*.json"))))
    bad = [x["name"] for x in js["checks"] if not x["ok"]]
    assert bool(bad) == bool(what) and all(what in x for x in bad), js["checks"]


def test_conductor_stream(tmp_path):
    """[conductor] stream: absent or false it changes nothing; true needs [player] stream; the program that
    gives every shot a sequence of the conductor's choice plays, on the emulator, exactly those sequences."""
    f = os.path.join(Q2, "configs", "s3-bf1-chip-stream2.toml")
    c, _ = schema.normalize(schema.load(f))
    raw = schema.load(f)
    raw["conductor"]["stream"] = False
    c0, _ = schema.normalize(raw)
    del raw["conductor"]["stream"]
    c1, _ = schema.normalize(raw)
    assert c0 == c1 and gen.cfg_hash(c0) == gen.cfg_hash(c1) != gen.cfg_hash(c)
    t0 = gen.gen_core(c0, gen.plan(c0))
    assert ".COND(1)" not in t0 and "cs_req" not in t0 and ".COND(1)" in gen.gen_core(c, gen.plan(c))
    raw["conductor"]["stream"], raw["player"]["stream"] = True, False
    with pytest.raises(schema.ConfigErrors, match="conductor.stream = true needs"):
        schema.normalize(raw)
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC")
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import stream as S, stream_drv, top_emu, player_drv as drv
    from qick.qick2.player_emu import Fixed, Tables
    img = tmp_path / "img"
    desc = gen.generate(c, str(img), uid=1)["desc"]
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s"), os.path.join(Q2, "sw", "s3_stream.c"),
                    str(c["conductor"]["memory_kb"]), f"-I{img}"], check=True)
    words = [int(x, 16) for x in open(img / "s.hex").read().split()]
    rng, mem, seqs, dr = np.random.default_rng(2), stream_drv.FakeMem(), [], b""
    for k in range(8):
        seqs.append(rng.integers(0, 4, 50 + 10 * k))
        b = S.segment(S.GRID8, 4 * len(seqs[-1]), seqs[-1], 4)
        mem.write(1024 * (8 + k), b)
        dr += int(8 + k | len(b) // 8 << 32).to_bytes(8, "little")
    mem.write(1024 * 4, dr)
    em, nt, shots, seed = top_emu.Q2Emu(desc), len(desc["tones"]), 7, 99
    em.stream_memory(mem.read)
    for i in range(nt):
        tb = Tables(drv.default_cfg())
        for p in range(4):
            tb.pulse(freq=1000 * (p + 1), phase=0, gain=100 + p, env=0, dur=32)
        for s in (0, 1):
            tb.block([], length=3000, next=Fixed(2 * s + 1))
            tb.block([], length=8, reps=1)
        em.tables(i, (tb.cfg, tb), stream=[1, 3], opens={0: 0, 2: 1})
    r = em.run_conductor(words, params=[shots, 6000, 2500, 4, 3, seed, nt, 5], until=60000)
    x, draws = seed, []
    for _ in range(shots * nt):
        x = (x ^ x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x = (x ^ x << 5) & 0xFFFFFFFF
        draws.append(x & 7)
    assert r.marks == draws + [0x80000000 | shots] and len(set(draws)) > 3
    for i, n in enumerate(desc["tones"]):
        res = r.tones[n["name"]]
        assert [e.gain - 100 for e in res.pulses] == [g for s in range(shots) for g in seqs[draws[s * nt + i]]]
        assert not any(r.flags[n["name"]].values())
    em.stream_memory(mem.read)
    with pytest.raises(ValueError, match="never written"):
        em.ps_push(10, 0, drv.cmd_start_at(0, 3000))
        em.run_conductor(words, params=[0, 6000, 2500, 4, 3, seed, nt, 5], until=9000)


@pytest.mark.parametrize("script", ["q2t00_identify", "q2t01_tone", "q2t02_overlap", "q2t03_conductor", "q2t04_feedback",
                                    "q2t05_avg", "q2t06_sweep", "q2t07_floor", "q2t08_startslip"])
def test_board_test_dry_runs(script, tmp_path):
    cfg = {"q2t05_avg": "s3-bf1-chip-n35-avg.toml", "q2t06_sweep": "s3-bf1-chip-n35-avg.toml",
           "q2t07_floor": "s3-bf1-chip-n35-mtbl6-avg-opt.toml"}.get(script, "s3-bf1-chip.toml")
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", cfg)))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    open(img / "s2_test.hex", "w").write("00000013\n" * 8)
    if script in ("q2t04_feedback", "q2t05_avg", "q2t06_sweep", "q2t07_floor"):
        if not os.path.exists(GCC):
            pytest.skip("no RISC-V GCC to build the conductor program")
        prog = dict(q2t04_feedback="s3_reset", q2t05_avg="s3_avg", q2t06_sweep="s3_sweep", q2t07_floor="s3_sweep")[script]
        subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / prog), os.path.join(Q2, "sw", prog + ".c"),
                        "16", f"-I{img}"], check=True)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                        "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")],
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    if script == "q2t06_sweep":
        # the band-limited readout block (images R .. U2): rspec and rabi through tone sets
        c2, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6-avg-opt.toml")))
        img2 = tmp_path / "img2"
        gen.generate(c2, str(img2), uid=0x12345679)
        subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img2 / "s3_sweep"), os.path.join(Q2, "sw", "s3_sweep.c"),
                        "16", f"-I{img2}"], check=True)
        for exp in ("rspec", "rabi"):
            r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                                "--image", str(img2), "--dry-run", "--out", str(tmp_path / "out"), "--exp", exp,
                                "--steps", "5", "--shots", "2", "--reps", "2"],
                               capture_output=True, text=True, env=env, timeout=300)
            assert r.returncode == 0, "mtbl " + exp + r.stdout + r.stderr
        for exp in ("rspec", "qspec", "rabi", "rabilen", "t1", "ramsey", "roamp"):
            extra = ["--sigma-ns", "20", "--detune", "1"] if exp == "ramsey" else []
            r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                                "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--exp", exp,
                                "--steps", "5", "--shots", "2", "--reps", "2"] + extra,
                               capture_output=True, text=True, env=env, timeout=300)
            assert r.returncode == 0, exp + r.stdout + r.stderr
    if script == "q2t07_floor":
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--parts", "all",
                            "--reps", "2", "--batches", "2", "--held", "2"],
                           capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == 0 and "VERDICT step per option" in r.stdout, r.stdout + r.stderr
    if script == "q2t05_avg":
        # the emulator comparison under a time limit; the measured data saved before it
        out = tmp_path / "out5"
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(out), "--emu-timeout-s", "0.01"],
                           capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == 0 and "emulator comparison stopped" in r.stdout, r.stdout + r.stderr
        assert any(f.endswith("_measured.npz") for f in os.listdir(out))
    if script == "q2t08_startslip":
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--starts", "8",
                            "--dry-slip"], capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode != 0 and "at the slip step" in r.stdout, r.stdout + r.stderr
        # a second-zone carrier given directly, at an amplitude of 0.5
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--starts", "4",
                            "--freq", "6809.4", "--amp", "0.5"],
                           capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == 0 and "second Nyquist zone" in r.stdout + r.stderr, r.stdout + r.stderr
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--starts", "4",
                            "--amp", "0.5", "--max-amp", "0.4"], capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode != 0 and "limit" in r.stdout + r.stderr, r.stdout + r.stderr
    if script == "q2t04_feedback":
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out"), "--thr", "0"],
                           capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == 0 and "emulator pushes as many words" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("cfg", ["s3-bf1-chip.toml", "s3-bf1-chip-n35-mtbl6.toml"])
def test_emulator_runs_feedback_program(tmp_path, cfg):
    """The image emulator runs the feedback program of the configuration: a drive pulse exactly in
    the rounds whose bit is 1, at T0 + i PERIOD + TFB (player time + offset). With a band-limited
    readout block the block's player leads by its latency (its commands reach it that much later in
    its own time) and the drive's TFB is the image's without a block."""
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC")
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top_emu, player_drv as drv
    from qick.qick2.player_emu import Slot
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", cfg)))
    img = tmp_path / "img"
    out = gen.generate(c, str(img), uid=1)
    lead = out["desc"]["tones"][1]["player"]["lead"]
    assert lead == (47 if "mtbl" in cfg else 0) and out["desc"]["tones"][0]["player"]["lead"] == 0
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s3"), os.path.join(Q2, "sw", "s3_reset.c"), "16",
                    f"-I{img}"], check=True)
    words = [int(x, 16) for x in open(img / "s3.hex").read().split()]
    em = top_emu.Q2Emu(out["desc"])
    cfg = drv.default_cfg()
    ro = drv.compile_pulses([dict(t=0, freq=0x0A000000, gain=Slot(0), env=0, dur=1024)], cfg, length=72)
    dr = drv.compile_pulses([dict(t=0, freq=0x0A3D70A4, gain=9000, env=1, dur=32)], cfg, length=8)
    em.tables("drive", (cfg, dr))
    em.tables("readout", (cfg, ro))
    em.template("ro0", 0, 4 * 0x0A000000, 0, 127)
    bits = [1, 0, 1, 1, 0, 0, 1, 0]
    em.measure_with(lambda w: bits[w.seq])
    r = em.run_aligned(words, dr[1] | (ro[1] << 8) | (8 << 16), 100000)
    assert r.marks[0] == 100000
    starts = sorted(e.t + r.tones["drive"].t0 for e in r.tones["drive"].pulses)
    off = out["desc"]["timing"]["player_time_offset"]
    tfb = out["desc"]["timing"]["s3_tfb"]
    assert starts == [100000 + 600 * i + tfb + off for i, b in enumerate(bits) if b]
    assert not any(r.flags["drive"].values()) and len(r.windows) == 8
    assert not any(r.flags["readout"].values()) and len(r.tones["readout"].pulses) == 8
    assert "#define Q2_S3_TFB %d " % tfb in open(img / "q2_build.h").read()


def test_emulator_player_lead(tmp_path):
    """A band-limited block's player runs 47 G ahead: a startAt pushed with notice enough for the
    drive (30 G after its arrival) is late on the block; with 100 G both play, at the same T."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top_emu, player_drv as drv
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6.toml")))
    desc = gen.generate(c, str(tmp_path), uid=1)["desc"]
    cfg = drv.default_cfg()
    tb = drv.compile_pulses([dict(t=0, freq=0, gain=9000, env=0, dur=32)], cfg, length=8)
    got = {}
    for notice in (30, 100):
        em = top_emu.Q2Emu(desc)
        em.tables("drive", (cfg, tb))
        em.tables("readout", (cfg, tb))
        T = 1000 + top_emu.CMD_DELAY + desc["timing"]["player_time_offset"] + notice
        em.ps_push(1000, 0, drv.cmd_start_at(tb[1], T))
        em.ps_push(1000, 1, drv.cmd_start_at(tb[1], T))
        r = em.run_conductor([0x0000006F], until=5000)              # "j .": the PS pushes only
        got[notice] = (r.flags["drive"]["late"], r.flags["readout"]["late"],
                       [e.t + r.tones[n].t0 for n in ("drive", "readout") for e in r.tones[n].pulses], T)
    assert got[30][:2] == (False, True) and got[30][2][0] == got[30][3] and got[30][2][1] > got[30][3]
    assert got[100][:2] == (False, False) and got[100][2] == [got[100][3]] * 2


def test_board_test_dry_runs_band_limited(tmp_path):
    """Image R's configuration (six readout tones in a band-limited block): the tone tests write the
    block's tone set 0; q2t04 with six readout frequencies passes, and frequencies wider than the
    block's passband stop before anything plays (ABORT, exit 3)."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    open(img / "s2_test.hex", "w").write("00000013\n" * 8)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    runs = [("q2t01_tone", ["--freq", "2000"], 0), ("q2t02_overlap", ["--freq1", "1500", "--freq2", "2000"], 0),
            ("q2t03_conductor", ["--freq1", "1500", "--freq2", "2000"], 0)]
    if os.path.exists(GCC):
        subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s3_reset"), os.path.join(Q2, "sw", "s3_reset.c"),
                        "16", f"-I{img}"], check=True)
        six = ["--freq-r", "1800", "1900", "2000", "2100", "2200", "2300", "--freq-q", "1500", "--thr", "0"]
        runs += [("q2t04_feedback", six, 0),
                 ("q2t04_feedback", ["--freq-r", "1500", "2500", "--freq-q", "1500", "--thr", "0"], 3)]
    for script, extra, rc in runs:
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")] + extra,
                           capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == rc, (script, extra, r.stdout + r.stderr)
        if rc == 3:
            assert "band-limited" in r.stdout


def test_board_test_zone2_and_late_start(tmp_path):
    """Dry runs: tones above fs/2 play in DAC zone 2 (q2t01, q2t02 with --zone 2); a start time that
    has passed when everything is written (--lead-ms 0) stops q2t01 with ERROR and a LateError that
    says to increase the lead, not with an analysis of the wrong samples."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-avg.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    base = lambda s: [sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", s + ".py"),
                      "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")]
    r = subprocess.run(base("q2t01_tone") + ["--freq", "5500"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    js = json.load(open(sorted((tmp_path / "out").glob("q2t01*.json"))[-1]))
    assert js["measured"]["DAC 00 Nyquist zone"]["value"] == 2
    r = subprocess.run(base("q2t02_overlap") + ["--freq1", "5000", "--freq2", "5500", "--zone", "2"],
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    r = subprocess.run(base("q2t01_tone") + ["--freq", "9000"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 3 and "zones 1 and 2" in r.stdout, r.stdout
    r = subprocess.run(base("q2t01_tone") + ["--freq", "2000", "--lead-ms", "0"], capture_output=True, text=True,
                       env=env, timeout=300)
    assert "ERROR LateError" in r.stdout and "increase the lead" in r.stdout, r.stdout


def test_board_test_limits(tmp_path):
    """No limit on amplitude or attenuation by default; --max-amp sets one."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s1-bf1ch.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    base = [sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t01_tone.py"),
            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")]
    for extra, refused in ((["--amp", "0.5"], False), (["--amp", "1"], False), (["--dac-att", "0", "0"], False), (["--adc-att", "0"], False),
                           (["--amp", "0.5", "--max-amp", "0.4"], True), (["--amp", "1.1"], True)):
        r = subprocess.run(base + extra, capture_output=True, text=True, env=env, timeout=300)
        assert (r.returncode == 3 and "above the limit" in r.stdout) == refused, r.stdout
        assert refused or r.returncode in (0, 1), r.stdout             # it ran; whether the tone is found is not the question here


def test_warning_fast_clock():
    c, w = schema.normalize(bad(clocks={"N": 40}))
    assert any("above 599.04 MHz" in x for x in w), w


def test_clock_path_tiles_enabled():
    """No tile hopping: every converter tile between a used tile and the clock distribution
    tile is enabled (block 0 fed zeros when no channel uses it). Vivado refuses DAC 0 fed from
    tile 2 with tile 1 off (IP_Flow 19-3478)."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s1-bf1ch.toml")))
    P = gen.plan(c)
    assert P["dac_tiles"] == [0, 1, 2] and P["filler_dac"] == ["10", "20"]
    pr = gen.rfdc_props(c, P)
    assert pr["DAC_Slice10_Enable"] == "true" and pr["DAC1_Clock_Source"] == "6" and pr["DAC2_Clock_Dist"] == "1"


def test_build_dir_has_shell_ip(tmp_path):
    """The shell's QICK IP (qick_vec2bit in rfb_control) is copied into the build directory and
    put on the IP repository path (else BD 5-390: IP definition not found)."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s1-bf1ch.toml")))
    gen.generate(c, str(tmp_path), uid=1)
    assert (tmp_path / "ip" / "qick_vec2bit" / "component.xml").exists()
    assert "ip_repo_paths [list $here/ip]" in open(tmp_path / "build_s1_bf1ch.tcl").read()


def test_floorplan_rows():
    """Each tone's player and generator in one clock-region row X0..X3 (UltraRAM column), rows 3+i;
    none for floorplan = "none"."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml")))
    c["floorplan"] = "tone-rows"
    P = gen.plan(c)
    x = gen.gen_xdc(c, P)
    for i in range(3):
        assert f"resize_pblock pb_tone{i} -add {{CLOCKREGION_X0Y{3+i}:CLOCKREGION_X3Y{3+i}}}" in x
        assert f"u_core/u_player{i} u_core/u_gen{i}" in x
    c["floorplan"] = "none"
    assert "create_pblock" not in gen.gen_xdc(c, P)


def test_clock_root_and_crossings():
    """G and R share one clock root, set in the constraints (the HDL attribute did not survive
    synthesis); the readout's command word has its 2-G multicycle, only with a readout."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml")))
    x = gen.gen_xdc(c, gen.plan(c))
    assert "set_property CLOCK_DELAY_GROUP q2_gr [get_nets -of_objects [get_pins {u_bufg_g/O u_bufg_r/O}]]" in x
    assert f"set_property USER_CLOCK_ROOT {gen.CLOCK_ROOT} [get_nets -of_objects [get_pins {{u_bufg_g/O u_bufg_r/O}}]]" in x
    assert x.count("u_ro*/g_w_reg*") == 2 and "set_multicycle_path 2 -setup -start" in x
    c1, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s1-bf1ch.toml")))
    assert "g_w_reg" not in gen.gen_xdc(c1, gen.plan(c1))


def test_nyquist_zone_check():
    """A declared band across an ADC or DAC Nyquist-zone edge (n fs / 2, within the guard) gets a
    warning naming the edge and the clocks.N values that avoid it; a clean band gets none."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    raw["clocks"]["N"] = 39                                   # ADC 2396.16 MS/s: edges 5990.4, 7188.48
    raw["readouts"][0]["band_MHz"] = [6100, 7100]
    c, w = schema.normalize(raw)
    assert not [x for x in w if "Nyquist" in x]
    raw["readouts"][0]["band_MHz"] = [6100, 7150]             # 38.48 MHz from 7188.48
    c, w = schema.normalize(raw)
    z = [x for x in w if "Nyquist" in x]
    assert len(z) == 1 and "7188.48" in z[0] and "readouts[0]" in z[0]
    raw["readouts"][0]["band_MHz"] = [6100, 7100]
    raw["zone_guard_MHz"] = 100
    assert [x for x in schema.normalize(raw)[1] if "Nyquist" in x]
    raw["zone_guard_MHz"] = 50
    raw["channels"][0]["band_MHz"] = [4000, 5000]             # DAC 9584.64 MS/s: edge 4792.32
    z = [x for x in schema.normalize(raw)[1] if "Nyquist" in x]
    assert len(z) == 1 and "4792.32" in z[0] and "DAC" in z[0]
    raw["channels"][0]["band_MHz"] = [5000, 4000]
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(raw)


def test_conductor_clock():
    """conductor.clock: G/2 (default) puts the conductor on R with q2_cond_cdc; G keeps it on G."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    c, _ = schema.normalize(raw)
    assert c["conductor"]["clock"] == "G/2"
    v = gen.gen_core(c, gen.plan(c))
    assert "q2_cond_cdc" in v and ".gclk(rclk), .gresetn(rresetn), .t_now(t_c)" in v
    assert "#define Q2_COND_CLK_DIV 2" in gen.gen_c_header(c, gen.plan(c))
    raw["conductor"]["clock"] = "G"
    cg, _ = schema.normalize(raw)
    vg = gen.gen_core(cg, gen.plan(cg))
    assert "q2_cond_cdc" not in vg and ".gclk(gclk), .gresetn(gr_cond), .t_now(t_now), .res_set_g" in vg
    raw["conductor"]["clock"] = "G/4"
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(raw)


def test_small_envelopes(tmp_path):
    """Small envelopes: LUT RAM up to 64 words, block RAM up to 512, no UltraRAM; a warning (not yet
    timed in a full build); generate refuses only with a generator without ENV_MEM; the estimate counts them."""
    from q2cfg import board, estimate
    assert [board.env_memory(w) for w in (32, 64, 128, 512, 1024, 4096)] == \
        ["lutram", "lutram", "block", "block", "ultra", "ultra"]
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    raw["channels"][0]["tones"][1]["envelope_words"] = 64
    c, w = schema.normalize(raw)
    assert any("LUT RAM" in x and "ENV_MEM" in x for x in w)
    rows = estimate.estimate(c)["rows"]
    r = [x for x in rows if "64 env words, LUT RAM" in x[0]]
    assert r and r[0][2][3] == 0 and r[0][2][0] > 7239
    assert gen.generator_memory_option()
    out = gen.generate(c, str(tmp_path), uid=1)
    assert any(f.endswith("sg_b_envmem.sv") for f in out["files"]) or os.path.exists(tmp_path / "src" / "sg_b_envmem.sv")
    c["floorplan"] = "tone-rows"
    assert "pb_tone1" not in gen.gen_xdc(c, gen.plan(c)) and "pb_tone2" in gen.gen_xdc(c, gen.plan(c))


def test_generator_pipeline_options():
    """generator.pipe_*: passed to every axis_sg_b_v1 instance; the DAC latency in the description
    and the C header follows; out-of-range values are refused."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    raw["generator"] = dict(pipe_in=0, pipe_ph=0, pipe_out=0, pipe_dsp=0)
    c0, _ = schema.normalize(raw)
    t0 = gen.timing(c0)
    assert t0["dac_latency"] == gen.TIMING["dac_latency"] and t0["gen_pipe_clocks"] == 0
    raw["generator"] = dict(pipe_in=1, pipe_ph=1, pipe_out=1, pipe_dsp=3)
    c, _ = schema.normalize(raw)
    t = gen.timing(c)
    assert t["gen_pipe_clocks"] == 5 and t["dac_latency"] == t0["dac_latency"] + 5
    assert t["loop_adc_to_dac"] == t0["loop_adc_to_dac"]    # the window follows Q2_DAC_LATENCY
    assert t["player_time_offset"] == t0["player_time_offset"]
    core = gen.gen_core(c, gen.plan(c))
    n = len(gen.plan(c)["tones"])
    assert core.count(".PIPE_IN(1), .PIPE_PH(1), .PIPE_DSP(3), .PIPE_OUT(1)") == n
    h = gen.gen_c_header(c, gen.plan(c))
    assert f"#define Q2_DAC_LATENCY {t['dac_latency']} " in h and "#define Q2_GEN_PIPE 5 " in h
    for bad in (dict(pipe_in=2), dict(pipe_dsp=4), dict(pipe_x=1)):
        raw["generator"] = bad
        with pytest.raises(schema.ConfigErrors):
            schema.normalize(raw)


def test_reset_copies_and_time_multicycle():
    """One registered G reset copy per block (dont_touch); the G-to-R time copies (tg2) load at R
    edges and have a 2-G multicycle into R."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml")))
    P = gen.plan(c)
    v = gen.gen_core(c, P)
    assert "(* dont_touch = \"true\" *) reg gr_sys" in v and ".aresetn(gr_p0)" in v and ".aresetn(gr_g0)" in v
    assert ".gresetn(gr_ro0)" in v and ".gresetn(gresetn)" not in v and ".aresetn(gresetn)" not in v
    x = gen.gen_xdc(c, P)
    assert "set_multicycle_path 2 -setup -start -from [get_cells -hier -filter {NAME =~ *tg2_reg*" in x
    assert ".g_redge(g_redge), .t_now_g(t_now)" in v


def test_deliver(tmp_path):
    """deliver: copies a finished build, writes build.json with the files and sha256 entries the
    board-test harness checks, and refuses a build whose timing was not met."""
    import json as _json
    from q2cfg import deliver
    b = tmp_path / "b"
    b.mkdir()
    info = dict(kind="qick2", name="t-img", uid="0x12345678", cfg_hash="0x1", description="t-img.q2.json")
    (b / "build.json").write_text(_json.dumps(info))
    (b / "t-img.q2.json").write_text(_json.dumps(dict(uid="0x12345678", conductor=None)))
    (b / "q2_t_img.bit").write_bytes(b"bit")
    (b / "q2_t_img.hwh").write_text("hwh")
    (b / "build.log").write_text("BUILD_TIMING WNS=-0.017 WHS=0.010 NOT_MET\n")
    with pytest.raises(deliver.DeliverError):
        deliver.deliver(str(b), str(tmp_path / "o"))
    (b / "build.log").write_text("BUILD_TIMING WNS=-0.017 WHS=0.010 NOT_MET\nBUILD_TIMING WNS=0.101 WHS=0.010 met\n")
    out = deliver.deliver(str(b), str(tmp_path / "o"))
    bj = _json.load(open(tmp_path / "o" / "build.json"))
    assert bj["files"] == {"bit": "q2_t_img.bit", "hwh": "q2_t_img.hwh"} and out["timing"]["met"]
    assert bj["sha256"]["bit"] == deliver.sha256(str(tmp_path / "o" / "q2_t_img.bit"))
    import sys as _sys
    _sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "board-tests", "qick2"))
    import q2_harness
    info2, files = q2_harness.find_build(str(tmp_path / "o"))
    assert os.path.exists(files["bit"]) and os.path.exists(files["desc"])
    # --add-programs: a copy with the programs it lacks; what it had stays byte for byte
    if os.path.exists(GCC):
        (tmp_path / "o" / "t-img.q2.json").write_text(_json.dumps(dict(uid="0x12345678",
                                                                       conductor=dict(memory_kb=16))))
        (tmp_path / "o" / "s2_test.hex").write_text("00000013\n")
        bj["files"]["s2_test"] = "s2_test.hex"
        bj["sha256"]["s2_test"] = deliver.sha256(str(tmp_path / "o" / "s2_test.hex"))
        (tmp_path / "o" / "build.json").write_text(_json.dumps(bj))
        (tmp_path / "o" / "q2_build.h").write_text("#define Q2_RAM_BYTES 16384u\n")
        out2 = deliver.add_programs(str(tmp_path / "o"), str(tmp_path / "o2"))
        assert out2["from_delivery"] == dict(name="o", added=[])          # no readout: nothing to add
        assert (tmp_path / "o2" / "s2_test.hex").read_text() == "00000013\n"
        with pytest.raises(deliver.DeliverError):
            deliver.add_programs(str(tmp_path / "o"), str(tmp_path / "o2"))   # exists
        (tmp_path / "o" / "q2_t_img.bit").write_bytes(b"other")
        with pytest.raises(deliver.DeliverError):
            deliver.add_programs(str(tmp_path / "o"), str(tmp_path / "o3"))   # bitstream changed


def test_place_directive():
    """place_directive reaches the build script; the default is left out of the normalized
    configuration (existing hashes unchanged); an unknown directive is refused."""
    base = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    c, _ = schema.normalize(dict(base, place_directive="EarlyBlockPlacement"))
    assert "place_directive" not in c
    c, _ = schema.normalize(dict(base, place_directive="ExtraTimingOpt"))
    assert c["place_directive"] == "ExtraTimingOpt"
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(dict(base, place_directive="Bogus"))


def test_floorplan_pairs():
    """floorplan "pairs": each tone's player and generator get the two-row band nearest its DAC
    tile (UltraRAM tones only bands with UltraRAM), readouts/captures and summing stages the side
    columns at the converter rows; a configuration with more pairs than bands is refused."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    raw["floorplan"] = "pairs"
    c, _ = schema.normalize(raw)
    P = gen.plan(c)
    fp, prob = gen.pairs_plan(c, P)
    assert prob is None
    # DAC 00 (tile 0, row 4): tones 0 and 1; DAC 10 (tile 1, row 5): tone 2; ADC 20 (row 2)
    assert fp["pairs"] == [(0, 4, 5), (1, 2, 3), (2, 6, 7)] and fp["adc"] == (2, 3) and fp["dac"] == (4, 5)
    x = gen.gen_xdc(c, P)
    assert "resize_pblock pb_pair0 -add {CLOCKREGION_X0Y4:CLOCKREGION_X3Y5}" in x
    assert "add_cells_to_pblock pb_ro [get_cells [list u_core/u_ro0 u_core/u_cap0]]" in x
    assert "add_cells_to_pblock pb_sum [get_cells [list u_core/u_sum0 u_core/u_sum1]]" in x
    # four UltraRAM tones: only three bands have UltraRAM
    raw2 = copy.deepcopy(raw)
    ch = raw2["channels"][1]
    ch["tones"] = ch["tones"] + [dict(copy.deepcopy(ch["tones"][0]), name="extra")]
    c2, _ = schema.normalize(raw2)
    if sum(board_ultra for board_ultra in (gen.board.env_memory(t["env_words"]) == "ultra" for t in gen.plan(c2)["tones"])) > 3:
        with pytest.raises(ValueError):
            gen.gen_xdc(c2, gen.plan(c2))


def test_time_zero_flag_copies():
    """With a generator that has option TZ_FLAG, q2_sys makes one registered copy of t_now == 0 per
    generator and each generator takes its own copy (TZ_FLAG = 1)."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml")))
    P = gen.plan(c)
    v = gen.gen_core(c, P)
    n = len(P["tones"])
    if not gen.generator_tz_flag_option():
        assert "t_zero" not in v
        return
    assert f".NZ({n})) u_sys" in v and ".t_zero(t_zero)" in v
    for k in range(n):
        assert f".t_time_zero(t_zero[{k}]))" in v
    assert v.count(".TZ_FLAG(1)) u_gen") == n


def test_player_pipe_field():
    """player.pipe: 12 is left out of the normalized configuration (hashes unchanged); 13 sets the
    player's PIPE (defparam on the player inside qick2_player_axi) and the description's
    timing.player_pipe; the emulator gives each player model the image's pipe."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    c12, _ = schema.normalize(dict(raw, player={"pipe": 12}))
    c0, _ = schema.normalize(raw)
    assert "player" not in c12 and gen.cfg_hash(c12) == gen.cfg_hash(c0)
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(dict(raw, player={"pipe": 14}))
    c13, _ = schema.normalize(dict(raw, player={"pipe": 13}))
    P = gen.plan(c13)
    v = gen.gen_core(c13, P)
    assert v.count(".player.PIPE = 13;") == len(P["tones"]) and "defparam" not in gen.gen_core(c0, gen.plan(c0))
    assert gen.timing(c13)["player_pipe"] == 13 and gen.timing(c0)["player_pipe"] == 12
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top_emu, player_drv
    em = top_emu.Q2Emu(dict(timing=dict(gen.timing(c13)), tones=[], readouts=[]))
    tb, _ = player_drv.compile_pulses([dict(t=0, freq=0, phase=0, gain=1000, dur=64)], player_drv.default_cfg())
    assert tb.cfg.pipe == 12 and em._with_pipe(tb).cfg.pipe == 13 and tb.cfg.pipe == 12


# ------------------------------------------------------------------ averager and UltraRAM raw burst (build P)
def _avg_cfg(**over):
    c = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-avg.toml"))
    for k, v in over.items():
        exec(k, {"c": c, "v": v})
    return c


def test_avg_config_checks():
    c, _ = schema.normalize(_avg_cfg())
    assert c["readouts"][0]["averager"] == dict(aw=15, rb=12, mem="ultra")
    assert c["captures"][0]["type"] == "q2_rawcap"
    bad = [("c['readouts'][0]['averager']['aw'] = v", 17, "averager.aw"),
           ("c['readouts'][0]['averager']['rb'] = v", 13, "averager.rb"),
           ("c['readouts'][0]['averager']['mem'] = v", "lut", "averager.mem"),
           ("c['readouts'][0]['averager'].update(mem='block', aw=v)", 14, "block RAM only up to aw = 12"),
           ("c['readouts'][0]['averager']['x'] = v", 1, "averager.x"),
           ("c['captures'][0]['words'] = v", 2048, "with type q2_rawcap"),
           ("c['captures'][0]['type'] = v", "q2_ddr", "captures[0].type"),
           ("c['readouts'][0]['averager']['aw'] = v", 16, None)]
    for stmt, val, msg in bad:
        cc = _avg_cfg(**{stmt: val})
        if msg is None:
            schema.normalize(cc)
            continue
        with pytest.raises(schema.ConfigErrors) as e:
            schema.normalize(cc)
        assert msg in str(e.value), (stmt, str(e.value))
    # UltraRAM: 24 (envelopes) + 64 (two 32768-word bursts would be 32) ... a 65536-word burst and aw 16: 24 + 32 + 32 = 88
    cc = _avg_cfg(**{"c['captures'][0]['words'] = v; c['readouts'][0]['averager']['aw'] = 16": 65536})
    with pytest.raises(schema.ConfigErrors) as e:
        schema.normalize(cc)
    assert "UltraRAM: envelopes 24 + raw captures 32 + averagers 32 = 88" in str(e.value)
    # q2_capture is the default and leaves the normalized configuration (and the hash) unchanged
    c0, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml")))
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    raw["captures"][0]["type"] = "q2_capture"
    c1, _ = schema.normalize(raw)
    assert gen.cfg_hash(c0) == gen.cfg_hash(c1) and "type" not in c1["captures"][0]


def test_avg_generate(tmp_path):
    c, _ = schema.normalize(_avg_cfg())
    out = gen.generate(c, str(tmp_path), uid=1)
    core = open(tmp_path / "q2_core_s3_bf1_chip_n35_avg.sv").read()
    assert "q2_avg #(.AW(15), .RB(12), .MEM(\"ultra\"), .MEMH(\"block\"), .RL(4), .EVD(22)) u_avg0" in core
    assert "q2_rawcap #(.L(8), .AW(15), .MEM(\"ultra\"), .RL(4)) u_cap0" in core
    assert "(ro0_rbv && (ro0_tag[15] || ro0_tag[14]))" in core          # averaged windows leave the result word alone
    srcs = open(tmp_path / "sources_s3_bf1_chip_n35_avg.f").read()
    assert "src/q2_avg.sv" in srcs and "src/q2_rawcap.sv" in srcs
    xdc = open(tmp_path / "s3-bf1-chip-n35-avg.xdc").read()
    assert "u_core/u_cap0" not in xdc                                     # UltraRAM capture not in the side pblock
    d = out["desc"]
    av = d["averagers"][0]
    assert (av["name"], av["region"], av["AW"], av["evd"], av["readout_name"]) == ("avg0", 192, 15, 22, "ro0")
    assert av["regs"] == gen.Q2_BASE + (192 << 16)
    assert d["captures"][0]["type"] == "q2_rawcap" and d["captures"][0]["page_words"] == 4096
    assert {r["name"]: r["type"] for r in d["regions"]}["cap0_data"] == "q2_rawcap_data"


def test_generate_src_at(tmp_path):
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml")))
    p = "ip/qick2_player_v1/src/qick2_player.sv"
    gen.generate(c, str(tmp_path), src_at={p: "6a5abdb8"})
    old = subprocess.run(["git", "-C", REPO, "show", "6a5abdb8:firmware/" + p], capture_output=True, text=True).stdout
    assert open(tmp_path / "src" / "qick2_player.sv").read() == old
    bj = json.load(open(tmp_path / "build.json"))
    assert bj["source_at"][p].startswith("6a5abdb8")
    with pytest.raises(ValueError):
        gen.generate(c, str(tmp_path / "x"), src_at={"no/such.sv": "6a5abdb8"})


def test_collector_rule_in_emulator(tmp_path):
    """top_emu: a window with tag[15:14] = 00 does not write its bit into the result word."""
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC")
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top_emu, player_drv as drv
    from qick.qick2.player_emu import Slot
    c, _ = schema.normalize(_avg_cfg())
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=1)
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s3_avg"), os.path.join(Q2, "sw", "s3_avg.c"), "16",
                    f"-I{img}"], check=True)
    words = [int(x, 16) for x in open(img / "s3_avg.hex").read().split()]
    em = top_emu.Q2Emu(json.load(open(img / "s3-bf1-chip-n35-avg.q2.json")))
    cfg = drv.default_cfg()
    em.tables(1, (cfg, drv.compile_pulses([dict(t=0, freq=1, gain=Slot(0), env=0, dur=1024)], cfg, reps=1, length=72)))
    em.template("ro0", 0, 1, 0, 127)
    em.template("ro0", 1, 1, 0, 127, trace=1)
    em.averager("ro0", 8, 4, 2, 7)
    em.measure_with(lambda w: 1 if w.tag == 0x4001 else 0)   # only the round's first window gives 1
    r = em.run_aligned(words, 0 | (4 << 8) | (3 << 16), 2000)
    assert r.marks[1:] == [2, 2, 2]                          # bit 1 kept although rows 0..3 had bit 0
    assert r.avg["ro0"]["count"] == [3, 3, 3, 3] and r.avg["ro0"]["accepted"] == 12


class _DescOnly:
    """A Qick2Core stand-in for the host-side planning of qick.qick2.sweep (no registers)."""
    def __init__(self, desc):
        self.desc = desc

    def tone(self, n):
        return next(t for t in self.desc["tones"] if t["index"] == n or t["name"] == n)

    def matched_freq_words(self, f):
        from qick.qick2 import top
        return top.matched_words(f, self.desc["clocks"]["dac_fs_MSps"], self.desc["clocks"]["adc_fs_MSps"])

    def ro_word_for(self, w):
        from qick.qick2 import top
        return top.ro_word_for(w, self.desc["clocks"]["dac_fs_MSps"], self.desc["clocks"]["adc_fs_MSps"])

    def __getattr__(self, k):
        return lambda *a, **kw: None


SWEEP_CASES = [("gain", [0, 8000, 16000]), ("length", [16, 48, 112]), ("delay", [0, 200, 1000]),
               ("readout_gain", [5000, 10000, 20000]), ("ramsey", [0, 7, 300]), ("drive_freq", [3900.0, 4000.5, 4101.25]),
               ("readout_freq", [5400.0, 5500.25, 5600.5])]


@pytest.mark.parametrize("kind,vals", SWEEP_CASES)
def test_sweep_program_in_emulator(tmp_path, kind, vals):
    """sw/s3_sweep.c in top_emu, every kind of qick.qick2.sweep: each shot's drive pulse(s) have the
    row's gain, length, frequency and (Ramsey's second pulse) start and phase advance, its readout
    starts D after the drive with the row's gain or frequency, its window opens with the row's
    template and tag; rows x shots x reps windows reach the averager, nothing late; the order is the
    plan's (reps round robin)."""
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC")
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import sweep as SW, top
    c, _ = schema.normalize(_avg_cfg())
    img = tmp_path / "img"
    out = gen.generate(c, str(img), uid=1)
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s3_sweep"), os.path.join(Q2, "sw", "s3_sweep.c"),
                    "16", f"-I{img}"], check=True)
    words = [int(x, 16) for x in open(img / "s3_sweep.hex").read().split()]
    desc = out["desc"]
    q2 = _DescOnly(desc)
    sw = SW.Sweep(q2, 0, 1, 0)
    max_len = 64 if kind == "ramsey" else 128
    sw.tables[0] = sw.drive_tables(kind, 0x01000000, max_len, max_wait=400)
    sw.tables[1] = sw.readout_tables(kind, 0x02000000, 512)
    sw.max_len, sw.max_wait, sw.load_kind = max_len, 400, SW.kind_of(kind)
    ro_words = None
    if kind in ("drive_freq", "readout_freq"):
        gw, ro_words = sw.freq_rows(vals)
        vals = gw
        if kind == "drive_freq":
            ro_words = None
    shots, reps = 2, 3
    sw.configure(kind, vals, nsamp=128, pinc=1, shots=shots, reps=reps, period=2000, dgain=12000, dlen=64,
                 rgain=9000, detune_mhz=1.25, ro_words=ro_words)
    r = sw.emulate(words, 100000)
    plan = sw.plan(r.marks[0])
    n = len(vals) * shots * reps
    assert r.marks == [100000, n]
    assert r.avg["ro0"]["count"] == [shots * reps] * len(vals) and r.avg["ro0"]["accepted"] == n
    assert not any(any(f.values()) for f in r.flags.values()), r.flags
    toff = desc["timing"]["player_time_offset"]

    def sys_t(res, ev, tone):
        return ev.t + res.t0 - toff - desc["tones"][tone].get("player", {}).get("lead", 0)
    rd, rr = r.tones[desc["tones"][0]["name"]], r.tones[desc["tones"][1]["name"]]
    want_d = []
    for sh in plan:
        if sh["t_drive"] is not None:
            want_d.append((sh["t_drive"], sh["gain"], sh["length"], sh["drive_freq"] or 0x01000000, 0))
        if sh["t_drive2"] is not None:
            want_d.append((sh["t_drive2"], sh["gain"], sh["length"], 0x01000000, sh["phase2"]))
    got_d = [(sys_t(rd, e, 0), e.gain, e.dur, e.freq, e.ph0) for e in rd.pulses]
    assert got_d == want_d
    got_r = [(sys_t(rr, e, 1), e.gain, e.freq) for e in rr.pulses]
    assert got_r == [(sh["t_readout"], sh["readout_gain"], sh["readout_freq"] or 0x02000000) for sh in plan]
    assert [(w.tag, w.T, w.template["pinc"]) for w in r.windows] == \
        [(sh["row"], sh["t_window"], sw.tpl[sh["template"]]) for sh in plan]
    if kind == "delay":
        assert sorted({sh["t_readout"] - sh["t_drive"] for sh in plan}) == [4 + 8 + v for v in vals]
    if kind == "ramsey":
        # the second pulse's phase: 2 pi detune x (pulse + wait), detune 1.25 MHz
        for sh in plan:
            dt_us = (sh["t_drive2"] - sh["t_drive"]) / desc["clocks"]["G_MHz"]
            assert abs(((sh["phase2"] / 2 ** 32 - 1.25 * dt_us) + 0.5) % 1 - 0.5) < 1e-6
    if kind == "readout_freq":
        # each row: the readout's generator word and its template's word are the same frequency
        for sh in plan:
            assert sw.tpl[sh["template"]] == q2.ro_word_for(sh["readout_freq"])


def test_matched_words_phase_stationary():
    """matched_words: the readout word is the generator's frequency exactly, so the demodulated
    phase of a tone is the same at any time (here up to 2^40 G cycles after time zero) and any
    Nyquist zone; words rounded separately drift (ro_freq_word after freq_word)."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top
    rng = np.random.default_rng(3)
    for N in (35, 39):
        B = 7.68 * N
        fs_dac, fs_adc = 32 * B, 8 * B                   # integer plan: DAC 16, ADC 4 samples per G
        drift = 0
        for f in list(rng.uniform(1, fs_dac, 200)) + [fs_dac / 2 + 1.234, 7012.345]:
            kg, kr, fp = top.matched_words(f, fs_dac, fs_adc)
            assert abs(fp - f) <= fs_dac / 2 ** 32 and abs(fp % fs_dac - (kg * fs_dac / 2 ** 32)) < 1e-6
            for t in rng.integers(0, 1 << 40, 50):        # G cycles
                t = int(t)
                assert (kg * 16 * t - kr * 4 * t) % (1 << 32) == 0
            kr_sep = int(round(f / fs_adc * 2 ** 32)) & 0xFFFFFFFF
            drift += (kg * 16 * 10 ** 9 - kr_sep * 4 * 10 ** 9) % (1 << 32) != 0
        assert drift > 100                               # separately rounded: most frequencies drift
    # non-integer ratio: the generator word is a multiple of q, the pair still exact
    kg, kr, _ = top.matched_words(1234.5, 3000.0, 2000.0)    # ratio 3/2
    assert kg % 2 == 0 and (kg * 3 * 2 - kr * 2 * 2) % (1 << 32) == 0


def test_queue_limits_and_pace():
    """queue_limits from a description (old descriptions: 8 starts, 4 windows); pace: the i-th
    command of a queue of depth n waits for the (i - n)-th one's time."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top
    c, _ = schema.normalize(_avg_cfg())
    d = gen.generate(c, tempfile_dir(), uid=1)["desc"]
    lim = top.queue_limits(d)
    assert lim["starts"] == {0: 8, 1: 8, 2: 8} and lim["windows"] == {0: 4}
    old = json.loads(json.dumps(d))
    for t in old["tones"]:
        del t["player"]["start_queue"]
    del old["readouts"][0]["window_queue"]
    assert top.queue_limits(old) == lim
    shots = [dict(starts=[(1, 1000 * k)], windows=[(0, 1000 * k + 100)]) for k in range(10)]
    t_ok = top.pace(shots, lim)
    assert t_ok[:4] == [0, 0, 0, 0] and t_ok[4] == 100 and t_ok[9] == 5100
    c2 = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-avg.toml"))
    c2["player"] = {"start_queue": 16}
    c2["readouts"][0]["window_queue"] = 16
    c2, _ = schema.normalize(c2)
    assert gen.cfg_hash(c2) != gen.cfg_hash(c)
    d2 = gen.generate(c2, tempfile_dir(), uid=1)["desc"]
    assert top.queue_limits(d2)["starts"][0] == 16 and top.queue_limits(d2)["windows"][0] == 16
    bad = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-avg.toml"))
    bad["readouts"][0]["window_queue"] = 20
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(bad)
    bad = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-avg.toml"))
    bad["player"] = {"start_queue": 64}          # misses timing by 0.7 ns in synthesis: refused
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(bad)


def tempfile_dir():
    import tempfile
    return tempfile.mkdtemp()


def _mt_cfg():
    c = copy.deepcopy(GOOD)
    c["channels"][0]["tones"][1].update(kind="multi", count=6, sets=16, envelope_words=512)
    c["readouts"] = [{"name": "ro%d" % k, "adc": "20"} for k in range(6)]
    return c


def test_multi_tone_generate(tmp_path):
    """A multi-tone tone: q2_mtone with NT = count, the channel's q2_sum takes all its tones,
    its player leads by the block's 4 clocks (T_OFF 24, TZ_LOAD 64), no generator is delayed
    and the DAC latency stays; six readouts on one ADC are allowed (a warning each); the
    description carries the table layout."""
    c, w = schema.normalize(_mt_cfg())
    assert sum("also read out by readouts[0]" in x for x in w) == 5
    out = gen.generate(c, str(tmp_path), uid=1)
    core = open(tmp_path / "q2_core_t1.sv").read()
    assert "q2_mtone #(.N(9), .NT(6), .NS(16)," in core and core.count("q2_mtone #(") == 1
    assert core.count(".EXTRA_LAT(0)") == 2 and "q2_sum #(.K(7)) u_sum0" in core
    assert core.count(".T_OFF(24)") == 1 and core.count(".T_OFF(20)") == 1 and ".TZ_LOAD(64)" in core
    assert "wire [1535:0] tone1_tdata" in core and core.count("q2_ro #(") == 6
    srcs = open(tmp_path / "sources_t1.f").read()
    assert "src/q2_mtone_top.sv" in srcs and "src/q2_mtone.sv" in srcs
    d = out["desc"]
    base = gen.timing(schema.normalize(copy.deepcopy(GOOD))[0])["dac_latency"]
    assert d["timing"]["dac_latency"] == base and d["timing"]["max_player_lead"] == 4
    t1 = d["tones"][1]
    assert t1["player"]["lead"] == 4 and t1["player"]["params"]["T_OFF"] == 24 and d["tones"][0]["player"]["lead"] == 0
    assert t1["kind"] == "multi" and t1["generator"]["type"] == "q2_mtone"
    assert (t1["multi"]["count"], t1["multi"]["sets"], t1["multi"]["kw"], t1["multi"]["table_base"]) == (6, 16, 3, 8192)
    assert d["tones"][0]["kind"] == "single" and d["tones"][0]["multi"] is None
    hdr = open(tmp_path / "q2_build.h").read()
    assert "#define Q2_DAC_LATENCY %d " % base in hdr and "#define Q2_LEAD_Q0_RO 4 " in hdr
    text, e = estimate.report(c)
    assert "multi-tone block ro (6 tones" in text


def test_band_limited_generate(tmp_path):
    """A band-limited block (band = "limited"): q2_mtbl with one output word, so the channel's
    q2_sum takes 2 words even with 16 tones; its player leads by the block's latency
    (schema.mtbl_lat, the bench's DMAX: 2 LK + 43 - PIPE_IN - PIPE_PH): T_OFF 20 + lat, TZ_LOAD
    16 lat; no generator is delayed and the DAC latency stays; a full-rate block beside it leads
    by its own 4."""
    assert [schema.mtbl_lat(n, {"generator": {"pipe_in": p, "pipe_ph": p}}) for n, p in ((3, 0), (6, 1), (1, 0))] == [47, 47, 43]
    c, w = schema.normalize(_mt_cfg())
    c["channels"][0]["tones"][1].update(band="limited", count=16)
    c, w = schema.normalize(c)
    out = gen.generate(c, str(tmp_path), uid=1)
    core = open(tmp_path / "q2_core_t1.sv").read()
    lat = schema.mtbl_lat(16, c)
    assert lat == 51 and "q2_mtbl #(.N(9), .NT(16), .NS(16), .TIME_ZERO(1), .TZ_LOAD(%d), .EXTRA_LAT(0)" % (16 * lat) in core
    assert core.count(".EXTRA_LAT(0)") == 2 and "q2_sum #(.K(2)) u_sum0" in core
    assert core.count(".T_OFF(%d)" % (20 + lat)) == 1 and core.count(".T_OFF(20)") == 1
    assert "wire [255:0] tone1_tdata" in core
    srcs = open(tmp_path / "sources_t1.f").read()
    assert "src/q2_mtbl_top.sv" in srcs and "src/q2_hb2x.sv" in srcs and "src/q2_mtbl_coef.svh" in srcs
    assert "q2_mtone_top" not in srcs
    d = out["desc"]
    base = gen.timing(schema.normalize(copy.deepcopy(GOOD))[0])["dac_latency"]
    assert d["timing"]["dac_latency"] == base and d["timing"]["max_player_lead"] == lat
    t1 = d["tones"][1]
    assert t1["generator"]["type"] == "q2_mtbl" and t1["multi"]["band"] == "limited"
    assert t1["multi"]["block_lat"] == lat and t1["multi"]["table_base"] == 8192
    assert t1["player"]["lead"] == lat and t1["multi"]["player_lead"] == lat
    text, e = estimate.report(c)
    assert "band-limited block ro (16 tones" in text and "latency equalisation" not in text
    hdr = open(tmp_path / "q2_build.h").read()
    assert "#define Q2_LEAD_Q0_RO %d " % lat in hdr and "#define Q2_DAC_LATENCY %d " % base in hdr
    # a full-rate block beside it leads by its own latency
    c2 = copy.deepcopy(c)
    c2["channels"].append(dict(name="q1", dac="02", tones=[dict(name="m2", kind="multi", count=2, sets=2,
                                                                   envelope_words=512)]))
    c2, _ = schema.normalize(c2)
    gen.generate(c2, str(tmp_path / "b"), uid=1)
    core2 = open(tmp_path / "b" / "q2_core_t1.sv").read()
    assert "q2_mtone #(.N(9), .NT(2), .NS(2), .TIME_ZERO(1), .TZ_LOAD(64), .EXTRA_LAT(0)" in core2
    assert core2.count(".T_OFF(24)") == 1 and core2.count(".T_OFF(%d)" % (20 + lat)) == 1


def test_multi_tone_library_table(tmp_path):
    """top.Qick2Core.load_tone_set writes one set through the envelope stream at table_base."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top
    c, _ = schema.normalize(_mt_cfg())
    d = gen.generate(c, str(tmp_path), uid=1)["desc"]
    log = []

    class R:
        def __init__(self, name):
            self.name = name

        def write(self, off, v):
            log.append((self.name, off, v))

    q = top.Qick2Core.__new__(top.Qick2Core)
    q.desc = d
    q.fs_dac = d["channels"][0]["fs_MSps"]
    q.regions = {r["name"]: R(r["name"]) for r in d["regions"]}
    q.load_tone_set("ro", 3, [100.0 * k for k in range(1, 7)], [90.0] * 6, [0.5] * 6)
    assert log[0] == ("gen1", top.GEN_REGS["START_ADDR"], 8192 + ((3 << 3) << 2)) and log[1][2] == 1
    data = [v for n, o, v in log if n == "env1"]
    assert len(data) == 32 and data[1] == 1 << 30 and data[2] == 16384 and data[3] == 0 and data[24:] == [0] * 8
    assert data[0] == q.freq_word(100.0) and log[-1] == ("gen1", top.GEN_REGS["WE"], 0)
    assert q.set_freq_word("ro", 19) == 3
    with pytest.raises(ValueError):
        q.load_tone_set("drive", 0, [1.0])


def test_dacopt_model_and_library(tmp_path):
    """DAC output options: register encoding round trip, the model's dither statistics, round14
    odd symmetry, and Qick2Core.dac_options on a fake window of an image with the options."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import dacopt as DO, top, top_fake
    for st in (dict(), dict(offset=-5, dither=3, shape="highpass", seed=9), dict(mode="square", codes=(-4, 4), half=8),
               dict(mode="ramp", codes=(-40, 42), step=4, clocks=3, bounce=True), dict(round14=True)):
        d = DO.decode(DO.encode(**st))
        for k, v in st.items():
            assert d["half" if k == "clocks" else k] == (tuple(v) if k == "codes" else v), (k, d)
    for bad in (dict(mode="square", half=12), dict(dither=11), dict(offset=40000), dict(mode="ramp", step=0)):
        with pytest.raises(ValueError):
            DO.encode(**bad)
    od, _, _, _ = DO.sequence(DO.encode(dither=6, shape="lowpass", seed=1), 3000)
    x = od.ravel().astype(float)
    s = DO.dither_stats(6, "lowpass")
    assert abs(x.mean()) < 5 * np.sqrt(s["var"] / len(x)) and abs(x.var() / s["var"] - 1) < 0.05
    assert abs(np.corrcoef(x[:-1], x[1:])[0, 1] - 0.5) < 0.03
    for v in range(-40000, 40000, 7):
        a, _ = DO.round14(v + 2)
        b, _ = DO.round14(-v + 2)
        assert a == -b and a % 4 == 0 and abs(a - v) <= 2 or abs(v) > 32764
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6-avg-opt.toml")))
    gen.generate(c, str(tmp_path / "img"), uid=1)
    desc = top.load_description(str(tmp_path / "img" / "s3-bf1-chip-n35-mtbl6-avg-opt.q2.json"))
    q2 = top.Qick2Core(top_fake.FakeWindow(desc), desc)
    got = q2.dac_options(1, mode="ramp", codes=(-64, 64), step=1, clocks=1 << 14)
    assert got["mode"] == "ramp" and got["codes"] == (-64, 64)
    assert q2.dac_options(0)["mode"] == "tones"
    c0, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6-avg.toml")))
    assert gen.cfg_hash(c0) != gen.cfg_hash(c)
    gen.generate(c0, str(tmp_path / "img0"), uid=1)
    desc0 = top.load_description(str(tmp_path / "img0" / "s3-bf1-chip-n35-mtbl6-avg.q2.json"))
    with pytest.raises(KeyError):
        top.Qick2Core(top_fake.FakeWindow(desc0), desc0).dac_options(0)


def test_sweep_readout_words_multi_tone(tmp_path):
    """A multi-tone readout block takes its frequency from a tone set, not from the pulse word
    (the U2 board fault: q2t06 passed the generator word, whose low bits picked a tone set never
    written, and the readout played nothing). Sweep.readout_words writes set 0 (tone 0 at the
    matched generator word, gain 1, the rest gain 0) and returns its set word; readout_freq_rows
    writes one set per row and refuses more rows than sets."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top, top_fake, sweep as SW
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6-avg-opt.toml")))
    gen.generate(c, str(tmp_path / "img"), uid=1)
    desc = top.load_description(str(tmp_path / "img" / "s3-bf1-chip-n35-mtbl6-avg-opt.q2.json"))
    q2 = top.Qick2Core(top_fake.FakeWindow(desc), desc)
    ch = desc["channels"][0]
    t_drv, t_ro = desc["tones"][ch["tones"][0]], desc["tones"][ch["tones"][-1]]
    m = t_ro["multi"]
    assert m, "the configuration's readout tone is a multi-tone block"
    sw = SW.Sweep(q2, t_drv["index"], t_ro["index"], 0)
    calls = []
    q2.load_tone_set = lambda tone, s, f, phases_deg=None, gains=None, freq_words=None: calls.append(
        (tone, s, list(gains), list(freq_words)))
    f = 6900.0
    pw, rw = sw.readout_words(f)
    g, r, _ = q2.matched_freq_words(f)
    assert (pw, rw) == (q2.set_freq_word(t_ro["index"], 0), r) and pw % m["sets"] == 0
    assert calls == [(t_ro["index"], 0, [1.0] + [0.0] * (m["count"] - 1), [g] * m["count"])]
    calls.clear()
    fl = [6898.0, 6900.0, 6902.0]
    pws, rws = sw.readout_freq_rows(fl)
    assert [p % m["sets"] for p in pws] == [0, 1, 2] and rws == [q2.matched_freq_words(x)[1] for x in fl]
    assert [cl[1] for cl in calls] == [0, 1, 2] and [cl[3][0] for cl in calls] == [q2.matched_freq_words(x)[0] for x in fl]
    with pytest.raises(ValueError):
        sw.readout_freq_rows([6900.0] * (m["sets"] + 1))
    # a plain generator: the words themselves, nothing written
    calls.clear()
    sw2 = SW.Sweep(q2, t_drv["index"], t_drv["index"], 0)
    assert sw2.readout_words(f) == (g, r) and calls == []


def test_rf_in_settle_level_check(monkeypatch):
    """q2_harness.Board.rf_in_settle: waits until the capture rms stops changing (the RF In chain's
    switch-on, BF1 U2), once per port, and gives up with a note at --rf-settle-s."""
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests"))
    import types
    import q2_harness as Q
    clock = [0.0]
    monkeypatch.setattr(Q.time, "time", lambda: clock[0])
    monkeypatch.setattr(Q.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    def board(levels, tmax=6.0):
        b = types.SimpleNamespace(fake=False, args=types.SimpleNamespace(rf_settle_s=tmax),
                                  desc=dict(captures=[dict(index=0, adc="20", words=4096)]), notes=[], meas={})
        it = iter(levels)
        b.q2 = types.SimpleNamespace(capture_arm=lambda *a: None,
                                     capture_read=lambda *a: (np.array([1.0, -1.0] * 256) * next(it), 0))
        b.ahead = lambda *a: 0
        b.res = types.SimpleNamespace(note=b.notes.append, measure=lambda k, v, u='': b.meas.__setitem__(k, v))
        for k in ("SETTLE_MIN_S", "SETTLE_STEP_S", "SETTLE_TOL"):
            setattr(b, k, getattr(Q.Q2Board, k))
        b.rf_in_settle = types.MethodType(Q.Q2Board.rf_in_settle, b)
        return b

    b = board([22, 203, 243, 364, 384, 390, 391, 392, 392, 392])
    b.rf_in_settle(0, "20")
    rms = next(v for k, v in b.meas.items() if "rms" in k)
    assert rms[-1] >= 390 and not b.notes
    n = len(rms)
    b.rf_in_settle(0, "20")                       # once per port
    assert len(next(v for k, v in b.meas.items() if "rms" in k)) == n
    b = board([22 + 40 * k for k in range(100)])   # never settles: a note at the timeout
    b.rf_in_settle(1, "20")
    assert b.notes and clock[0] > 0


def test_reference_target_fits():
    # Lab head 2026-12-20: "a single tone at full rate on all channels" with at least four ADCs.
    # configs/x16-ref.toml must stay valid and inside the device by the estimate; a change that
    # makes a full-rate tone dearer shows up here. Limits: 80 % LUT (timing-closure headroom), and
    # no resource over 100 %.
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "x16-ref.toml")))
    dacs = {ch["dac"] for ch in c["channels"]}
    assert len(dacs) == 16 and all(len(ch["tones"]) >= 1 for ch in c["channels"])
    assert len(c["readouts"]) >= 4
    e = estimate.estimate(c)
    pct = dict(zip(e["names"], e["percent"]))
    assert pct["LUT"] <= 80, pct
    assert all(p <= 100 for p in pct.values()), pct


def test_program_defaults_follow_position(tmp_path):
    # The board-test scripts drive channel 0's tones, readout 0 and the first averager's readout;
    # the conductor programs' defaults must name the same blocks. s4ap's readout 0 is ro_p15, and
    # its readout called ro0 is readout 2: a name-chosen default sent the windows there.
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s4ap-bf1-box.toml")))
    gen.generate(c, str(tmp_path), uid=0x12345678)
    h = dict(re.findall(r"#define (Q2_\w+) (\d+)", open(tmp_path / "q2_build.h").read()))
    d = json.load(open(tmp_path / ("%s.q2.json" % c["name"])))
    assert c["readouts"][0]["name"] != "ro0"
    assert int(h["Q2_DEF_RO"]) == int(h["Q2_RO_" + c["readouts"][0]["name"].upper()])
    av_ro = d["averagers"][0]["readout"]
    assert int(h["Q2_DEF_AVG_RO"]) == int(h["Q2_RO_" + d["readouts"][av_ro]["name"].upper()])
    ch = d["channels"][0]
    assert int(h["Q2_DEF_DRIVE"]) == ch["tones"][0] and int(h["Q2_DEF_READ"]) == ch["tones"][-1]


def test_sweep_separate_dacs_no_rf_board(tmp_path):
    # BFG1 (g1-bfg1): drive and readout tones on different DACs, no RF board. q2t06 picks the
    # tones by name, gives each DAC its own Nyquist zone, and sets no card (recorded).
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s3_sweep"), os.path.join(Q2, "sw", "s3_sweep.c"),
                    "16", f"-I{img}"], check=True)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    base = [sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t06_sweep.py"), "--image", str(img),
            "--dry-run", "--out", str(tmp_path / "out"), "--steps", "3", "--shots", "1", "--reps", "1",
            "--freq-q", "805.74", "--freq-r", "5801.98"]
    r = subprocess.run(base + ["--exp", "rspec", "--drive-tone", "drive", "--read-tone", "readout",
                               "--amp-r", "0.15", "--max-amp", "0.8"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.load(open(sorted((tmp_path / "out").glob("*.json"))[-1]))
    txt = json.dumps(res)
    assert '"DAC 00 Nyquist zone": {"value": 2' in txt and '"DAC 12 Nyquist zone": {"value": 1' in txt
    assert "image without an RF board" in txt
    # an unknown tone name, and an amplitude over --max-amp, stop it
    r = subprocess.run(base + ["--exp", "rspec", "--drive-tone", "nope"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode != 0 and "not in this image" in r.stdout + r.stderr
    r = subprocess.run(base + ["--exp", "rspec", "--amp-r", "0.15", "--max-amp", "0.1"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode != 0 and "limit" in r.stdout + r.stderr


def test_dac_power_mode(tmp_path):
    # Before 12-20 every image took the RFDC IP's default, VOP (the library raises DAC_AVTT to 3.0 V);
    # the stock and lab designs set DAC_VOP_Mode 0 (20 mA, 2.5 V). dac_power = "20mA" matches stock;
    # it is the default since 12-27. "VOP", or a normalized configuration from before (it has "schema" and no
    # dac_power), keeps VOP and the configuration's hash (s4ap: 0x9436B00C, as read on BF1).
    raw = schema.load(os.path.join(Q2, "configs", "s4ap-bf1-box.toml"))
    assert raw.pop("dac_power") == "VOP"
    d, _ = schema.normalize(raw)
    assert d["dac_power"] == "20mA" and "CONFIG.DAC_VOP_Mode {0}" in gen.gen_shell(d, gen.plan(d))[0]
    assert schema.normalize(d)[0] == d
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s4ap-bf1-box.toml")))
    assert "dac_power" not in c and gen.cfg_hash(c) == 0x9436B00C
    assert "DAC_VOP_Mode" not in gen.gen_shell(c, gen.plan(c))[0]
    again, warn = schema.normalize(c)
    assert again == c and any("VOP image" in x for x in warn)
    g, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1.toml")))
    assert g["dac_power"] == "20mA" and "CONFIG.DAC_VOP_Mode {0}" in gen.gen_shell(g, gen.plan(g))[0]
    with pytest.raises(Exception):
        schema.normalize(dict(schema.load(os.path.join(Q2, "configs", "g1-bfg1.toml")), dac_power="40mA"))
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    import q2_harness
    for vop, cur, need in (("1", "0", 3.0), ("0", "0", 2.5), ("0", "1", 3.0)):
        h = tmp_path / f"x{vop}{cur}.hwh"
        h.write_text(f'<P NAME="C_DAC_VOP_Mode" VALUE="{vop}"/><P NAME="C_DAC_Output_Current" VALUE="{cur}"/>')
        assert q2_harness.avtt_needed(str(h)) == need


def test_cmd_slice(tmp_path):
    """conductor.cmd_slice (x16-ref, 12-20: the conductor's commands crossed the device combinationally
    to every target, -0.064 ns on u_ccdc -> player cw): absent or false, the generated HDL, sources and
    hash stay as they were (s4ap 0x9436B00C, as read on BF1); true, one q2_axis_skid per command target
    (tones, then readouts) between the merge and the target, each with its own reset copy, and the
    description and estimate count it."""
    raw = schema.load(os.path.join(Q2, "configs", "s4ap-bf1-box.toml"))
    c0, _ = schema.normalize(raw)
    assert "cmd_slice" not in c0["conductor"] and gen.cfg_hash(c0) == 0x9436B00C
    r0 = copy.deepcopy(raw)
    r0["conductor"]["cmd_slice"] = False
    cf, _ = schema.normalize(r0)
    assert cf == c0 and gen.cfg_hash(cf) == 0x9436B00C
    P0 = gen.plan(c0)
    core0 = gen.gen_core(c0, P0)
    assert "q2_axis_skid" not in core0 and "mg_t" not in core0 and "cmd_slice_clocks" not in gen.timing(c0)
    out0 = gen.generate(c0, str(tmp_path / "off"), uid=1)
    assert "q2_axis_skid.sv" not in open(tmp_path / "off" / "sources_s4ap_bf1_box.f").read()
    assert "cmd_slice_clocks" not in out0["desc"]["timing"]

    r1 = copy.deepcopy(raw)
    r1["conductor"]["cmd_slice"] = True
    c1, _ = schema.normalize(r1)
    assert c1["conductor"]["cmd_slice"] is True and gen.cfg_hash(c1) != 0x9436B00C
    P1 = gen.plan(c1)
    core = gen.gen_core(c1, P1)
    ntt = len(P1["tones"]) + len(P1["readouts"])
    assert ntt > 1 and len(re.findall(r"^q2_axis_skid #\(\.W\(168\)\) u_cslice\d+ ", core, re.M)) == ntt
    for k in range(ntt):
        assert (f"u_cslice{k} (.clk(gclk), .rstn(gr_k{k}), .s_tdata(mg_tdata[168*{k} +: 168]), "
                f".s_tvalid(mg_tvalid[{k}]), .s_tready(mg_tready[{k}])") in core
        assert f".m_tdata(pc_tdata[168*{k} +: 168]), .m_tvalid(pc_tvalid[{k}]), .m_tready(pc_tready[{k}]));" in core
        assert f"gr_k{k} <= g_rsc[" in core
    # the merge feeds the slices only; every target still takes pc_*
    assert "assign mg_tdata[168*gi +: 168] = c_sel[gi] ? c_tdata : cmd_tdata[168*gi +: 168];" in core
    assert "assign pc_tdata[168*gi" not in core and "c_tready = |(c_sel & mg_tready)" in core
    for t in P1["tones"]:
        assert f".s_cmd_axis_tdata(pc_tdata[168*{t['index']} +: 168])" in core
    for r in P1["readouts"]:
        assert f".s_tdata(pc_tdata[168*{r['target']} +: 168])" in core
    # away from the merge, the slices and the resets, the core is the one without the option
    keep = lambda ln: not any(x in ln for x in ("u_cslice", ".m_tdata(pc_tdata", "mg_t", "gr_", "g_rsc", "cmd_slice",
                                                "CFG_HASH", "Every output of a slice", "route from the conductor",
                                                "reset copy. Commands"))
    ren = core0
    for a_, b_ in (("pc_tdata[168*gi", "mg_tdata[168*gi"), ("pc_tvalid[gi] =", "mg_tvalid[gi] ="),
                   ("pc_tready[gi] & ~c_sel", "mg_tready[gi] & ~c_sel"), ("(c_sel & pc_tready)", "(c_sel & mg_tready)")):
        ren = ren.replace(a_, b_)
    assert [ln for ln in core.splitlines() if keep(ln)] == [ln for ln in ren.splitlines() if keep(ln)]
    out1 = gen.generate(c1, str(tmp_path / "on"), uid=1)
    assert "q2_axis_skid.sv" in open(tmp_path / "on" / "sources_s4ap_bf1_box.f").read()
    assert os.path.exists(tmp_path / "on" / "src" / "q2_axis_skid.sv")
    assert out1["desc"]["timing"]["cmd_slice_clocks"] == 1 and out1["desc"]["conductor"]["cmd_slice"] is True
    e0, e1 = estimate.estimate(c0), estimate.estimate(c1)
    names = [r[0] for r in e1["rows"]]
    assert "command slices to players (conductor.cmd_slice)" in names
    assert e1["total"][1] - e0["total"][1] == len(P1["tones"]) * 170 + len(P1["readouts"]) * 339
    # x16-ref, the configuration it was made for, and its successors set it (and no other configuration does)
    for f in sorted(os.listdir(os.path.join(Q2, "configs"))):
        cx, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", f)))
        assert bool((cx["conductor"] or {}).get("cmd_slice")) == (f in ("x16-ref.toml", "x16-slim.toml", "x16-stream.toml", "x16-frames3.toml",
                                                                         "x16-bfg1.toml", "x16-slim-bfg1.toml", "x16-slim-bfg1-follow.toml", "t1-triggers.toml")), f


def test_emulator_cmd_slice(tmp_path):
    """With conductor.cmd_slice every command reaches its target 1 G later: the emulator's smallest
    on-time notice of a PS startAt grows by 1 (the pulse still plays at its T)."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top_emu, player_drv as drv
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip.toml"))
    cfg = drv.default_cfg()
    tb = drv.compile_pulses([dict(t=0, freq=0, gain=9000, env=0, dur=32)], cfg, length=8)
    first = {}
    for sl in (False, True):
        r = copy.deepcopy(raw)
        r["conductor"]["cmd_slice"] = sl
        c, _ = schema.normalize(r)
        desc = gen.generate(c, str(tmp_path / str(sl)), uid=1)["desc"]
        for notice in range(0, 80):
            em = top_emu.Q2Emu(desc)
            em.tables("drive", (cfg, tb))
            T = 1000 + top_emu.CMD_DELAY + desc["timing"]["player_time_offset"] + notice
            em.ps_push(1000, 0, drv.cmd_start_at(tb[1], T))
            res = em.run_conductor([0x0000006F], until=5000)
            if not res.flags["drive"]["late"]:
                assert [e.t + res.tones["drive"].t0 for e in res.tones["drive"].pulses] == [T]
                first[sl] = notice
                break
    assert first[True] == first[False] + 1, first


def test_harness_load_plan(tmp_path):
    """q2_harness.load_plan: attach (no download, which would restart the converter tiles and give a
    new readout phase) only when PYNQ's recorded bitstream and its .hwh are this build by sha256."""
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests"))
    import q2_harness as Q
    bit, hwh = tmp_path / "x.bit", tmp_path / "x.hwh"
    bit.write_bytes(b"bit")
    hwh.write_bytes(b"hwh")
    info = {"sha256": {"bit": Q.H.sha256(str(bit)), "hwh": Q.H.sha256(str(hwh))}}
    p = Q.load_plan("auto", info, str(bit))
    assert p["action"] == "attach" and p["bit"] == str(bit)
    assert Q.load_plan("attach", info, str(bit))["action"] == "attach"
    assert Q.load_plan("download", info, str(bit))["action"] == "download"
    assert Q.load_plan("auto", info, None)["action"] == "download"
    assert Q.load_plan("auto", info, str(tmp_path / "gone.bit"))["action"] == "download"
    other = {"sha256": {"bit": info["sha256"]["bit"], "hwh": "0" * 64}}
    p = Q.load_plan("auto", other, str(bit))
    assert p["action"] == "download" and "not this build" in p["why"]
    with pytest.raises(Q.Abort):
        Q.load_plan("attach", other, str(bit))
    with pytest.raises(Q.Abort):
        Q.load_plan("never", info, str(bit))


# A stand-in for PYNQ 2.7 on an embedded board: no global PL server for the device, so each process
# has its own record (module state here), empty until that process downloads (pynq/pl_server/device.py
# Device.__init__ 'fallback'; Overlay.is_loaded compares the path with the record).
FAKE_PYNQ = """
import os
_record = {'bitfile_name': '', 'timestamp': None, 'ip_dict': {}}
calls = []

class _Parser:
    def __init__(self, bit):
        self.ip_dict = {'fw_uid_gpio': {'phys_addr': 0, 'hwh': os.path.splitext(bit)[0] + '.hwh'}}

class _Device:
    @property
    def bitfile_name(self):
        return _record['bitfile_name']
    @property
    def timestamp(self):
        return _record['timestamp']
    @property
    def ip_dict(self):
        return _record['ip_dict']
    def get_bitfile_metadata(self, bit):
        calls.append(('get_bitfile_metadata', bit))
        return _Parser(bit)
    def reset(self, parser=None, timestamp=None, bitfile_name=None):
        calls.append(('reset', timestamp, bitfile_name))
        if parser is not None:
            _record['ip_dict'] = parser.ip_dict
        if timestamp is not None:
            _record['timestamp'] = timestamp
        if bitfile_name is not None:
            _record['bitfile_name'] = bitfile_name

class Device:
    active_device = _Device()

class _PL:
    @property
    def bitfile_name(self):
        return _record['bitfile_name']
    @property
    def timestamp(self):
        return _record['timestamp']
PL = _PL()

class Overlay:
    def __init__(self, bit, download=True):
        self.bitfile_name = bit if os.path.isabs(bit) else os.path.abspath(bit)
        self.timestamp = ''
        if download:
            calls.append(('download', self.bitfile_name))
            _record.update(bitfile_name=self.bitfile_name, timestamp='t-download', ip_dict=_Parser(bit).ip_dict)
            self.timestamp = 't-download'
    def is_loaded(self):
        if self.timestamp != '':
            return self.timestamp == Device.active_device.timestamp
        return self.bitfile_name == Device.active_device.bitfile_name
    def __getattr__(self, key):
        if self.is_loaded():
            return key
        raise RuntimeError('Overlay not currently loaded')
"""


def _harness():
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests"))
    import q2_harness as Q
    return Q


def _build_files(tmp_path, tag=b""):
    d = tmp_path / "img"
    d.mkdir(exist_ok=True)
    bit, hwh = d / "q2_x.bit", d / "q2_x.hwh"
    bit.write_bytes(b"bit" + tag)
    hwh.write_bytes(b"hwh" + tag)
    return bit, hwh


def test_harness_server_load_env():
    """q2_harness.server_load reads QICK_SERVE_LOADED_* (set by the board server only for its own
    load); without the sha256 and load id there is nothing to go on."""
    Q = _harness()
    env = {"QICK_SERVE_LOADED_BIT": "/s/image.bit", "QICK_SERVE_LOADED_HWH": "/s/image.hwh",
           "QICK_SERVE_LOADED_BIT_SHA256": "a" * 64, "QICK_SERVE_LOADED_HWH_SHA256": "b" * 64,
           "QICK_SERVE_LOAD_ID": "L3-0123abcd"}
    got = Q.server_load(env)
    assert got == {"bit": "/s/image.bit", "hwh": "/s/image.hwh", "bit_sha256": "a" * 64, "hwh_sha256": "b" * 64,
                   "load_id": "L3-0123abcd"}
    for k in ("QICK_SERVE_LOADED_BIT_SHA256", "QICK_SERVE_LOADED_HWH_SHA256", "QICK_SERVE_LOAD_ID"):
        assert Q.server_load({x: v for x, v in env.items() if x != k}) is None
    assert Q.server_load({}) is None


def test_harness_load_plan_server_vouches(tmp_path):
    """load_plan with the board server's word: attach on this build's own .bit (made absolute, with a
    PYNQ record to set) only when PYNQ records nothing and the server's sha256 are this build's;
    otherwise download with the reason, and Abort under --load attach. A record PYNQ does hold is
    never overridden by the server's word."""
    Q = _harness()
    bit, hwh = _build_files(tmp_path)
    info = {"sha256": {"bit": Q.H.sha256(str(bit)), "hwh": Q.H.sha256(str(hwh))}}
    srv = {"bit": "/store/image.bit", "hwh": "/store/image.hwh", "bit_sha256": info["sha256"]["bit"],
           "hwh_sha256": info["sha256"]["hwh"], "load_id": "L7-feed"}
    rel = os.path.relpath(str(bit))
    p = Q.load_plan("auto", info, None, server=srv, own_bit=rel)
    assert p["action"] == "attach" and p["bit"] == str(bit) and os.path.isabs(p["bit"])
    assert p["pl_record"] == "qick-serve load L7-feed" and "L7-feed" in p["why"]
    assert Q.load_plan("attach", info, None, server=srv, own_bit=str(bit))["action"] == "attach"
    assert Q.load_plan("download", info, None, server=srv, own_bit=str(bit))["action"] == "download"
    # PYNQ's own record of this build still wins (global record, PYNQ 3.x, an earlier download here)
    p = Q.load_plan("auto", info, str(bit), server=srv, own_bit=str(bit))
    assert p["action"] == "attach" and "pl_record" not in p
    # the server loaded something else
    for k in ("bit_sha256", "hwh_sha256"):
        bad = dict(srv, **{k: "0" * 64})
        p = Q.load_plan("auto", info, None, server=bad, own_bit=str(bit))
        assert p["action"] == "download" and "not this build" in p["why"] and "L7-feed" in p["why"]
        with pytest.raises(Q.Abort):
            Q.load_plan("attach", info, None, server=bad, own_bit=str(bit))
    # a build.json without sha256 never matches
    p = Q.load_plan("auto", {"sha256": {}}, None, server=dict(srv, bit_sha256=None, hwh_sha256=None),
                    own_bit=str(bit))
    assert p["action"] == "download"
    # PYNQ records another bitstream: the server's word does not override it
    obit, ohwh = tmp_path / "o.bit", tmp_path / "o.hwh"
    obit.write_bytes(b"other")
    ohwh.write_bytes(b"other")
    p = Q.load_plan("auto", info, str(obit), server=srv, own_bit=str(bit))
    assert p["action"] == "download" and "record wins" in p["why"]
    # no server: as before
    assert Q.load_plan("auto", info, None, own_bit=str(bit))["action"] == "download"


def test_harness_set_pl_record_fake_pynq27(tmp_path, monkeypatch):
    """set_pl_record on a stand-in for PYNQ 2.7's per-process record: after it, Overlay(download=False)
    on that path is loaded (its IPs reachable) with no download; without it, 'Overlay not currently
    loaded'. A record that already names the path is left alone."""
    Q = _harness()
    import types
    fake = types.ModuleType("pynq")
    exec(FAKE_PYNQ, fake.__dict__)
    monkeypatch.setitem(sys.modules, "pynq", fake)
    bit, _ = _build_files(tmp_path)
    assert Q.pl_bitfile() is None
    with pytest.raises(RuntimeError, match="not currently loaded"):
        fake.Overlay(str(bit), download=False).fw_uid_gpio
    assert Q.set_pl_record(str(bit), "qick-serve load L1-x") == "set"
    assert fake.PL.bitfile_name == str(bit) and fake.PL.timestamp == "qick-serve load L1-x"
    assert fake.Device.active_device.ip_dict["fw_uid_gpio"]["hwh"].endswith("q2_x.hwh")
    assert fake.Overlay(str(bit), download=False).fw_uid_gpio == "fw_uid_gpio"
    assert Q.set_pl_record(str(bit), "again") == "already"
    assert [c[0] for c in fake.calls] == ["get_bitfile_metadata", "reset"]
    assert not any(c[0] == "download" for c in fake.calls)

    class Stuck:      # a device whose record does not take the path
        bitfile_name = ""
        def get_bitfile_metadata(self, b):
            return None
        def reset(self, *a):
            pass
    with pytest.raises(RuntimeError, match="still records"):
        Q.set_pl_record(str(bit), "t", device=Stuck())


CHILD = r"""
import json, os, sys
sys.path[:0] = sys.argv[1:4]
import pynq
import q2_harness as Q
bit = sys.argv[4]
info = json.load(open(sys.argv[5]))
before = Q.pl_bitfile()
plan = Q.load_plan('auto', info, before, server=Q.server_load(), own_bit=bit)
if plan.get('pl_record'):
    plan['pl_record_result'] = Q.set_pl_record(plan['bit'], plan['pl_record'])
ov = pynq.Overlay(plan['bit'] if plan['action'] == 'attach' else bit, download=plan['action'] != 'attach')
print(json.dumps({'before': before, 'plan': plan, 'ip': ov.fw_uid_gpio, 'calls': pynq.calls}))
"""


def test_harness_attach_in_child_of_server_fake_pynq27(tmp_path):
    """End to end on the PYNQ 2.7 stand-in: the 'server' process downloads; a child process it starts
    sees an empty PYNQ record (each process its own) and, given QICK_SERVE_LOADED_* for this build,
    attaches without downloading. Without the variables, or for another build, the child downloads."""
    fakedir = tmp_path / "fakepynq"
    fakedir.mkdir()
    (fakedir / "pynq.py").write_text(FAKE_PYNQ)
    bit, hwh = _build_files(tmp_path)
    Q = _harness()
    info = {"sha256": {"bit": Q.H.sha256(str(bit)), "hwh": Q.H.sha256(str(hwh))}}
    (tmp_path / "build.json").write_text(json.dumps(info))
    store = tmp_path / "store"
    store.mkdir()
    (store / "image.bit").write_bytes(b"bit")
    (store / "image.hwh").write_bytes(b"hwh")
    # the server (this process): downloads the store copy; the record is in its own process only
    import types
    srv_pynq = types.ModuleType("pynq")
    exec(FAKE_PYNQ, srv_pynq.__dict__)
    srv_pynq.Overlay(str(store / "image.bit"))
    assert srv_pynq.PL.bitfile_name == str(store / "image.bit")

    def child(extra_env):
        env = {k: v for k, v in os.environ.items() if not k.startswith("QICK_SERVE_")}
        env.update(extra_env)
        out = subprocess.run([sys.executable, "-c", CHILD, str(fakedir),
                              os.path.join(REPO, "slab", "board-tests", "qick2"),
                              os.path.join(REPO, "slab", "board-tests"), str(bit), str(tmp_path / "build.json")],
                             env=env, capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout.strip().splitlines()[-1])

    vouch = {"QICK_SERVE_LOADED_BIT": str(store / "image.bit"), "QICK_SERVE_LOADED_HWH": str(store / "image.hwh"),
             "QICK_SERVE_LOADED_BIT_SHA256": info["sha256"]["bit"],
             "QICK_SERVE_LOADED_HWH_SHA256": info["sha256"]["hwh"], "QICK_SERVE_LOAD_ID": "L2-abcd"}
    r = child(vouch)
    assert r["before"] is None                                 # the 2.7 fallback: nothing recorded here
    assert r["plan"]["action"] == "attach" and r["plan"]["pl_record_result"] == "set"
    assert r["ip"] == "fw_uid_gpio" and not any(c[0] == "download" for c in r["calls"])
    r = child({})
    assert r["plan"]["action"] == "download" and r["plan"]["why"] == "PYNQ records no loaded bitstream"
    assert [c[0] for c in r["calls"]] == ["download"]
    r = child(dict(vouch, QICK_SERVE_LOADED_HWH_SHA256="0" * 64))
    assert r["plan"]["action"] == "download" and "not this build" in r["plan"]["why"]


def test_phase_from_absolute_time():
    """q2t10_phase.abs_phase: a tone coherent with absolute time has the same demodulated phase
    whatever the capture's start time (the readout's rule: LO = word x absolute sample index); a
    latency of one DAC sample turns it by 360 f / fs_DAC."""
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests"))
    import q2t10_phase as P
    from qick.qick2 import top
    fs_dac, fs_adc, spg = 8601.6, 2150.4, 4
    gw = int(round(5801.98 / fs_dac * 2 ** 32))
    rw = top.ro_word_for(gw, fs_dac, fs_adc)
    f = gw * fs_dac / 2 ** 32

    def tone(t0, lat_dac_samples=0, n=4096):
        k = spg * t0 + np.arange(n)
        c = (f / fs_adc * k - f / fs_dac * lat_dac_samples) % 1.0
        return 300 * np.cos(2 * np.pi * c + 0.7)

    ph = [P.abs_phase(tone(t0), t0, rw, spg)[0] for t0 in (1000, 123457, 2 ** 33 + 5, 3 * 10 ** 10)]
    assert max(abs(P.wrap(np.array(ph) - ph[0]))) < 0.05
    d = P.wrap(P.abs_phase(tone(1000, 1), 1000, rw, spg)[0] - ph[0])
    assert abs(P.wrap(d + (360 * f / fs_dac) % 360)) < 0.05


def test_q2t10_phase_dry_run(tmp_path):
    """q2t10_phase on the BFG1 image, dry run: stationary within each group; reloads give new phases
    (reported, a failure only with --require-reproducible); --ref compares across runs."""
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    base = [sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t10_phase.py"), "--image", str(img),
            "--dry-run", "--freq", "5801.98", "--repeats", "3", "--spacing-s", "0", "--unsafe-limits"]
    out = tmp_path / "out"
    r = subprocess.run(base + ["--out", str(out), "--zone-toggle", "--restart-tiles", "--reloads", "2"],
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0 and "load 2: phase stationary" in r.stdout, r.stdout + r.stderr
    res = json.load(open(os.path.join(out, [f for f in os.listdir(out) if f.endswith(".json")][0])))
    m = res["measured"]
    assert abs(m["load 1 - load 0"]["value"]) > 3 and "phase per DAC sample of latency at this frequency" in m
    r = subprocess.run(base + ["--out", str(tmp_path / "o2"), "--reloads", "1", "--require-reproducible"],
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode != 0 and "load 1: same phase as load 0" in r.stdout, r.stdout + r.stderr
    ref = os.path.join(out, [f for f in os.listdir(out) if f.endswith(".json")][0])
    r = subprocess.run(base + ["--out", str(tmp_path / "o3"), "--ref", ref], capture_output=True, text=True, env=env,
                       timeout=300)
    assert r.returncode == 0 and "same load-0 phase as the --ref run" in r.stdout, r.stdout + r.stderr


# ---------------------------------------------------------------- fits of the swept experiments (q2_fit)
def _q2fit():
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    import q2_fit
    return q2_fit


def test_fits_recover_planted_values():
    F = _q2fit()
    rng = np.random.default_rng(7)
    # resonator dip (rspec, 15 rows) and qubit line (qspec)
    x = np.linspace(5795.5, 5798.5, 15)
    y = 30 - 20 / (1 + (2 * (x - 5797.2) / 0.6) ** 2) + rng.normal(0, 0.5, len(x))
    r = F.lorentzian(x, y, kind="rspec |z|", unit="MHz")
    assert r["significant"] and r["shape"] == "dip", r["summary"]
    assert abs(r["params"]["center"][0] - 5797.2) < 3 * r["params"]["center"][1] + 0.01
    assert abs(r["params"]["fwhm"][0] - 0.6) < 0.1
    x = np.linspace(1914, 1934, 41)
    r = F.lorentzian(x, 5 + 8 / (1 + (2 * (x - 1925.3) / 2.0) ** 2) + rng.normal(0, 0.5, len(x)))
    assert r["significant"] and r["shape"] == "peak" and abs(r["params"]["center"][0] - 1925.3) < 0.2
    # the operator's case: Rabi pi at 0.194 swept to 0.8 with noisy rows; a 3 pi reading (0.63) is the trap
    x = np.linspace(0, 0.8, 41)
    y = 3 * np.cos(np.pi * x / 0.194) + rng.normal(0, 1.5, len(x))
    r = F.rabi_amp(x, y)
    pi, epi = r["params"]["pi_amplitude"]
    assert r["significant"] and abs(pi - 0.194) < max(4 * epi, 0.004), r["summary"]
    assert r["summary"].startswith("rabi: pi amplitude 0.19") and "significant, dchi2" in r["summary"]
    # Rabi in length (free phase)
    x = np.linspace(4, 400, 41)
    r = F.rabi_len(x, 2 * np.cos(np.pi * x / 83.0 + 0.3) + rng.normal(0, 0.4, len(x)))
    assert r["significant"] and abs(r["params"]["pi_length"][0] - 83.0) < 2
    # T1
    x = np.linspace(0, 1250, 31)
    r = F.exp_decay(x, 1 + 10 * np.exp(-x / 200.0) + rng.normal(0, 0.4, len(x)))
    T, eT = r["params"]["T"]
    assert r["significant"] and abs(T - 200) < 4 * eT and eT < 20, r["summary"]
    # Ramsey near the detuning; the implied qubit frequency, both signs
    x = np.linspace(0, 120, 48)
    y = 4 * np.exp(-x / 40.0) * np.cos(2 * np.pi * 0.0617 * x) + rng.normal(0, 0.4, len(x))
    r = F.ramsey(x, y, detune_mhz=0.0417, freq_q_mhz=1924.0)
    assert r["significant"] and abs(r["params"]["frequency"][0] - 0.0617) < 0.001
    assert abs(r["params"]["T2"][0] - 40) < 10
    c = r["qubit_freq_candidates_MHz"]
    assert min(abs(c[0] - 1924.02), abs(c[1] - 1924.02)) < 0.002 and abs(c[0] + c[1] - 2 * 1924.0) < 1e-9
    # the search stays near the detuning: a strong fringe far away is not taken
    y2 = y + 6 * np.cos(2 * np.pi * 0.18 * x)
    r2 = F.ramsey(x, y2, detune_mhz=0.0417, freq_q_mhz=1924.0)
    assert r2["search_band"][1] < 0.1 and r2["params"]["frequency"][0] < 0.1
    # a given per-row noise (from the traces) is used when larger than the residual scatter
    r3 = F.exp_decay(np.linspace(0, 1250, 31), 1 + 10 * np.exp(-np.linspace(0, 1250, 31) / 200.0), sigma_row=2.0)
    assert r3["sigma"] == 2.0 and r3["significant"]


@pytest.mark.parametrize("n", [15, 48])
def test_fits_noise_only_not_significant(n):
    F = _q2fit()
    rng = np.random.default_rng(100 + n)
    cases = [("lor", lambda x, y: F.lorentzian(x, y), np.linspace(0, 4, n)),
             ("rabi", lambda x, y: F.rabi_amp(x, y), np.linspace(0, 0.4, n)),
             ("rabilen", lambda x, y: F.rabi_len(x, y), np.linspace(4, 400, n)),
             ("t1", lambda x, y: F.exp_decay(x, y), np.linspace(0, 1250, n)),
             ("ramsey", lambda x, y: F.ramsey(x, y, 0.0417, 1924.0), np.linspace(0, 120, n))]
    for name, fn, x in cases:
        hits = []
        for _ in range(25):
            r = fn(x, 50 + rng.normal(0, 1, len(x)))
            assert r["ok"], (name, r)
            if r["significant"]:
                hits.append(r["summary"])
            else:
                assert "no significant fit" in r["summary"]
        assert not hits, (name, hits)


def test_fits_bad_data_do_not_crash():
    F = _q2fit()
    x = np.linspace(0, 1, 21)
    fns = [F.lorentzian, F.rabi_amp, F.rabi_len, F.exp_decay, F.damped_cos,
           lambda x, y: F.ramsey(x, y, 0.5, 1900.0)]
    for fn in fns:
        for y in (np.full(21, 3.0), np.full(21, np.nan), np.r_[np.nan, np.ones(20)], np.zeros(0), np.ones(3)):
            r = fn(x[:len(y)] if len(y) <= 21 else x, y)
            assert r["ok"] is False and not r["significant"] and r["summary"], (fn, y, r)
        y = np.sin(9 * x)
        y[[2, 5]] = np.nan                                     # NaN rows are dropped, the rest fitted
        r = fn(x, y)
        assert r["n"] == 19
    # fit_experiment never raises, whatever comes in; roamp has no model
    z = np.exp(1j * np.linspace(0, 1, 21)) * np.linspace(1, 5, 21)
    for exp in ("rspec", "qspec", "rabi", "rabilen", "t1", "ramsey", "roamp", "other"):
        out = F.fit_experiment(exp, x, z, detune=0.1, freq_q=1900.0)
        assert "summary" in out["main"]
        json.dumps(F.jsonable(out))
    out = F.fit_experiment("rabi", x, np.full(21, np.nan + 0j))
    assert not out["main"]["significant"]
    assert F.trace_noise(np.ones((3, 2))) is None


def test_qubit_chain_dry_run(tmp_path):
    # q2t09: rspec -> rabi -> t1 -> ramsey on g1-bfg1 with the dry run's planted qubit
    # (q2t06_sweep.fake_qubit); each fit feeds the next; a Rabi fit outside the range stops the chain
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC to build the conductor program")
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / "s3_sweep"), os.path.join(Q2, "sw", "s3_sweep.c"),
                    "16", f"-I{img}"], check=True)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    base = [sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t09_qubit.py"), "--image", str(img),
            "--dry-run", "--drive-tone", "drive", "--read-tone", "readout", "--freq-q", "1924", "--freq-r", "5797",
            "--max-amp", "0.45", "--amp-r", "0.15", "--read-us", "5", "--reps-rspec", "100", "--reps-rabi", "200",
            "--reps-t1", "200", "--reps-ramsey", "300"]
    out = tmp_path / "out"
    r = subprocess.run(base + ["--out", str(out)], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.load(open(sorted(out.glob("*.json"))[-1]))
    m = res["measured"]
    chain = m["chain"]["value"]
    assert [s["step"] for s in chain] == ["rspec", "rabi", "t1", "ramsey"] and all(s["significant"] for s in chain)
    assert abs(chain[0]["fed"]["freq_r"] - 5797.35) < 0.05                    # planted: --freq-r + 0.35
    assert chain[1]["used"]["freq_r"] == chain[0]["fed"]["freq_r"]
    assert abs(chain[1]["fed"]["pi_amp"] - 0.27) < 0.01                       # planted: 0.6 x the limit
    assert chain[2]["used"]["amp_q"] == chain[1]["fed"]["pi_amp"] == chain[3]["used"]["amp_q"]
    assert chain[2]["used"]["period_us"] >= 5 * 250 + 1250
    assert 150 < chain[2]["fed"]["T1_us"] < 260
    assert min(abs(f - 1924.02) for f in chain[3]["fed"]["freq_q_candidates"]) < 0.005
    assert "rabi: fit" in m and m["rabi: fit"]["value"]["significant"]
    assert "pi amplitude" in r.stdout and "CHAIN:" in r.stdout
    # a Rabi range that does not reach pi: the chain stops (FAIL) before t1, unless --pi-amp is given
    r = subprocess.run(base + ["--out", str(tmp_path / "o2"), "--rabi-max", "0.1"], capture_output=True, text=True,
                       env=env, timeout=300)
    assert r.returncode != 0 and "STOPPED" in r.stdout and "--- t1" not in r.stdout, r.stdout + r.stderr
    r = subprocess.run(base + ["--out", str(tmp_path / "o3"), "--rabi-max", "0.1", "--pi-amp", "0.27",
                               "--sequence", "rabi", "t1"], capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0 and "--- t1" in r.stdout, r.stdout + r.stderr
    # a drive pulse beyond the envelope memory is refused
    r = subprocess.run(base + ["--out", str(tmp_path / "o4"), "--len-q-ns", "2500"], capture_output=True, text=True,
                       env=env, timeout=300)
    assert r.returncode != 0 and "envelope memory" in r.stdout, r.stdout + r.stderr


def test_serve_bundle_lists_q2t09():
    src = open(os.path.join(REPO, "slab", "board-tests", "qick2", "make_serve_bundle.py")).read()
    assert '"q2t09_qubit"' in src


# ---------------------------------------------------------------- qubit tests q2t11..q2t14 (s3_rows, s3_shots)
def _q2qubit():
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests"))
    import q2_qubit
    return q2_qubit


def test_new_fits_recover_planted_values():
    F = _q2fit()
    rng = np.random.default_rng(3)
    x = np.arange(0, 721, 30.0)
    y = 0.5 + 0.45 * np.cos(np.radians(x - 37.0)) + rng.normal(0, 0.01, len(x))
    f = F.cos_phase(x, y, 0.01)
    assert f["significant"] and abs(f["params"]["phase"][0] - 37) < 3 and abs(f["params"]["period"][0] - 360) < 5
    assert abs(f["params"]["contrast"][0] - 0.9) < 0.03
    assert not F.cos_phase(x, rng.normal(0, 0.01, len(x)), 0.01)["significant"]
    b = np.linspace(-3, 3, 11)
    c = F.line_crossing(b, 0.5 + 0.05 * (b - 0.7), 0.5 - 0.04 * (b - 0.7) + rng.normal(0, 0.002, 11), 0.002, 0.002)
    assert c["significant"] and abs(c["params"]["crossing"][0] - 0.7) < 0.1
    assert not F.line_crossing(b, 0.5 + 0 * b + rng.normal(0, 0.01, 11), 0.5 + 0 * b + rng.normal(0, 0.01, 11),
                               0.01, 0.01)["significant"]
    xg = np.concatenate([rng.normal(0, 1, 1900), rng.normal(5, 1, 100)])
    xe = np.concatenate([rng.normal(5, 1, 1850), rng.normal(0, 1, 150)])
    h = F.gauss2_hist(xg, xe)
    p = h["params"]
    assert h["significant"] and abs(p["threshold"][0] - 2.5) < 0.3 and abs(p["w_e_given_g"][0] - 0.05) < 0.02
    assert abs(p["w_g_given_e"][0] - 0.075) < 0.02 and 4.5 < p["snr"][0] < 5.5 and p["e_above"][0]
    a = np.linspace(0, 0.5, 29)
    lz = F.lz_fit(a, 0.02 + 0.95 * (1 - np.exp(-(a / 0.05) ** 2)) + rng.normal(0, 0.01, 29), 0.01)
    assert lz["significant"] and abs(lz["params"]["a0"][0] - 0.05) < 0.005


def _g1_desc(tmp_path, programs=(), cfg="g1-bfg1"):
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", cfg + ".toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    for p in programs:
        subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / p), os.path.join(Q2, "sw", p + ".c"), "16",
                        f"-I{img}"], check=True, stdout=subprocess.DEVNULL)
    from qick.qick2 import top
    return img, top.load_description(str(img / (cfg + ".q2.json")))


def test_block_events_match_player_model(tmp_path):
    """q2_qubit.block_events (the dry run's pulse resolver) against player_emu.Player: slots, a frame
    increment, a toFrame chirp and a slot time offset give the same start times and phases."""
    QQ = _q2qubit()
    from qick.qick2 import player_drv as drv
    from qick.qick2.player_emu import Player, Slot, Tables, Bounds
    cfg = drv.default_cfg()
    tb = Tables(cfg)
    ps = [dict(t=0, freq=123456789, gain=Slot(0), env=0, dur=64, frame=0, inc=Slot(1), when="after"),
          dict(t=4, freq=987654321, frate=1 << 30, gain=2000, env=0, dur=128, frame=0, rampEnd="toFrame"),
          dict(t=12, freq=123456789, gain=3000, env=0, dur=64, frame=0, phase=Slot(2), toff=3)]
    _, b = drv.compile_pulses(ps, cfg=cfg, tables=tb, length=40, bounds=Bounds(lo={3: 0}, hi={3: 20}))
    slots = [1000, QQ.turns(77), QQ.turns(33), 7]
    evs = QQ.block_events(tb, b, slots, t_player=200)
    sched = [(1 + i, drv.cmd_slot(i, v)) for i, v in enumerate(slots)] + [(10, drv.cmd_start_at(b, 200))]
    got = Player(tb).run(300, drv.cmd_inputs(sched, cfg)).pulses
    assert [(e["tAbs"], e["phase"], e["frate"], e["q"]) for e in evs] == [(g.tAbs, g.phase, g.frate, g.q) for g in got]


def test_qubit_sim_rotations():
    QQ = _q2qubit()
    from qick.qick2 import player_drv as drv
    from qick.qick2.player_emu import Slot, Tables
    fs = 8.6016
    e = QQ.gauss_env(20, fs)
    area = QQ.area_ns(e, fs)
    tb = Tables(drv.default_cfg())
    _, b = drv.compile_pulses([dict(t=0, freq=int(1924.0 / 8601.6 * 2 ** 32), gain=Slot(0), env=0, dur=len(e))],
                              tables=tb)
    fq = dict(f_q=1924.0 / 8601.6 * 2 ** 32 * 8601.6 / 2 ** 32, T1=250.0, T2=60.0, alpha=-200.0, thermal=0.0,
              omega=np.pi / (0.2 * area))
    sim = QQ.QubitSim(fq, tb.cfg, fs, np.concatenate([e, np.zeros(16)]))
    pe = [sim.run(QQ.block_events(tb, b, [int(a * 32767), 0, 0, 0], t_player=15)) for a in (0.1, 0.2, 0.4)]
    assert abs(pe[0] - 0.5) < 0.02 and pe[1] > 0.98 and pe[2] < 0.03


def test_rows_and_shots_programs_in_emulator(tmp_path):
    """s3_rows: per-row blocks, slot values and frame resets as RowSweep plans them (emulator counts,
    pulse times and phases); the parameter block stays below the stack. s3_shots: pushes and the
    conditional pulses as Shots.plan says for given bits."""
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC to build the conductor programs")
    img, desc = _g1_desc(tmp_path, ["s3_rows", "s3_shots"])
    QQ = _q2qubit()
    from qick.qick2 import rows as RW, top, top_fake
    from qick.qick2.player_emu import Slot
    q2 = top.Qick2Core(top_fake.FakeWindow(desc), desc)
    rs = RW.RowSweep(q2, "drive", "readout", 0)
    a = rs.envelope("g", QQ.gauss_env(20, 8.6016))
    fw = q2.freq_word(1924.0)
    b = rs.block("pair", [dict(t=0, freq=fw, gain=8000, env=a, dur=704, frame=0, inc=Slot(1), when="after"),
                          dict(t=44, freq=fw, gain=Slot(0), env=a, dur=704, frame=0, phase=Slot(2))])
    rs.load(q2.matched_freq_words(5800.0)[0], 1024)
    rows = [RW.Row(None, 100, label="g"), RW.Row(b, 100, {0: 1000, 1: QQ.turns(90), 2: 0}),
            RW.Row(b, 100, {0: 2000, 1: 0, 2: QQ.turns(45)})]
    rs.configure(rows, 512, q2.matched_freq_words(5800.0)[1], reps=3, period=4096, woff=60, rgain=5000, presum=4)
    words = top.read_hex(str(img / "s3_rows.hex"))
    pr = rs.emulate(words, 100000, short=True)
    assert pr.avg["ro0"]["count"] == [1, 1, 1] and not any(any(v.values()) for v in pr.flags.values())
    dp = pr.tones["drive"].pulses
    assert len(dp) == 4 and [e.gain for e in dp] == [8000, 1000, 8000, 2000]
    # frames start at 0 every shot: the second pulse sees the first's increment (row 1) or its own phase (row 2)
    fr = lambda e: (e.phase - e.freq * e.tAbs) % 2 ** 32   # noqa: E731
    assert [fr(e) for e in dp] == [0, QQ.turns(90), 0, QQ.turns(45)]
    with pytest.raises(ValueError):
        RW.row_params([RW.Row(None, 10)] * 61)
    assert len(RW.row_params([RW.Row(None, 10)] * 60)) * 4 <= 2048 - RW.STACK_BYTES
    sh = RW.Shots(q2, "drive", "readout", 0)
    a = sh.envelope("g", QQ.gauss_env(20, 8.6016))
    bp = sh.block("prep", [dict(t=0, freq=fw, gain=Slot(0), env=a, dur=704)])
    bf = sh.block("pi", [dict(t=0, freq=fw, gain=7000, env=a, dur=704)])
    sh.load(q2.matched_freq_words(5800.0)[0], 1024)
    sh.template(q2.matched_freq_words(5800.0)[1], 512, 0, 0)
    sh.configure(4, [0, 7000], 4000, 60, 50, 600, nrounds=2, fbmask=1, fbpol=1, tfb=500, rgain=5000, prep=bp, fb=bf)
    bits = [1, 0, 0, 1, 1, 1, 0, 0]
    pr = sh.emulate(top.read_hex(str(img / "s3_shots.hex")), 100000, bits)
    plan = sh.plan(bits, 100000)
    want = sorted([p["t_prep"] + 15 for p in plan if p["t_prep"] is not None] +
                  [p["t_feedback"] + 15 for p in plan if p["t_feedback"] is not None])
    assert sorted(e.t + pr.tones["drive"].t0 for e in pr.tones["drive"].pulses) == want
    assert len(pr.pushes) == 1 + 4 + 2 + 2 * 8 + 2 and not any(any(v.values()) for v in pr.flags.values())
    with pytest.raises(ValueError):
        sh.configure(600, [0], 4000, 60, 50, 600, nrounds=2, tfb=500, prep=bp, fb=bf)   # FIFO


QUBIT = ["--freq-q", "1924", "--freq-r", "5797", "--amp-r", "0.2", "--read-us", "5", "--woff-ns", "1000",
         "--window-ns", "3500", "--period-us", "4500", "--pi-amp", "0.225", "--sigma-ns", "20", "--max-amp", "0.5"]


@pytest.mark.parametrize("script,extra,want", [
    ("q2t11_envelopes", ["--reps", "200", "--reps-drag", "300", "--rows", "15", "--shapes", "gauss", "flat", "drag",
                         "tri", "--assume-ramps"], ["drag: the pair crosses inside the betas", "rotation area equals"]),
    ("q2t12_chirp", ["--reps", "200", "--amps", "17", "--phase-step-deg", "60"],
     ["arp: the inversion is flat", "toFrame shifts the fringe as the player model says"]),
    ("q2t13_frames", ["--reps", "200", "--t2-guess-us", "70", "--waits", "21"],
     ["frame increment and pulse phase give the same fringe phase", "give the same fringe frequency"]),
    ("q2t14_reset", ["--shots-hist", "600", "--shots", "300", "--max-rounds", "2"],
     ["reset: residual excitation after one round", "condpi: row pi/2 ends in e"]),
])
def test_qubit_tests_dry_run(tmp_path, script, extra, want):
    """q2t11..q2t14 on the g1 image, dry run with the planted transmon: every check passes and the
    physics checks are among them (s3_rows / s3_shots built here by the test itself: not in the image)."""
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC to build the conductor programs")
    img, _ = _g1_desc(tmp_path)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    out = tmp_path / "out"
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"), "--image",
                        str(img), "--dry-run", "--out", str(out)] + QUBIT + extra, capture_output=True, text=True,
                       env=env, timeout=600)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    res = json.load(open(sorted(out.glob("*.json"))[-1]))
    names = [c["name"] for c in res["checks"]]
    for w in want:
        assert any(w in n for n in names), w
    assert "built from firmware/qick2/sw" in r.stdout


def test_qubit_tests_refuse_what_they_cannot(tmp_path):
    """q2t12 SKIPs on a board image without ramps; a 2.5 us drive pulse is refused; the readout tone
    defaults to the tone named 'readout' (q2t04 took channel 0's last tone, the drive on g1)."""
    QQ = _q2qubit()
    img, desc = _g1_desc(tmp_path)
    d, r = QQ.pick_tones(desc, None, None)
    assert (d["name"], r["name"]) == ("drive", "readout") and not QQ.has_ramps(d)
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC")
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t12_chirp.py"), "--image",
                        str(img), "--dry-run", "--out", str(tmp_path / "o"), "--parts", "arp", "--chirp-ns", "2500"]
                       + QUBIT, capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode != 0 and "envelope memory" in r.stdout, r.stdout[-3000:]


def test_has_ramps_needs_player_and_generator():
    """A tone plays ramps only with CHIRP = 1 on its player and ramps on its generator (the v6 wave word
    has no ramp fields: a CHIRP = 1 player alone plays ramps flat and sets 'unsupported'); a missing key
    means none. q2t12 SKIPs on a board without them, runs with them, and dry runs always simulate them."""
    QQ = _q2qubit()
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    import q2t12_chirp as T12
    import q2_harness as Q
    tone = lambda p, g: dict(name="drive", player=dict(params=p), generator=g)   # noqa: E731
    assert not QQ.has_ramps({}) and not QQ.has_ramps(tone({}, {}))
    assert not QQ.has_ramps(tone({"CHIRP": 1}, {})) and not QQ.has_ramps(tone({"CHIRP": 1}, {"ramps": 0}))
    assert not QQ.has_ramps(tone({"CHIRP": 0}, {"ramps": 1})) and not QQ.has_ramps(tone({}, {"ramps": 1}))
    assert QQ.has_ramps(tone({"CHIRP": 1}, {"ramps": 1}))

    class R:
        notes = []
        def note(self, m): self.notes.append(m)   # noqa: E301,E704
    g1 = tone({"CHIRP": 0}, {"ramps": 0})
    with pytest.raises(Q.Skip):
        T12.ramp_plan(g1, False, False, R())
    assert T12.ramp_plan(tone({"CHIRP": 1}, {"ramps": 1}), False, False, R()) == (False, True)
    # --assume-ramps: a CHIRP = 0 player drops the ramps silently; CHIRP = 1 before a generator without them flags
    assert T12.ramp_plan(g1, False, True, R()) == (False, False)
    assert T12.ramp_plan(tone({"CHIRP": 1}, {}), False, True, R()) == (True, False)
    assert T12.ramp_plan(g1, True, False, R()) == (False, True)


def test_deliver_and_bundle_list_the_qubit_programs_and_tests():
    from q2cfg import deliver
    names = [p for p, _ in deliver.programs(dict(conductor=dict(memory_kb=16), readouts=[1], averagers=[1]), "/x")]
    assert "s3_rows" in names and "s3_shots" in names
    src = open(os.path.join(REPO, "slab", "board-tests", "qick2", "make_serve_bundle.py")).read()
    for t in ("q2t11_envelopes", "q2t12_chirp", "q2t13_frames", "q2t14_reset"):
        assert '"%s"' % t in src


# ---------------------------------------------------------------- [player] chirp: ramps end to end
def test_player_chirp_absent_keeps_hash_and_hdl(tmp_path):
    """[player] chirp absent or false: the normalized configuration, its hash (s4ap 0x9436B00C as read
    on BF1, g1-bfg1 0x4AA78AED as built) and every generated file are those without the option; no
    player gets CHIRP = 1 or the ramp word, no generator RAMPS, and the description has no ramp keys."""
    for f, h in (("s4ap-bf1-box.toml", 0x9436B00C), ("g1-bfg1.toml", 0x4AA78AED)):
        raw = schema.load(os.path.join(Q2, "configs", f))
        c0, _ = schema.normalize(raw)
        assert "chirp" not in (c0.get("player") or {}) and gen.cfg_hash(c0) == h and not schema.player_chirp(c0)
        r0 = copy.deepcopy(raw)
        r0.setdefault("player", {})["chirp"] = False
        cf, _ = schema.normalize(r0)
        assert cf == c0 and gen.cfg_hash(cf) == h
        o0 = gen.generate(c0, str(tmp_path / (f + "0")), uid=1)
        of = gen.generate(cf, str(tmp_path / (f + "f")), uid=1)
        assert o0["desc"] == of["desc"]
        for name in os.listdir(tmp_path / (f + "0")):
            p0 = tmp_path / (f + "0") / name
            if p0.is_file() and name != "build.json":
                assert p0.read_bytes() == (tmp_path / (f + "f") / name).read_bytes(), name
        core = gen.gen_core(c0, gen.plan(c0))
        assert ".CHIRP(0)" in core and ".CHIRP(1)" not in core and "RAMP_WORD" not in core and ".RAMPS(" not in core
        assert "[239:0] wave" not in core
        assert "gen_ramp_clocks" not in o0["desc"]["timing"]
        assert all("ramps" not in t["generator"] and t["player"]["params"]["CHIRP"] == 0 for t in o0["desc"]["tones"])
        assert "Q2_GEN_RAMPS" not in open(tmp_path / (f + "0") / "q2_build.h").read()


def test_player_chirp_sets_ramps_in_core_and_description(tmp_path):
    """g1-bfg1-chirp = g1-bfg1 + [player] chirp: every player CHIRP = 1 with the 240-bit ramp word,
    every generator RAMPS = 1; the DAC latency 2 G more (q2_build.h, description); the description
    says ramps per tone, so q2_qubit.has_ramps is true and q2t12 runs instead of skipping."""
    c1, w = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1-chirp.toml")))
    c0, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1.toml")))
    assert c1["player"] == {"chirp": True} and gen.cfg_hash(c1) != gen.cfg_hash(c0)
    assert {k: v for k, v in c1.items() if k not in ("player", "name", "description")} == \
        {k: v for k, v in c0.items() if k not in ("name", "description")}
    assert "chirp" in c1["description"]
    P = gen.plan(c1)
    core = gen.gen_core(c1, P)
    for t in P["tones"]:
        i = t["index"]
        assert t["ramps"] and t["lead"] == 0
        pl = next(ln for ln in core.splitlines() if f") u_player{i} (" in ln)
        assert pl.startswith("qick2_player_axi #(.CHIRP(1), ") and pl.endswith(f".RAMP_WORD(1)) u_player{i} (")
        assert f"wire [239:0] wave{i}_tdata;" in core
        gl = next(ln for ln in core.splitlines() if f") u_gen{i} (" in ln)
        assert gl.startswith("axis_sg_b_v1 #(") and gl.endswith(f".RAMPS(1)) u_gen{i} (")
    assert core.count(".CHIRP(1)") == len(P["tones"]) and ".CHIRP(0)" not in core
    out = gen.generate(c1, str(tmp_path / "g1c"), uid=1)
    d = out["desc"]
    t0 = gen.timing(c0)
    assert d["timing"]["gen_ramp_clocks"] == schema.RAMP_CLOCKS == 2
    assert d["timing"]["dac_latency"] == t0["dac_latency"] + 2
    hdr = open(tmp_path / "g1c" / "q2_build.h").read()
    assert f"#define Q2_DAC_LATENCY {t0['dac_latency'] + 2} " in hdr and "#define Q2_GEN_RAMPS 2 " in hdr
    QQ = _q2qubit()
    sys.path.insert(0, os.path.join(REPO, "slab", "board-tests", "qick2"))
    import q2t12_chirp as T12
    for t in d["tones"]:
        assert t["player"]["params"]["CHIRP"] == 1 and t["player"]["params"]["RAMP_WORD"] == 1
        assert t["generator"]["ramps"] == 1 and QQ.has_ramps(t) and not QQ.ramps_raise_unsupported(t)

    class R:
        def note(self, m):
            raise AssertionError("no note expected: " + m)
    drive = [t for t in d["tones"] if t["name"] == "drive"][0]
    assert T12.ramp_plan(drive, False, False, R()) == (False, True)     # a board run runs, no skip
    # the estimate counts the ramped players and generators and names the risk
    e = estimate.estimate(c1)
    names = [r[0] for r in e["rows"]]
    assert "tone player with ramps (CHIRP = 1)" in names and "tone player" not in names
    assert sum(1 for n in names if n.strip().startswith("ramps on generator")) == 2
    assert any(r[0].startswith("ramps") for r in e["risks"])
    e0 = estimate.estimate(c0)
    assert "tone player with ramps (CHIRP = 1)" not in [r[0] for r in e0["rows"]]
    assert e["total"][4] - e0["total"][4] == 2 * 18


def test_player_chirp_multi_tone_blocks_have_no_ramps(tmp_path):
    """The rule: a multi-tone block has no ramps. With [player] chirp the schema warns, the block's
    player stays CHIRP = 0 (no ramp word) and its description says ramps = 0; it leads RAMP_CLOCKS
    less, so its output still meets the ramped single tones at the (2 G later) DAC latency."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-n35-mtbl6.toml"))
    c0, _ = schema.normalize(raw)
    r1 = copy.deepcopy(raw)
    r1["player"] = {"chirp": True}
    c1, w = schema.normalize(r1)
    assert any("player.chirp" in x and "no ramps" in x for x in w)
    P0, P1 = gen.plan(c0), gen.plan(c1)
    core = gen.gen_core(c1, P1)
    d = gen.generate(c1, str(tmp_path), uid=1)["desc"]
    for t0_, t1_, td in zip(P0["tones"], P1["tones"], d["tones"]):
        i = t1_["index"]
        if t1_["multi"]:
            assert not t1_["ramps"] and t1_["lead"] == t0_["lead"] - 2 > 0
            assert f"wire [159:0] wave{i}_tdata;" in core
            pl = next(ln for ln in core.splitlines() if f") u_player{i} (" in ln)
            assert pl.startswith("qick2_player_axi #(.CHIRP(0), ") and "RAMP_WORD" not in pl
            assert td["generator"]["ramps"] == 0 and td["player"]["params"]["CHIRP"] == 0
            assert td["player"]["lead"] == t1_["lead"]
        else:
            assert t1_["ramps"] and t1_["lead"] == 0 and td["generator"]["ramps"] == 1
    assert d["timing"]["max_player_lead"] == gen.timing(c0)["max_player_lead"] - 2
    assert d["timing"]["dac_latency"] == gen.timing(c0)["dac_latency"] + 2
    r2 = copy.deepcopy(raw)
    r2["player"] = {"chirp": "yes"}
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(r2)


def test_emulator_follows_the_tone_ramps(tmp_path):
    """top_emu plays what the hardware plays: both ramps (CHIRP = 1, generator ramps) keep frate and
    grate; a CHIRP = 0 player drops them (and a toFrame ramp end: later frames as without it) with no
    flag; CHIRP = 1 before a generator without ramps keeps the frames, plays flat, sets 'unsupported'."""
    sys.path.insert(0, os.path.join(REPO, "qick_lib"))
    from qick.qick2 import top_emu, player_drv as drv
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "g1-bfg1-chirp.toml")))
    desc = gen.generate(c, str(tmp_path), uid=1)["desc"]
    cfg = drv.default_cfg()
    tb = drv.compile_pulses([dict(t=0, freq=0x10000000, gain=9000, env=0, dur=64, frate=1 << 30, grate=1 << 16,
                                  rampEnd="toFrame"),
                             dict(t=8, freq=0x10000000, gain=9000, env=0, dur=32)], cfg, length=12)

    def run(chirp, ramps):
        d = copy.deepcopy(desc)
        for t in d["tones"]:
            t["player"]["params"]["CHIRP"] = chirp
            t["generator"]["ramps"] = ramps
        em = top_emu.Q2Emu(d)
        em.tables("drive", (cfg, tb))
        T = 1000 + top_emu.CMD_DELAY + d["timing"]["player_time_offset"] + 100
        em.ps_push(1000, 0, drv.cmd_start_at(tb[1], T))
        r = em.run_conductor([0x0000006F], until=3000)
        return r.tones["drive"].pulses, r.unsupported["drive"]
    both, u_both = run(1, 1)
    none, u_none = run(0, 0)
    v6, u_v6 = run(1, 0)
    assert (both[0].frate, both[0].grate) == (1 << 30, 1 << 16) and not u_both
    assert (none[0].frate, none[0].grate) == (0, 0) and not u_none and none[1].frame == 0
    assert (v6[0].frate, v6[0].grate) == (0, 0) and u_v6 and v6[1].frame == both[1].frame != 0


def test_q2t12_dry_run_on_the_chirp_image(tmp_path):
    """q2t12 on g1-bfg1-chirp's description: the drive tone plays ramps (recorded), so no 'no ramps' note,
    and the dry run's physics checks pass as on g1."""
    if not os.path.exists(GCC):
        pytest.skip("no RISC-V GCC to build the conductor programs")
    img, desc = _g1_desc(tmp_path, cfg="g1-bfg1-chirp")
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    out = tmp_path / "out"
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t12_chirp.py"), "--image",
                        str(img), "--dry-run", "--out", str(out), "--reps", "200", "--amps", "17",
                        "--phase-step-deg", "60"] + QUBIT, capture_output=True, text=True, env=env, timeout=600)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    res = json.load(open(sorted(out.glob("*.json"))[-1]))
    assert "has no ramps" not in json.dumps(res["notes"])
    assert res["measured"]["drive tone plays ramps (player CHIRP and generator ramps)"]["value"] is True
    names = [c["name"] for c in res["checks"]]
    assert any("toFrame shifts the fringe" in n for n in names)


def test_player_slim(tmp_path):
    """[player] slim: absent or false it changes nothing (hash, HDL); true, every player and single-tone
    generator is SLIM, T_OFF, the player's time offset and the DAC latency are 9 less, and the
    description, and the C header follow."""
    c0, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "x16-ref.toml")))
    cf, _ = schema.normalize(dict(copy.deepcopy(schema.load(os.path.join(Q2, "configs", "x16-ref.toml"))),
                                  player={"slim": False}))
    assert cf == c0 and gen.cfg_hash(cf) == gen.cfg_hash(c0)
    assert "SLIM" not in gen.gen_core(c0, gen.plan(c0))
    c1, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "x16-slim.toml")))
    assert {k: v for k, v in c1.items() if k not in ("name", "description", "player")} == \
        {k: v for k, v in c0.items() if k not in ("name", "description")}
    core = gen.gen_core(c1, gen.plan(c1))
    assert core.count(".SLIM(1)") == 32 and core.count(".PASS(0)") == 16 and core.count(".T_OFF(11)") == 16
    d = gen.generate(c1, str(tmp_path / "g"), uid=1)["desc"]
    t0 = gen.timing(c0)
    assert (d["timing"]["player_time_offset"], d["timing"]["dac_latency"]) == (6, 45)
    assert (t0["player_time_offset"], t0["dac_latency"]) == (15, 54)
    hdr = open(tmp_path / "g" / "q2_build.h").read()
    assert "#define Q2_PLAYER_OFFSET 6 " in hdr and "#define Q2_DAC_LATENCY 45 " in hdr
    assert all(t["player"]["params"]["SLIM"] == 1 and t["player"]["params"]["T_OFF"] == 11 for t in d["tones"])
    bad = dict(copy.deepcopy(schema.load(os.path.join(Q2, "configs", "x16-slim.toml"))), player={"slim": True, "chirp": True})
    with pytest.raises(schema.ConfigErrors):
        schema.normalize(bad)


@pytest.mark.parametrize("opt", ["frames", "bits"])
def test_player_options_off(opt):
    """[player] frames and bits: absent or false they change neither the hash nor the HDL."""
    f = os.path.join(Q2, "configs", "s3-bf1-chip-stream2.toml")
    raw = schema.load(f)
    c, _ = schema.normalize(raw)
    raw = schema.load(f)
    raw["player"][opt] = False
    if opt == "frames":
        del raw["player"]["frame_count"]             # (alone it is an error)
    c0, _ = schema.normalize(raw)
    del raw["player"][opt]
    c1, _ = schema.normalize(raw)
    assert c0 == c1 and gen.cfg_hash(c0) == gen.cfg_hash(c1) != gen.cfg_hash(c)
    if opt == "frames":
        assert "frame_count" not in c0["player"]
    word = {"frames": ".FRAMES(1)", "bits": "q2_bits"}[opt]
    assert word not in gen.gen_core(c0, gen.plan(c0)) and word in gen.gen_core(c, gen.plan(c))


def test_frame_count_config():
    """[player] frame_count: 3 unless set, per channel; in the HDL, the description and q2_build.h; wrong ones refused."""
    raw = schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-frames.toml"))
    c, _ = schema.normalize(copy.deepcopy(raw))
    P = gen.plan(c)
    assert c["player"]["frame_count"] == 3 and [schema.frame_count(c, i) for i in range(2)] == [3, 8]
    hdl = gen.gen_core(c, P)
    assert hdl.count(".NFRAMES(3)") == 2 and hdl.count(".NFRAMES(8)") == 1
    assert "Q2_FRAME_COUNTS {3, 3, 8}" in gen.gen_c_header(c, P)
    for where, v in ((None, 0), (None, 9), (None, True), (1, "3"), (0, 0)):
        bad = copy.deepcopy(raw)
        (bad["player"] if where is None else bad["channels"][where])["frame_count"] = v
        with pytest.raises(schema.ConfigErrors, match="1 to 8"):
            schema.normalize(bad)
    del raw["player"]["frames"]
    with pytest.raises(schema.ConfigErrors, match=r"channels\[1\] \(m\).*frames = true"):
        schema.normalize(raw)


@pytest.fixture(scope="module")
def frames_image(tmp_path_factory):
    d = tmp_path_factory.mktemp("frames")
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s3-bf1-chip-frames.toml")))
    return d, gen.generate(c, str(d), uid=1)["desc"]


def test_frame_count_library(frames_image):
    """A frame a channel does not have is refused by the tables, the loader, the commands and the emulator, naming the
    channel and its count; the rates are at 8.. for every count."""
    from qick.qick2 import player_drv as drv, top, top_emu
    from qick.qick2.player_emu import Cmd, Inp, Player, Tables
    desc = frames_image[1]
    q2 = top.Qick2Core.__new__(top.Qick2Core)
    q2.desc = desc
    assert [q2.frame_count(i) for i in range(3)] == [3, 3, 8]
    with pytest.raises(ValueError, match="different numbers"):
        q2.player_cfg()
    err = r"channel q has 3 phase frames \(0\.\.2\)"
    cfg = q2.player_cfg("drive")
    assert (cfg.nFrames, q2.player_cfg(2).nFrames) == (3, 8)
    tb = Tables(cfg)
    tb.pulse(gain=1, dur=16, frame=2)
    with pytest.raises(ValueError, match=err):
        tb.pulse(gain=1, dur=16, frame=3)
    with pytest.raises(ValueError, match=err):
        tb.frame_load([0] * 4)
    for f in (lambda: drv.cmd_frame(3, 0, cfg), lambda: drv.cmd_prepare(3, 0, cfg), lambda: drv.cmd_prepare(11, 0, cfg)):
        with pytest.raises(ValueError, match=err):
            f()
    drv.cmd_prepare(10, 0, cfg)
    tb.block([(0, 0)], length=8)
    for w in (drv.cmd_frame(3, 5), drv.cmd_prepare(3, 5), drv.cmd_prepare(11, 5)):
        with pytest.raises(ValueError, match=err):
            Player(tb).run(5, drv.cmd_inputs([(1, w)], cfg))
    p = Player(tb)
    p.run(5, {0: Inp([Cmd.prepare(10, 7), Cmd.prepare(2, 9)])})
    assert (p.fpre, p.fprw) == ([0, 0, 9], [0, 0, 7])
    # tables compiled for another channel: taken if they use no more than this one has
    big = Tables(q2.player_cfg("multimode"))
    big.pulse(gain=1, dur=16, frame=2)
    big.block([(0, 0)], length=8)
    big.frame_load([1, 2, 3], [4, 5, 6])
    ops = drv.load_ops(big, nframes=3, channel="q")
    ad = [ops[i + 1][2] for i, o in enumerate(ops) if o == ("w", drv.SEL, drv.TBL["frames"])]
    assert ad == [0, 1, 2, 8, 9, 10]
    em = top_emu.Q2Emu(desc)
    em.tables("drive", (big.cfg, big))
    for change in (lambda: big.pulse(gain=1, dur=16, frame=5), lambda: big.frame_load([0] * 4 + [1]), lambda: big.frame_load([], [0] * 4 + [1])):
        n = len(big.pulses)
        change()
        for f in (lambda: drv.load_ops(big, nframes=3, channel="q"), lambda: em.tables("drive", (big.cfg, big))):
            with pytest.raises(ValueError, match=err):
                f()
        em.tables("multimode", (big.cfg, big))
        del big.pulses[n:]
        big.frame_load([])
    old = copy.deepcopy(desc)                      # an image from before frame_count: eight
    del old["tones"][0]["player"]["params"]["NFRAMES"]
    assert drv.frame_count(old, 0) == 8


@pytest.mark.skipif(not os.path.exists(GCC), reason="no RISC-V GCC")
def test_frame_count_conductor(frames_image, tmp_path):
    """q2_frame and q2_frame_prepare with a constant frame that the tone does not have do not compile."""
    d = frames_image[0]
    for body, ok in (("q2_frame(0, 2, 1); q2_frame_prepare(1, Q2_RATE(2), 1); q2_frame(2, 7, 1);", True), ("q2_frame(0, 3, 1);", False),
                     ("q2_frame_prepare(1, 3, 1);", False), ("q2_frame_prepare(1, Q2_RATE(3), 1);", False), ("q2_frame(2, 8, 1);", False)):
        for inc in ('#include "qick2.h"\n#include "q2_build.h"\n', '#include "q2_build.h"\n#include "qick2.h"\n'):
            (tmp_path / "t.c").write_text(inc + "int main(void) { %s return 0; }\n" % body)
            r = subprocess.run([GCC, "-march=rv32im_zicsr", "-mabi=ilp32", "-O2", "-Wall", "-Werror", "-ffreestanding", "-c", "-I", str(d), "-I",
                                os.path.join(Q2, "sw"), str(tmp_path / "t.c"), "-o", str(tmp_path / "t.o")], capture_output=True, text=True)
            assert (r.returncode == 0) == ok, (body, r.stderr)
            assert ok or "no such phase frame" in r.stderr


@pytest.mark.skipif(not os.path.exists(GCC), reason="no RISC-V GCC")
@pytest.mark.parametrize("script,faults", [("q2t18_condstream", ["stuck", "drop"]), ("q2t19_frames", ["rate", "set", "frame"]),
                                          ("q2t20_bits", ["off", "second", "slow"]), ("q2t19_frames 1 3", ["rate", "set", "frame"])])
def test_branch_image_board_tests(script, faults, tmp_path):
    """q2t18, q2t19 and q2t20 on the emulator of g1-bfg1-branch: they pass, and fail with every planted fault."""
    from q2cfg import deliver
    raw = schema.load(os.path.join(Q2, "configs", "g1-bfg1-branch.toml"))
    script, *counts = script.split()               # other frame counts per channel
    for ch, k in zip(raw["channels"], counts):
        ch["frame_count"] = int(k)
    c, _ = schema.normalize(raw)
    img = tmp_path / "img"
    desc = gen.generate(c, str(img), uid=1)["desc"]
    for p, extra in deliver.programs(desc, str(img)):
        if p in ("s3_stream", "s3_frames", "s3_bits"):
            deliver.build_program(desc, str(img), p, extra)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    for fault in [None] + faults:
        r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"), "--image", str(img),
                            "--dry-run", "--out", str(tmp_path / "out")] + (["--dry-fault", fault] if fault else []),
                           capture_output=True, text=True, env=env, timeout=600)
        assert r.returncode == (1 if fault else 0), (fault, r.stdout[-3000:] + r.stderr[-2000:])


def test_stream_interconnect_clock():
    """The interconnect between the stream reader and the DDR4 controller switches 32 bytes per cycle of its aclk pin:
    that has to be the memory's clock (333 MHz), not the PS clock (100 MHz: 3.2 GB/s for all channels)."""
    from q2cfg import gen
    src = open(gen.__file__).read()
    assert re.search(r"get_bd_pins ddr4_0/c0_ddr4_ui_clk\][^\n]*get_bd_pins ddr_sc/aclk\]", src)
    assert re.search(r"get_bd_pins zynq_ultra_ps_e_0/pl_clk0\] \[get_bd_pins ddr_sc/aclk1\]", src)
