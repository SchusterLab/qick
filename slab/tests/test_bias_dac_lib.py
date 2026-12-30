"""Off-board tests for the lab changes to the RF-board bias DAC driver (ZCU216 QICK box).

None of this has run on a board. The tests drive the library's `spi` (AXI Quad SPI) and
`BiasDAC11001` drivers against a stand-in: a fake AXI Quad SPI register file wired to eight
fake DAC11001A (frame format, registers and power-on values from the data sheet, SLASEL0B),
with time advancing one tick per register access, so a caller faster than the wire is
modelled.

Lab changes tested (slab/CHANGES.md):
  1. CONFIG1 = 0x000E00: LDACMODE = 0, as the data sheet asks with LDAC grounded.
  2. spi.send_m waits for the transfer to finish (IPISR.DTR_Empty) before changing the
     slave select, so a frame is never cut short.
  3. BiasDAC11001 start-up: "hold" (default) adopts the code of a DAC that the library had
     configured before; "zero" writes 0 V as upstream does.

Run:  .venv/bin/python -m pytest slab/tests
"""
import sys
import types
from unittest import mock

import pytest

import qick  # noqa: F401  (imports as on a PC, before the stand-ins)

CFG1_POR = 0x004C80


class FakeDac:
    def __init__(self, code=0, config1=CFG1_POR):
        self.data, self.config1 = code, config1
        self.rd_word = None
        self.writes = []          # (address, 24-bit value)
        self.truncated = 0

    def frame(self, word):
        """One complete 32-bit frame. Returns what the DAC shifts out on SDO meanwhile."""
        out = self.rd_word if self.rd_word is not None else 0
        self.rd_word = None
        rw, addr, val = word >> 31, (word >> 24) & 0x7F, word & 0xFFFFFF
        if rw:
            reg = {1: self.data << 4, 2: self.config1}.get(addr, 0)
            self.rd_word = 1 << 31 | addr << 24 | reg
        else:
            self.writes.append((addr, val))
            if addr == 1:
                self.data = val >> 4
            elif addr == 2:
                self.config1 = val & 0x8CFFD0
        return out


class Field(int):
    """A register value whose bit fields can be read as attributes (as pynq's)."""
    FIELDS = {}

    def __getattr__(self, name):
        lo, w = self.FIELDS[name]
        return (int(self) >> lo) & ((1 << w) - 1)


