"""The QICK II timing description (qick_lib/qick/qick2/qick2_timing.json) against its
consumers: the tone player RTL's parameter defaults, the reference model's Cfg defaults,
the driver's configuration and widths, the bias model's Cfg, the generated SV package and
the emulator's readout stand-in. A difference means one side changed without the other."""
import dataclasses
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "qick_lib"))

from qick.qick2 import timing as T  # noqa: E402
from qick.qick2 import player_emu, player_drv, bias_emu  # noqa: E402

RTL = os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src", "qick2_player.sv")


def _rtl_params():
    out = {}
    for m in re.finditer(r"(?:parameter|localparam)\s+(?:int|bit)\s+(\w+)\s*=\s*([0-9']+b?[01]*|\d+)",
                         open(RTL).read()):
        v = m.group(2)
        out.setdefault(m.group(1), int(v.split("'b")[1], 2) if "'b" in v else int(v))
    return out


def test_rtl_defaults():
    d = T.timing()["player"]
    vals = dict(d["build"], **d["leads"])
    rtl = _rtl_params()
    for k, name in d["rtl_names"].items():
        assert rtl[name] == int(vals[k]), (name, rtl[name], vals[k])
    for k, v in d["widths"].items():
        assert rtl[k] == v, (k, rtl[k], v)


def test_reference_and_driver():
    assert T.player_cfg() == player_emu.Cfg()
    assert T.player_cfg() == player_drv.default_cfg()
    assert T.widths() == player_drv.WIDTHS


def test_bias():
    d = T.timing()["bias"]
    c = dataclasses.asdict(bias_emu.Cfg())
    for k, v in d.items():
        if k != "source":
            assert c[k] == v, k


def test_min_lengths():
    m = T.min_lengths()
    assert m == {"any": 2, "fixed_or_loop": 6, "lookup": 8}


def test_sv_package_up_to_date():
    r = subprocess.run([sys.executable, os.path.join(REPO, "slab", "sim", "qick2_emulator",
                                                     "gen_timing.py"), "--check"], capture_output=True)
    assert r.returncode == 0, r.stdout


def test_readout_latency_used():
    from qick.qick2.emu.system import System
    from qick.qick2.player_emu import Tables
    s = System()
    s.readout("r", Tables(T.player_cfg()))
    assert s.chans["r"].kw["latency"] == T.timing()["readout_standin"]["result_latency_cycles"]
