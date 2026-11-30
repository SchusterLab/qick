"""The QICK II timing description (``qick2_timing.json``) and what is derived from it.

One file states the tone player's build parameters and leads (kE, the lookahead K =
dlead = cnotice, pipeline, FIFO, dq, lmin), the table word widths, the integration
offsets, the generator and readout latencies and the bias player's grid. Consumers:

* :func:`player_cfg` -> ``player_emu.Cfg`` (reference model and emulators);
* :func:`widths` -> ``player_layout.Widths`` (driver and benches);
* :func:`sv_package` -> the text of ``qick2_timing_pkg.sv`` (RTL parameters);
* ``slab/tests/test_qick2_timing.py`` checks that the RTL defaults, the reference Cfg
  defaults, the driver's widths and the bias model agree with the file.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qick2_timing.json")


@lru_cache(maxsize=None)
def _load(path: str = PATH) -> dict:
    with open(path) as f:
        return json.load(f)


def timing(path: str = PATH) -> dict:
    """The parsed description (a fresh copy)."""
    return json.loads(json.dumps(_load(path)))


def player_cfg(path: str = PATH, **over):
    """``player_emu.Cfg`` of the build described, with fields overridden by ``over``."""
    from .player_emu import Cfg
    d = _load(path)["player"]
    kw = {k: v for k, v in d["build"].items() if k != "chirp"}
    kw.update(d["leads"])
    kw.update(over)
    return Cfg(**kw)


def widths(path: str = PATH):
    """``player_layout.Widths`` of the build described."""
    from .player_layout import Widths
    d = _load(path)["player"]
    b = d["build"]
    w = {k: v for k, v in d["widths"].items() if k != "CMDQ"}
    return Widths(spc=b["spc"], pw=b["pw"], rf=b["rf"], gw=b["gw"], sw=b["sw"], LW=b["lw"], **w)


def min_lengths(cfg=None) -> dict:
    """Minimum block lengths of the rules (cycles)."""
    c = cfg or player_cfg()
    return {"any": 2, "fixed_or_loop": c.lmin, "lookup": c.dlead - c.kE if c.lw else 2}


def sv_package(path: str = PATH) -> str:
    """SystemVerilog package with every player parameter of the description."""
    d = _load(path)["player"]
    names = d["rtl_names"]
    lines = ["// Generated from qick_lib/qick/qick2/qick2_timing.json by",
             "// slab/sim/qick2_emulator/gen_timing.py. Do not edit.",
             "package qick2_timing_pkg;"]
    vals = dict(d["build"])
    vals.update(d["leads"])
    for k, n in names.items():
        v = vals[k]
        if isinstance(v, bool):
            lines.append(f"   localparam bit {n} = 1'b{int(v)};")
        else:
            lines.append(f"   localparam int {n} = {v};")
    for k, v in d["widths"].items():
        lines.append(f"   localparam int {k} = {v};")
    t = _load(path)["integration"]
    lines.append(f"   localparam int T_OFF = {t['t_off']};")
    lines.append("endpackage")
    return "\n".join(lines) + "\n"