class FakeSpiRegs:
    """Just enough of axi_quad_spi (PG153) in manual slave-select mode: SSR[2:0] = S0-S2,
    SSR[3] = SYNCn through the board's bus switch. A 32-bit element takes `ticks` register
    accesses on the wire."""

    def __init__(self, dacs, ticks=4):
        object.__setattr__(self, 'dacs', dacs)
        object.__setattr__(self, 'ticks', ticks)
        object.__setattr__(self, 't', 0)
        object.__setattr__(self, 'ssr', 0xFF)
        object.__setattr__(self, 'txq', [])        # words waiting
        object.__setattr__(self, 'cur', None)      # (word, finish tick)
        object.__setattr__(self, 'rx', [])
        object.__setattr__(self, 'ipisr', 0)
        object.__setattr__(self, 'spicr', types.SimpleNamespace())
        object.__setattr__(self, 'frame_words', [])

    def _tick(self):
        object.__setattr__(self, 't', self.t + 1)
        if self.cur is not None and self.t >= self.cur[1]:
            word = self.cur[0]
            sel = self.ssr & 7
            miso = 0
            if not self.ssr & 8:
                self.frame_words.append(word)
                miso = self.dacs[sel].frame(word)
                # frame() is called per completed word; a frame of one word is what the
                # bias driver sends. The DAC acts when SYNC rises (or at the 32nd edge).
            self.rx.append(miso)
            object.__setattr__(self, 'cur', None)
            if self.txq:
                object.__setattr__(self, 'cur', (self.txq.pop(0), self.t + self.ticks))
            else:
                object.__setattr__(self, 'ipisr', self.ipisr | 4)     # DTR_Empty

    def __setattr__(self, name, v):
        self._tick()
        v = int(v)
        if name == 'SPI_SSR':
            if (self.ssr & 8) == 0 and (v & 8 or (v & 7) != (self.ssr & 7)) and self.cur is not None:
                # SYNC rises (or the switch moves) while bits are still on the wire: the DAC
                # sees a short frame and ignores it; the rest of the word shifts into nothing
                self.dacs[self.ssr & 7].truncated += 1
                self.dacs[self.ssr & 7].rd_word = None
                object.__setattr__(self, 'cur', None)
                self.rx.append(0)
                if not self.txq:
                    object.__setattr__(self, 'ipisr', self.ipisr | 4)
            object.__setattr__(self, 'ssr', v)
        elif name == 'SPI_DTR':
            if self.cur is None:
                object.__setattr__(self, 'cur', (v, self.t + self.ticks))
            else:
                self.txq.append(v)
        elif name == 'IPISR':
            object.__setattr__(self, 'ipisr', self.ipisr ^ v)          # toggle on write
        elif name == 'SRR':
            pass
        else:
            raise AttributeError(name)

    def __getattr__(self, name):
        self._tick()
        if name == 'SPI_SSR':
            return type('R', (Field,), {'FIELDS': {'Selected_Slave': (0, 32)}})(self.ssr)
        if name == 'SPISR':
            busy = self.cur is not None or bool(self.txq)
            v = (0 if self.rx else 1) | (0 if busy else 4)
            return type('R', (Field,), {'FIELDS': {'RX_Empty': (0, 1), 'TX_Empty': (2, 1)}})(v)
        if name == 'SPI_RXFIFO_OR':
            return type('R', (Field,), {'FIELDS': {'Occupancy_Value': (0, 8)}})(max(len(self.rx) - 1, 0))
        if name == 'SPI_DRR':
            return type('R', (Field,), {'FIELDS': {'RX_Data': (0, 32)}})(self.rx.pop(0) if self.rx else 0)
        if name == 'IPISR':
            return type('R', (Field,), {'FIELDS': {'DTR_Empty': (2, 1)}})(self.ipisr)
        if name == 'SPICR':
            return self.spicr
        raise AttributeError(name)


@pytest.fixture
def hw(monkeypatch):
    """qick.drivers.hardware and qick.rfboard imported with stand-ins for pynq and the board libraries."""
    overlay = types.ModuleType('pynq.overlay')

    class DefaultIP:
        def __init__(self, description):
            self.register_map = description['_regs']
    overlay.DefaultIP = DefaultIP
    overlay.Overlay = type('Overlay', (), {})
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = lambda *a, **k: None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    # rfboard needs only the name QickSoc from qick.qick (which loads board libraries)
    qsoc = types.ModuleType('qick.qick')
    qsoc.QickSoc = type('QickSoc', (), {})
    # the board clock helpers load board C libraries at import; not needed here
    ipq = types.ModuleType('qick.ipq_pynq_utils.ipq_pynq_utils')
    ipq.__getattr__ = lambda name: mock.MagicMock()
    ipq_pkg = types.ModuleType('qick.ipq_pynq_utils')
    ipq_pkg.ipq_pynq_utils = ipq
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer),
                      ('qick.qick', qsoc), ('qick.ipq_pynq_utils', ipq_pkg),
                      ('qick.ipq_pynq_utils.ipq_pynq_utils', ipq)):
        monkeypatch.setitem(sys.modules, name, mod)
    mods = ('qick.ip', 'qick.drivers.hardware', 'qick.rfboard')
    for name in mods:
        monkeypatch.delitem(sys.modules, name, raising=False)
    import qick.drivers.hardware as hardware
    import qick.rfboard as rfboard
    yield types.SimpleNamespace(hw=hardware, rfb=rfboard)
    for name in mods:
        sys.modules.pop(name, None)


def make_bus(hw, codes=None, config1=CFG1_POR, ticks=4):
    dacs = [FakeDac(c, config1) for c in (codes or [0] * 8)]
    regs = FakeSpiRegs(dacs, ticks)
    spi = hw.hw.spi({'type': 'xilinx.com:ip:axi_quad_spi:3.2', 'fullpath': 'bias_spi',
                     'parameters': {'C_NUM_TRANSFER_BITS': '32'}, '_regs': regs})
    spi.config(lsb="msb", cpha="invert")
    return spi, regs, dacs


