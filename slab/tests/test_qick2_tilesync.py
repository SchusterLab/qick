"""QICK II [clocks] tile_sync: the configuration rule, unchanged output without it, what is generated with it,
the library's sync on simulated converters with every way it can fail, and the dry run of q2t10_phase."""
import copy
import json
import os
import re
import subprocess
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
Q2 = os.path.join(REPO, "firmware", "qick2")
sys.path[:0] = [Q2, os.path.join(REPO, "qick_lib")]
from q2cfg import board, gen, schema  # noqa: E402
from qick.qick2 import tilesync as TS, top, top_fake  # noqa: E402

BENCH = os.path.join(REPO, "slab", "sim", "qick2_tilesync", "sync_bench.py")


def config(sync=True, N=36, src=("setups", "bf5.toml"), **kw):
    raw = schema.load(os.path.join(Q2, *src))
    raw["clocks"] = dict(N=N, **({} if sync is None else {"tile_sync": sync}))
    raw.update(kw)
    return schema.normalize(raw)[0]


def files(c, d):
    gen.generate(c, str(d), uid=0x12345678)
    out = {}
    for r, _, fs in os.walk(d):
        for f in fs:
            with open(os.path.join(r, f), "rb") as h:
                out[os.path.relpath(os.path.join(r, f), d)] = h.read()
    return out


# ---------------------------------------------------------------- configuration
@pytest.mark.parametrize("N", [35, 37, 38, 39])
def test_needs_a_multiple_of_four(N):
    with pytest.raises(schema.ConfigErrors, match="36 or 40"):
        config(N=N)
    assert "tile_sync" not in config(sync=False, N=N)["clocks"]


def test_type():
    for v in (1, "yes", None):
        with pytest.raises(schema.ConfigErrors, match="tile_sync"):
            config(sync=None, clocks=dict(N=36, tile_sync=v))


def test_off_is_as_before(tmp_path):
    """false is the same as absent: not in the normalized configuration, same hash, same files, no trace of it."""
    a, b = config(sync=None), config(sync=False)
    assert a == b and gen.cfg_hash(a) == gen.cfg_hash(b) != gen.cfg_hash(config())
    fa, fb = files(a, tmp_path / "a"), files(b, tmp_path / "b")
    assert fa == fb
    for name, t in fa.items():
        assert not re.search(rb"tile_sync|clktree|clkregs|user_sysref|Multi_Tile|pl_sysref|q2_sysref", t), name
    # an image that is on the boards (as in test_dac_power_mode)
    c, _ = schema.normalize(schema.load(os.path.join(Q2, "configs", "s4ap-bf1-box.toml")))
    assert gen.cfg_hash(c) == 0x9436B00C


# ---------------------------------------------------------------- what is generated
@pytest.fixture(scope="module")
def on(tmp_path_factory):
    d = tmp_path_factory.mktemp("sync")
    return config(), files(config(), d), d


def test_generated_structure(on):
    c, f, _ = on
    top_sv, core, xdc = (f[n].decode() for n in ("q2_top_bf5.sv", "q2_core_bf5.sv", "bf5.xdc"))
    shell, src = f["shell_bf5.tcl"].decode(), f["sources_bf5.f"].decode().split()
    # clocks: no tile clock, no divider of G
    assert "clk_g_src" not in top_sv and "BUFGCE_DIV" not in top_sv and not re.search(r"clk_dac\d", top_sv + shell)
    assert "q2_clktree #(.N(36)) u_clktree" in top_sv and "BUFGCE u_bufg_g (.I(g_src)" in top_sv and "BUFGCE u_bufg_r (.I(r_src)" in top_sv
    for s in gen.SOURCES_SYNC:
        assert "src/" + os.path.basename(s) in src
    # every converter tile the image enables, and SYSREF to the converters
    pr = gen.rfdc_props(c, gen.plan(c))
    sync = {k for k in pr if "Multi_Tile" in k}
    assert sync == {"DAC%d_Multi_Tile_Sync" % t for t in (0, 1, 2, 3)} | {"ADC%d_Multi_Tile_Sync" % t for t in (0, 1, 2)}
    # what the IP asks for: tile 0 on, and block 0 of every tile (bf5 itself uses DAC 31 and ADC 20 only)
    assert all(pr[k.replace("_Multi_Tile_Sync", "0_Enable").replace("DAC", "DAC_Slice").replace("ADC", "ADC_Slice")] == "true" for k in sync)
    assert all(f"[get_property CONFIG.{k} $usp_rf_data_converter_0] ne {{true}}" in shell for k in sync)
    for u in ("user_sysref_dac", "user_sysref_adc"):
        assert f"[get_bd_ports {u}] [get_bd_pins usp_rf_data_converter_0/{u}]" in shell and f".{u}({u})" in top_sv
    # resets: G and R wait for the MMCM; the AXI side of every block but the registers that must answer follows blk_rstn
    assert "negedge aresetn" not in top_sv + core and "negedge clk_ok" in top_sv and "negedge clk_ok" in core
    assert ".mresetn(mresetn_b)" in top_sv
    inst = re.findall(r"^(q2_\w+|qick2_\w+|axis_\w+)[^;]*? (u_\w+) \(([^;]*);", core, re.M)
    on_axi = {u for _, u, body in inst if re.search(r"aresetn\(aresetn\)", body)}
    assert on_axi == {"u_split", "u_sys", "u_clkregs"} and sum("aresetn(blk_rstn)" in b for _, _, b in inst) > 20
    # constraints
    pins = {"pl_clk_p": "E10", "pl_sysref_p": "E11"}
    for p, loc in pins.items():
        assert f"set_property PACKAGE_PIN {loc} [get_ports {p}]" in xdc
    assert "create_clock -name pl_clk -period 8.138 [get_ports pl_clk_p]" in xdc
    lines = [x for x in xdc.splitlines() if not x.startswith("#")]
    first = {k: next(i for i, x in enumerate(lines) if k in x) for k in ("-name pl_clk", "-name gclk", "-name rclk", "set clk_g ")}
    assert sorted(first, key=first.get) == ["-name pl_clk", "-name gclk", "-name rclk", "set clk_g "]
    assert "RFDAC" not in xdc and "RFDAC" not in f["build_bf5.tcl"].decode()
    assert xdc.count("u_bufg_g/O u_bufg_r/O u_clktree/u_bufg_c/O") == 2


