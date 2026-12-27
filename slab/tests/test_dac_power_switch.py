"""QickSoc.set_dac_power(): never the 20 mA mode at 3.0 V, whatever step fails; registers restored bit for bit."""
import ast
import os
import types

import pytest

SRC = os.path.join(os.path.dirname(__file__), "..", "..", "qick_lib", "qick", "qick.py")
REGS_20 = {0x1C4: 0x2345, 0x1CC: 0x4878 | 0x20, 0x1D0: 0x87C3, 0x198: 0x0}


class Board:
    """The rail and the DAC registers; every change is checked against the rule."""

    def __init__(self, vop=False, rail_stuck=False, fail_dac=None):
        self.rail, self.stuck, self.fail = 3.0 if vop else 2.48, rail_stuck, fail_dac
        self.regs, self.trace = {}, []
        for t in range(2):
            for b in range(4):
                base = 0x6000 + 0x4000 * t + 0x400 * b
                for o, v in REGS_20.items():
                    self.regs[base + o] = v & ~0x20 if vop and o == 0x1CC else v

    def rule(self):
        comp = [a for a, v in self.regs.items() if a & 0x3ff == 0x1CC and v & 0x20]
        assert not (comp and self.rail > 2.6), "20 mA mode at %.2f V" % self.rail

    def read(self, a):
        return self.regs[a]

    def write(self, a, v):
        self.regs[a] = v & 0xffff & ~(0x20 if a & 0x3ff == 0x1D0 else 0)      # the update bit clears itself
        self.rule()

    def set_rail(self, v):
        self.trace.append(v)
        if not self.stuck:
            self.rail = v
        self.rule()

    # the driver
    def comp(self, inst, t, b, en):
        if (t, b) == self.fail:
            return 1
        a = 0x6000 + 0x4000 * t + 0x400 * b + 0x1CC
        self.regs[a] = self.regs[a] & ~0x20 | en << 5
        self.rule()
        return 0

    def vop(self, inst, t, b, ua):
        base = 0x6000 + 0x4000 * t + 0x400 * b
        assert not self.regs[base + 0x1CC] & 0x20
        self.regs[base + 0x1C4], self.regs[base + 0x198] = 0xA345, 1
        self.regs[base + 0x1CC] = 0x7F03
        self.regs[base + 0x1D0] = int((ua - 1400) / 43.75) << 6
        return 0


def soc(b, board="ZCU216", gen=2):
    tree = ast.parse(open(SRC).read())
    clock = types.SimpleNamespace(now=0.0)
    clock.time, clock.sleep = lambda: clock.now, lambda s: setattr(clock, "now", clock.now + s)
    ns = dict(time=clock, read_dac_avtt=lambda: b.rail, set_dac_avtt=b.set_rail, tca6416_gpiochip=lambda: "chip",
              xrfdc=types.SimpleNamespace(_lib=types.SimpleNamespace(XRFdc_SetDACCompMode=b.comp, XRFdc_SetDACVOP=b.vop)))
    want = {"RFDC": ("DAC_POWER_REGS", "DAC_COMP_MASK", "DAC_UPDATE_MASK", "XRFDC_GEN3", "XRFDC_STEP_I_UA", "XRFDC_MIN_I_UA_INT",
                     "_dac_reg", "dac_in_vop", "_dac_enter_vop", "_dac_leave_vop", "_round_dac_curr"),
            "QickSoc": ("set_dac_power", "_set_avtt_checked")}
    for c in tree.body:
        if isinstance(c, ast.ClassDef) and c.name in want:
            c.bases, c.body = [ast.Name("dict", ast.Load())], [
                n for n in c.body if getattr(n, "name", None) in want[c.name]
                or isinstance(n, ast.Assign) and n.targets[0].id in want[c.name]]
            exec(compile(ast.fix_missing_locations(ast.Module([c], [])), SRC, "exec"), ns)
    rf = ns["RFDC"](ip_type=gen, dac_power="20mA", dacs={"%d%d" % (t, k): dict(index=(t, k)) for t in range(2) for k in range(4)})
    rf.mmio, rf._instance, rf.settings_cache = b, None, {"dac": {d: {} for d in rf["dacs"]}}
    s = ns["QickSoc"](board=board)
    s.rf = rf
    return s


def test_there_and_back():
    b = Board()
    s, before = soc(b), dict(b.regs)
    assert s.set_dac_power("VOP", 30.0) == 3.0 and s.rf["dac_power"] == "VOP"
    assert all(s.rf.dac_in_vop(d) for d in s.rf["dacs"])
    assert s.set_dac_power("20mA") == 2.5 and s.rf["dac_power"] == "20mA"
    assert b.regs == before and b.trace == [3.0, 2.5]
    assert s.set_dac_power("20mA") == 2.5 and b.trace == [3.0, 2.5]           # nothing to do


def test_failures_leave_a_safe_state():
    b = Board(fail_dac=(1, 2))                         # one DAC refuses to leave the 20 mA mode: the rail stays
    with pytest.raises(RuntimeError, match="did not leave"):
        soc(b).set_dac_power("VOP")
    assert b.trace == [] and b.rail < 2.6
    b = Board()
    s = soc(b)
    s.set_dac_power("VOP")
    b.stuck = True                                     # the rail does not come down: no DAC goes back to 20 mA
    with pytest.raises(RuntimeError, match="reads 3.000 V"):
        s.set_dac_power("20mA")
    assert all(s.rf.dac_in_vop(d) for d in s.rf["dacs"]) and s.rf["dac_power"] == "VOP"


def test_refusals():
    b = Board(vop=True)                                # built in VOP, or switched by another process
    with pytest.raises(RuntimeError, match="not switched to VOP by this process"):
        soc(b).set_dac_power("20mA")
    assert b.trace == []
    for kw in (dict(board="RFSoC4x2"), dict(gen=1)):
        with pytest.raises(RuntimeError, match="Gen 3"):
            soc(Board(), **kw).set_dac_power("VOP")
    with pytest.raises(ValueError):
        soc(Board()).set_dac_power("32mA")
    with pytest.raises(ValueError):
        soc(Board()).set_dac_power("VOP", 40.0)
