"""QICK II configurator (firmware/qick2/q2cfg): every check fires on a configuration that breaks
it, with a message that says what to do; good configurations generate; the board tests' dry runs
pass. Mutation check of the configurator: slab/tests/qick2_top_mutants.py."""
import copy
import json
import os
import subprocess
import sys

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
    assert core.count("qick2_player_axi #(") == sum(len(ch["tones"]) for ch in c["channels"])
    assert ("q2_cond #(" in core) == bool(c.get("conductor"))
    shell = open(tmp_path / ("shell_%s.tcl" % c["name"].replace("-", "_"))).read()
    assert "create_hier_cell_rfb_control" in shell and "M_AXI_Q2/Reg" in shell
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


@pytest.mark.parametrize("script", ["q2t00_identify", "q2t01_tone", "q2t02_overlap", "q2t03_conductor", "q2t04_feedback",
                                    "q2t05_avg"])
def test_board_test_dry_runs(script, tmp_path):
    cfg = "s3-bf1-chip-n35-avg.toml" if script == "q2t05_avg" else "s3-bf1-chip.toml"
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", cfg)))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    open(img / "s2_test.hex", "w").write("00000013\n" * 8)
    if script in ("q2t04_feedback", "q2t05_avg"):
        if not os.path.exists(GCC):
            pytest.skip("no RISC-V GCC to build the conductor program")
        prog = "s3_reset" if script == "q2t04_feedback" else "s3_avg"
        subprocess.run([os.path.join(Q2, "sw", "build.sh"), str(img / prog), os.path.join(Q2, "sw", prog + ".c"),
                        "16", f"-I{img}"], check=True)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                        "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")],
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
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


def test_board_test_limits(tmp_path):
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s1-bf1ch.toml")))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    base = [sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t01_tone.py"),
            "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")]
    for extra, why in ((["--amp", "0.5"], "amplitude"), (["--dac-att", "5", "5"], "DAC card attenuation"),
                       (["--adc-att", "3"], "ADC card attenuation")):
        r = subprocess.run(base + extra, capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == 3 and why in r.stdout, r.stdout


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