def test_description(on):
    d = json.loads(on[1]["bf5.q2.json"])
    m = d["rfdc"]["mts"]
    assert m["dac_tiles"] == [0, 1, 2, 3] and m["adc_tiles"] == [0, 1, 2] and m["ref_tile"] == {"dac": 2, "adc": 2}
    assert d["rfdc"]["filler"] == ["10", "30", "00", "10"]
    assert m["target_latency"] == {"dac": -1, "adc": -1}
    assert d["config"]["clocks"]["tile_sync"] is True and "PL_CLK" in d["clocks"]["G_source"]
    assert [r["region"] for r in d["regions"] if r["name"] == "clktree"] == [6]
    # the numbers from the board go into board.SYNC_TARGETS
    old = dict(board.SYNC_TARGETS)
    try:
        board.SYNC_TARGETS[36] = dict(dac=700, adc=90)
        assert gen.sync_plan(gen.plan(on[0]))["target_latency"] == {"dac": 700, "adc": 90}
    finally:
        board.SYNC_TARGETS.clear()
        board.SYNC_TARGETS.update(old)


# ---------------------------------------------------------------- the library
def setup(on, targets=(300, 280), seed=1):
    desc = copy.deepcopy(json.loads(on[1]["bf5.q2.json"]))
    desc["rfdc"]["mts"]["target_latency"] = dict(dac=targets[0], adc=targets[1])
    w = top_fake.FakeWindow(desc)
    conv = top_fake.FakeConverters(seed)
    return w, conv, TS.TileSync(top.Qick2Core(w, desc), conv)


def test_sync_after_a_load(on):
    seen = []
    for seed in (1, 2, 3):
        w, conv, s = setup(on, seed=seed)
        r = s.run(reset=True, why="load")
        assert w.clk["locks"] == 2                         # the clock tree was started again
        tiles = [("dac", t) for t in range(4)] + [("adc", t) for t in range(3)]
        assert conv.calls == [("restart",) + x for x in tiles] + [("sync", "dac", (0, 1, 2, 3), 2, 300), ("sync", "adc", (0, 1, 2), 2, 280)]
        assert r is s.record and set(r["dac"]["latency"]) == {"0", "1", "2", "3"} and set(r["adc"]["latency"]) == {"0", "1", "2"}
        json.dumps(r)
        seen.append([conv.delay[x] for x in tiles])
    assert seen[0] == seen[1] == seen[2] == [300] * 4 + [280] * 3


@pytest.mark.parametrize("fault, text", [("no_pl_clk", "no PL_CLK"), ("no_sysref", "no SYSREF"), ("no_lock", "not locked"),
                                         ("slip", "different phases"), ("lost", "lost its lock")])
def test_clock_faults(on, fault, text):
    w, conv, s = setup(on)
    w.clk_fault = fault
    s.LOCK_S = 0.05
    with pytest.raises(TS.TileSyncError, match=text) as e:
        s.run(reset=True)
    assert e.value.record["clocks"] and s.record is None and not any(x[0] == "sync" for x in conv.calls)
    assert not w.clk["note"].get(0x40)