MID = 1 << 19                                   # code of 0 V


def test_config1_value(hw):
    spi, regs, dacs = make_bus(hw, ticks=1)     # a caller no faster than the wire
    hw.hw.BiasDAC11001(spi, ch_en=3)
    assert dacs[3].config1 == 0x000E00
    assert (dacs[3].config1 >> 14) & 1 == 0     # LDACMODE = 0: update at the 32nd SCLK edge
    assert dacs[3].config1 & (1 << 11)          # DSDO = 1: SDO on (readback)
    assert hw.hw.BiasDAC11001.CONFIG1 == 0x000E00


def test_send_waits_for_the_frame(hw):
    spi, regs, dacs = make_bus(hw, ticks=6)
    dac = hw.hw.BiasDAC11001(spi, ch_en=2)
    assert dacs[2].truncated == 0
    dac.set_volt(1.0)
    assert dacs[2].data == dac._volt2reg(1.0) >> 4 and dacs[2].truncated == 0
    assert dac.get_volt() == pytest.approx(1.0, abs=20e-6)


def test_without_the_wait_frames_are_cut(hw):
    """The finding (UPSTREAM-LOG B23): a caller faster than the wire cuts frames."""
    spi, regs, dacs = make_bus(hw, ticks=6)
    spi.wait_done = False                       # upstream behaviour
    hw.hw.BiasDAC11001(spi, ch_en=2)
    assert dacs[2].truncated >= 1 and dacs[2].config1 == CFG1_POR


@pytest.mark.parametrize('cfg1', [0x000E00, 0x004E00])
def test_start_holds_a_configured_dac(hw, cfg1):
    """Library restart on a box whose DACs were configured (by this or the upstream
    library): no DAC-DATA write, the present code is adopted."""
    codes = [MID + 1000 * i for i in range(8)]
    spi, regs, dacs = make_bus(hw, codes=codes, config1=cfg1)
    bias = [hw.hw.BiasDAC11001(spi, ch_en=i) for i in range(8)]
    for i in range(8):
        assert [a for a, _ in dacs[i].writes if a != 0] == [2]   # CONFIG1 only (0 = NOP read-out frames)
        assert dacs[i].data == codes[i]
        assert bias[i].get_volt() == pytest.approx(bias[i]._reg2volt(codes[i] << 4))
        assert bias[i].code_at_start == codes[i]


def test_start_after_power_on_writes_zero(hw):
    """A DAC still in its power-on state (CONFIG1 = 004C80h, output at zero scale) has no
    value to hold: it is set to 0 V as before."""
    spi, regs, dacs = make_bus(hw, codes=[0] * 8, config1=CFG1_POR)
    hw.hw.BiasDAC11001(spi, ch_en=5)
    assert dacs[5].data == MID and (1, MID << 4) in dacs[5].writes


def test_start_zero_option(hw):
    codes = [MID + 777] * 8
    spi, regs, dacs = make_bus(hw, codes=codes, config1=0x000E00)
    hw.hw.BiasDAC11001(spi, ch_en=1, init='zero')
    assert dacs[1].data == MID


def test_bad_option(hw):
    spi, regs, dacs = make_bus(hw)
    with pytest.raises(ValueError):
        hw.hw.BiasDAC11001(spi, ch_en=0, init='maybe')


def test_mixin_passes_the_option(hw):
    """RFQickSoc216V1(bitfile, bias_init='zero') reaches the bias drivers; default 'hold'."""
    seen = {}

    class Base:
        def __init__(self, bitfile=None, clk_output=None, **kwargs):
            seen['kwargs'] = kwargs

    class Soc(hw.rfb.RFQickSocMixin, Base):
        HAS_LO = False
        ip_dict = {}        # no RF-board output gate

        def _rfb_config(self):
            seen['init'] = self._bias_init

    Soc('x.bit')
    assert seen == {'kwargs': {}, 'init': 'hold'}
    Soc('x.bit', bias_init='zero', other=1)
    assert seen == {'kwargs': {'other': 1}, 'init': 'zero'}
