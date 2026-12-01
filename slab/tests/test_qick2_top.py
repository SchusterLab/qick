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
    (bad(channels__0__tones__0__envelope_words=100), "4096 (6.8 us"),
    (bad(channels__0__tones__0__envelope_words=8192), "only 4096 is built"),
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
    (bad(readouts=[{"adc": "20"}]), "step 3"),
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


@pytest.mark.parametrize("script", ["q2t00_identify", "q2t01_tone", "q2t02_overlap", "q2t03_conductor"])
def test_board_test_dry_runs(script, tmp_path):
    cfg = "s2-bf1ch-cond.toml"
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", cfg)))
    img = tmp_path / "img"
    gen.generate(c, str(img), uid=0x12345678)
    open(img / "s2_test.hex", "w").write("00000013\n" * 8)
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"))
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", script + ".py"),
                        "--image", str(img), "--dry-run", "--out", str(tmp_path / "out")],
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr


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