def test_wrong_clock_frequency(on):
    w, conv, s = setup(on)
    w.f_g *= 1.05
    with pytest.raises(TS.TileSyncError, match="G clock runs at"):
        s.run()


@pytest.mark.parametrize("kind", ["dac", "adc"])
@pytest.mark.parametrize("code, text", [(1, "not supported"), (2, "timeout"), (8, "marker mismatch"), (512, "not enabled"), (4096, "SYSREF frequency"),
                                        (2 | 16, "timeout, a delay beyond"), (1 << 20, "unknown bits 0x100000")])
def test_sync_status_is_an_error(on, kind, code, text):
    w, conv, s = setup(on)
    conv.fail = {kind: code}
    with pytest.raises(TS.TileSyncError, match=text) as e:
        s.run()
    assert kind.upper() in str(e.value) and e.value.record[kind]["status"] == code
    assert s.record is None and s._stored() is None


def test_target_too_low_and_pll(on):
    w, conv, s = setup(on, targets=(100, 280))
    with pytest.raises(TS.TileSyncError, match="target latency below"):
        s.run()
    w, conv, s = setup(on)
    conv.unlocked = {("adc", 2)}
    with pytest.raises(TS.TileSyncError, match="PLL of ADC tile 2"):
        s.run()


def test_clock_fails_during_the_sync(on):
    w, conv, s = setup(on)
    sync = conv.sync

    def bad(*a):
        w.clk_fault = "slip"
        return sync(*a)
    conv.sync = bad
    with pytest.raises(TS.TileSyncError, match="different phases"):
        s.run()
    assert s._stored() is None


def test_restart_syncs_again_and_reports_failures(on):
    w, conv, s = setup(on)
    s.run(reset=True)
    conv.calls = []
    r = s.restart_tiles(dac=[0], adc=[2])
    assert [c[:2] for c in conv.calls] == [("restart", "dac"), ("restart", "adc"), ("sync", "dac"), ("sync", "adc")]
    assert w.clk["locks"] == 2 and r["why"] == "tile restart" and conv.delay["dac", 0] == 300

    def broken(kind, tile):
        raise RuntimeError("state 7")
    conv.restart = broken
    with pytest.raises(TS.TileSyncError, match="restart of DAC tile 1 failed: state 7"):
        s.restart_tiles(dac=[1])
    assert s._stored() is None                 # the old record does not outlive the restart


def test_attach(on):
    """A later process finds the record and leaves the converters alone; without one it syncs."""
    w, conv, s = setup(on, targets=(-1, 280))
    first = s.run(reset=True)
    conv.calls = []
    later = TS.TileSync(s.q2, conv)
    r = later.attach()
    assert conv.calls == [] and w.clk["locks"] == 2
    assert {k: r[k] for k in ("dac", "adc")} == {k: first[k] for k in ("dac", "adc")} and "earlier process" in r["why"]
    w.clk_fault = "lost"
    with pytest.raises(TS.TileSyncError, match="lost its lock"):
        later.attach()
    w.clk_fault = None
    w.clk["note"][0x48] ^= 1                    # damaged: not believed
    assert later.attach()["why"].startswith("first use") and w.clk["locks"] == 3


def test_driver_call(monkeypatch):
    """XrfdcConverters: the arguments of XRFdc_MultiConverter_Sync, with a stand-in for pynq's xrfdc and its cffi."""
    cfg = types.SimpleNamespace(Tiles=0, RefTile=0, Target_Latency=0, SysRef_Enable=0, Marker_Delay=9, Offset=[1, 2, 3, 4], Latency=[5, 6, 7, 8])
    calls, known = [], []

    class Ffi:
        NULL = None

        def typeof(self, n):
            if not known:
                raise KeyError(n)

        def cdef(self, t):
            assert "XRFdc_MultiConverter_Sync_Config" in t
            known.append(t)

        def new(self, t):
            return cfg

    def sync(inst, kind, c):
        calls.append((inst, kind, c.Tiles, c.RefTile, c.Target_Latency, c.SysRef_Enable))
        return 0
    lib = types.SimpleNamespace(XRFdc_MultiConverter_Init=lambda *a: 0, XRFdc_MultiConverter_Sync=sync, XRFDC_DAC_TILE=1, XRFDC_ADC_TILE=0)
    monkeypatch.setitem(sys.modules, "xrfdc", types.SimpleNamespace(_ffi=Ffi(), _lib=lib))
    d = TS.XrfdcConverters(types.SimpleNamespace(_instance="inst"))
    assert d.sync("dac", [0, 1, 2], 2, -1) == (0, 9, [1, 2, 3, 4], [5, 6, 7, 8])
    d.sync("adc", [2], 2, 90)
    assert calls == [("inst", 1, 0b0111, 2, -1, 1), ("inst", 0, 0b0100, 2, 90, 1)] and len(known) == 1


@pytest.mark.parametrize("sync, download", [(True, True), (True, False), (False, True)])
def test_soc_runs_it(on, tmp_path, monkeypatch, sync, download):
    """Qick2Soc: a sync after a load, a check on attaching, nothing without the option (stand-ins for pynq and the box)."""
    c, d = (config(), on[2]) if sync else (config(sync=False), tmp_path)
    if not sync:
        files(c, d)
    desc = top.load_description(os.path.join(d, "bf5.q2.json"))
    if sync:
        desc["rfdc"]["mts"]["target_latency"] = dict(dac=300, adc=280)
    p = tmp_path / "d.json"
    p.write_text(json.dumps(desc))
    conv = top_fake.FakeConverters()

    class Box(dict):
        def __init__(self, bitfile, no_tproc, download=True):
            self.rf = conv
    monkeypatch.setitem(sys.modules, "pynq", types.SimpleNamespace(MMIO=lambda base, size: top_fake.FakeWindow(desc)))
    monkeypatch.setitem(sys.modules, "qick.qick", types.SimpleNamespace(RFDC=type("RFDC", (), {"map_clocks": None})))
    monkeypatch.setitem(sys.modules, "qick.qickbox", types.SimpleNamespace(QickBoxSoc=Box))
    monkeypatch.setattr(TS, "XrfdcConverters", lambda rf: rf)
    soc = top.Qick2Soc("x.bit", description=str(p), download=download)
    if not sync:
        assert soc.tile_sync is None and "tile_sync" not in soc and not conv.calls
        return
    assert soc["tile_sync"]["why"] == ("load" if download else "first use of a loaded image") and conv.delay["dac", 3] == 300
    conv.fail = {"adc": 2}
    with pytest.raises(TS.TileSyncError, match="ADC tiles"):
        top.Qick2Soc("x.bit", description=str(p), download=download)


# ---------------------------------------------------------------- board test, dry
def q2t10(img, out, *extra):
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "board-tests", "qick2", "q2t10_phase.py"), "--image", str(img), "--dry-run",
                        "--freq", "5801.98", "--repeats", "3", "--spacing-s", "0", "--lead-ms", "30", "--unsafe-limits", "--out", str(out), "--restart-tiles", "--reloads", "2",
                        "--require-reproducible"] + list(extra), capture_output=True, text=True, timeout=200,
                       env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
    fs = [f for f in os.listdir(out) if f.endswith(".json")]
    return r, json.load(open(os.path.join(out, fs[0])))


def test_q2t10_dry_run(tmp_path):
    """With fixed targets the phase is the same after a tile restart and after reloads, and every sync is in the
    result; with targets -1 the largest latency decides and the phase moves (the note says so); a target that is too
    low ends the test."""
    c = config(src=("configs", "g1-bfg1.toml"))
    img = tmp_path / "img"
    files(c, img)
    p = img / (c["name"] + ".q2.json")
    d = json.loads(p.read_text())
    r, res = q2t10(img, tmp_path / "o1")
    assert r.returncode != 0 and "same phase as load 0" in r.stdout and "largest latency" in json.dumps(res), r.stdout + r.stderr
    d["rfdc"]["mts"]["target_latency"] = dict(dac=300, adc=280)
    p.write_text(json.dumps(d))
    r, res = q2t10(img, tmp_path / "o2")
    assert r.returncode == 0, r.stdout + r.stderr
    syncs = res["firmware"]["tile_sync"]
    assert [x["why"] for x in syncs] == ["load", "tile restart", "load", "load"]
    assert sum(k.startswith("tile sync") for k in res["measured"]) == 8
    d["rfdc"]["mts"]["target_latency"] = dict(dac=100, adc=280)
    p.write_text(json.dumps(d))
    r, res = q2t10(img, tmp_path / "o3")
    assert r.returncode != 0 and res["status"] == "ERROR" and "target latency below" in res["reason"], r.stdout


# ---------------------------------------------------------------- simulation (Vivado's simulator)
@pytest.mark.long
@pytest.mark.skipif(not os.path.exists("/opt/xilinx/vivado-shell") or not os.access("/scratch/slab-qick", os.W_OK), reason="no simulator")
def test_clock_tree_simulation():
    """slab/sim/qick2_tilesync: one phase after every reset; the wrong versions are caught."""
    r = subprocess.run([sys.executable, BENCH, "/scratch/slab-qick/sync/pytest"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
