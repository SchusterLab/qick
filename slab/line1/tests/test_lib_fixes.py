"""Small library fixes on line 1 (feat/lib-* branches merged into lab/line1-next), offline.

- feat/lib-rfb-dacrf-disable-all: DacRfCard216.disable_all() uses the RF Out card's own expander nets.
- feat/lib-ipq-dac-pll-ref: ZCU208Board.configure() enables RF_PLL_DAC_REF for the DAC PLL.
- feat/lib-rfb-readout-tile-link: readouts on ADC tiles 0 and 3 are linked to no daughter card.
- feat/lib-spi-ssr-comment: the SPI slave-select idle value (comment only; the behaviour is pinned here).
- feat/lib-rfb-card-bus-lock: the card-select context holds a lock, so threads cannot interleave.
- feat/lib-rfdc-live-getters: get_nyquist()/get_dac_curr() read the hardware; set_* keep the cache.

Stand-ins replace pynq, xrfdc, xrfclk and cffi; a model of the daughter-card bus records which card is selected
at every SPI transfer.
"""
import sys
import threading
import time
import types

import pytest

import qick  # noqa: F401

STUBBED = ('qick', 'pynq', 'xrfdc', 'xrfclk', 'cffi')


@pytest.fixture
def lib():
    saved = {n: m for n, m in sys.modules.items() if n.startswith(STUBBED)}

    class DefaultIP:
        def __init__(self, description):
            self.mmio = description.get('_mmio')
            if '_regmap' in description:
                self.register_map = description['_regmap']
    overlay = types.ModuleType('pynq.overlay')
    overlay.Overlay = type('Overlay', (), {})
    overlay.DefaultIP = DefaultIP
    buffer = types.ModuleType('pynq.buffer')
    buffer.allocate = None
    pynq = types.ModuleType('pynq')
    pynq.overlay, pynq.buffer = overlay, buffer
    xrfdc = types.ModuleType('xrfdc')
    xrfdc.RFdc = type('RFdc', (), {})
    xrfdc.EVNT_SRC_IMMEDIATE = 0
    xrfdc.MIXER_TYPE_FINE = 2
    xrfdc._ffi = types.SimpleNamespace(new=lambda ctype: [0])
    xrfdc._lib = types.SimpleNamespace()
    xrfclk = types.ModuleType('xrfclk')
    cffi = types.ModuleType('cffi')
    cffi.FFI = None
    bu = types.ModuleType('qick.board_utils')
    bu.read_dac_avtt = bu.set_dac_avtt = None
    for name in [n for n in sys.modules if n.startswith(('qick.',) + STUBBED[1:])]:
        del sys.modules[name]
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer), ('xrfdc', xrfdc),
                      ('xrfclk', xrfclk), ('cffi', cffi), ('qick.board_utils', bu)):
        sys.modules[name] = mod
    import qick.qick as qq
    import qick.rfboard as rfb
    import qick.drivers.hardware as hw
    yield types.SimpleNamespace(qq=qq, rfb=rfb, hw=hw, xrfdc=xrfdc)
    for name in [n for n in sys.modules if n.startswith(STUBBED)]:
        del sys.modules[name]
    sys.modules.update(saved)
    import qick as _q
    for n, m in saved.items():
        if n.startswith('qick.') and n.count('.') == 1:
            setattr(_q, n.split('.')[1], m)


# ---- model of the ZCU216 RF board's daughter-card bus ----------------------------------------------------------

class CardBus:
    """brd_sel_gpio (card number + enable) and the SPI buses behind it. Each card has an MCP23S08 expander whose
    upper nibble reads the card ID. Every transfer is recorded with the card selected at that moment."""
    def __init__(self, ids=None, delay=0.0):
        self.sel = None                      # selected card, None when disabled
        self.ids = ids or {}                 # slot -> card ID
        self.olat = {}                       # slot -> expander output latch
        self.log = []                        # (bus, selected card, ch_en, bytes)
        self.delay = delay
        self.hook = None

    # brd_sel_gpio.channel1
    def write(self, val, mask):
        self.sel = (val & 7) if val & 8 else None

    def spi(self, name, mcp_ch=None):
        bus = self

        class Spi:
            SPI_SSR = 0xff

            def config(self, **kw):
                pass

            def en_level(self, nch=4, chlist=[0], en_l="high"):
                v = sum(1 << c for c in chlist)
                return v if en_l == "high" else ((1 << nch) - 1) & ~v

            def send_receive_m(self, msg, ch_en, cs_t=""):
                return bus.transfer(name, msg, ch_en, mcp_ch)
        return Spi()

    def transfer(self, name, msg, ch_en, mcp_ch):
        sel = self.sel
        if self.hook:
            self.hook(name, sel)
        if self.delay:
            time.sleep(self.delay)
        self.log.append((name, sel, ch_en, bytes(msg)))
        if name == 'filter' and ch_en in (2, 4) and msg[0] in (0x40, 0x41) and sel is not None:
            if msg[1] == 0x09:               # GPIO register
                if msg[0] == 0x40:
                    self.olat[sel] = msg[2]
                else:
                    return bytes([0, 0, (self.ids.get(sel, 15) << 4) | (self.olat.get(sel, 0) & 0xf)])
        return bytes(len(msg))

    def mcp_writes(self):
        return [(sel, m[2]) for (bus, sel, ch, m) in self.log if bus == 'filter' and m[:2] == b'\x40\x09']


def card_soc(lib, bus):
    soc = types.SimpleNamespace()
    soc.board_sel = lib.rfb.BoardSelection(types.SimpleNamespace(channel1=bus))
    soc.filter_spi = bus.spi('filter')
    soc.attn_spi = bus.spi('attn')
    return soc


def make_card(lib, bus, soc, cls, slot):
    with soc.board_sel.enable_context(slot):
        gpio = lib.rfb.GpioMCP23S08(soc.filter_spi, ch_en=4 if slot < 4 else 2, dev_addr=0, iodir=0xf0)
        return cls(slot % 4, soc, gpio)


# ---- B36: DacRfCard216.disable_all ------------------------------------------------------------------------------

def test_rf_out_disable_all(lib):
    bus = CardBus(ids={1: 3})
    soc = card_soc(lib, bus)
    card = make_card(lib, bus, soc, lib.rfb.DacRfCard216, 1)
    card.chains[0].enable_rf(10, 10)
    card.chains[1].enable_rf(10, 10)
    assert bus.olat[1] & 0b11 == 0b11            # both 5 V supplies on
    n = len(bus.log)
    card.disable_all()                           # raised KeyError (RF In net names) before the fix
    assert bus.olat[1] & 0b11 == 0               # RFOUT5V0_EN0 and EN1 off
    writes = [(sel, m) for (b, sel, ch, m) in bus.log[n:] if b == 'filter']
    assert writes and all(sel == 1 for sel, _ in writes)   # every access with this card selected
    assert bus.sel is None                       # and deselected afterwards


# ---- B7: readout to card links ----------------------------------------------------------------------------------

class Blk(dict):
    pass


def rfb_soc(lib, bus, readouts):
    rfb = lib.rfb
    soc = Blk()
    soc['rf'] = {'tiles': {'adc': {}}}
    soc['extra_description'] = []
    soc.brd_sel_gpio = types.SimpleNamespace(channel1=bus)
    soc.filter_spi = bus.spi('filter')
    soc.attn_spi = bus.spi('attn')
    soc.bias_spi = bus.spi('bias')
    soc.bias_gpio = types.SimpleNamespace(channel1=types.SimpleNamespace(write=lambda v, m: None))
    soc.biases, soc.dac_chains, soc.adc_chains = [], [], []
    soc.gens = []
    for adc in readouts:
        b = Blk()
        b.readout = {'adc': adc}
        soc.setdefault('ro', []).append(b)
    soc.avg_bufs = soc.get('ro', [])
    soc.rf = types.SimpleNamespace(restart_adc_tile=lambda t: None)
    soc.clear_interrupts = lambda **kw: None
    for n in ('_rfb_config', 'rfb_enable_bias'):
        setattr(soc, n, types.MethodType(getattr(rfb.RFQickSoc216V1Mixin, n), soc))
    return soc


def test_readout_tiles_0_and_3_have_no_card(lib):
    rfb = lib.rfb
    # every ADC slot (4-7) holds an RF In card (ID 2), every DAC slot (0-3) an RF Out card (ID 3)
    bus = CardBus(ids={**{s: 3 for s in range(4)}, **{s: 2 for s in range(4, 8)}})
    soc = rfb_soc(lib, bus, ['00', '02', '10', '12', '20', '22', '30', '32'])
    soc._rfb_config()                            # raised IndexError for tile 3 before the fix
    link = {b.readout['adc']: b.rfb_ch for b in soc.avg_bufs}
    assert link['00'] is None and link['02'] is None      # tile 0 was linked to ADC cards 2 and 3
    assert link['30'] is None and link['32'] is None
    assert link['10'] is soc.adc_cards[0].chains[0]
    assert link['12'] is soc.adc_cards[1].chains[0]
    assert link['20'] is soc.adc_cards[2].chains[0]
    assert link['22'] is soc.adc_cards[3].chains[0]
    assert all(isinstance(link[k], rfb.AdcRfChain216) for k in ('10', '12', '20', '22'))


# ---- card-bus lock -----------------------------------------------------------------------------------------------

def test_card_select_lock_two_threads(lib):
    bus = CardBus(ids={0: 3, 5: 2})
    soc = card_soc(lib, bus)
    out = make_card(lib, bus, soc, lib.rfb.DacRfCard216, 0)
    inp = make_card(lib, bus, soc, lib.rfb.AdcRfCard216, 5)
    bus.log.clear()

    a_in, b_done = threading.Event(), threading.Event()

    def hook(name, sel):
        # thread A pauses at its first transfer, giving thread B the chance to select its card
        if threading.current_thread().name == 'A' and not a_in.is_set():
            a_in.set()
            b_done.wait(0.3)
    bus.hook = hook

    def run_a():
        out.chains[0].enable_rf(5, 5)

    def run_b():
        a_in.wait(1)
        inp.chains[1].enable_rf(7)
        b_done.set()

    ta, tb = threading.Thread(target=run_a, name='A'), threading.Thread(target=run_b, name='B')
    ta.start(); tb.start(); ta.join(2); tb.join(2)
    assert not ta.is_alive() and not tb.is_alive()
    sel_a = [sel for (b, sel, ch, m) in bus.log if b == 'filter' and ch == 4]
    sel_b = [sel for (b, sel, ch, m) in bus.log if b == 'filter' and ch == 2]
    att = [(sel, m) for (b, sel, ch, m) in bus.log if b == 'attn']
    assert sel_a and all(s == 0 for s in sel_a)          # A's expander traffic went to card 0 only
    assert sel_b and all(s == 5 for s in sel_b)          # B's to card 5 only
    assert all(s in (0, 5) for s, _ in att)
    assert bus.sel is None


def test_card_select_lock_reentrant_single_thread(lib):
    bus = CardBus()
    sel = lib.rfb.BoardSelection(types.SimpleNamespace(channel1=bus))
    with sel.enable_context(2):
        with sel.enable_context(2):          # nested, as card detection + filter set-up do
            assert bus.sel == 2
        assert bus.sel is None               # inner exit deselects, as before (unchanged behaviour)
    assert bus.sel is None


# ---- B25: SPI slave-select idle value (behaviour pinned; the fix is a comment) -----------------------------------

class FakeRegMap:
    """axi_quad_spi register map as the driver uses it: writes are logged; DTR_Empty and RX_Empty read 1."""
    def __init__(self, nss):
        object.__setattr__(self, 'log', [])
        object.__setattr__(self, 'ssr', (1 << nss) - 1)     # SPISSR reset value: all ones
        object.__setattr__(self, 'nss', nss)

    def __setattr__(self, name, v):
        v = int(v)
        self.log.append((name, v))
        if name == 'SRR' and v == 0xA:
            object.__setattr__(self, 'ssr', (1 << self.nss) - 1)
        if name == 'SPI_SSR':
            object.__setattr__(self, 'ssr', v)

    def __getattr__(self, name):
        rm = self

        class Fields:
            def __getattr__(self, f):
                return {'Selected_Slave': rm.ssr, 'DTR_Empty': 1, 'RX_Empty': 1}.get(f, 0)

            def __setattr__(self, f, v):
                rm.log.append((name + '.' + f, int(v)))
        return Fields()

    def ssr_writes(self):
        return [v for n, v in self.log if n == 'SPI_SSR']


def make_spi(lib, nss, bits):
    regs = FakeRegMap(nss)
    desc = {'type': 'xilinx.com:ip:axi_quad_spi:3.2', 'fullpath': 'x_spi',
            'parameters': {'C_NUM_TRANSFER_BITS': str(bits)}, '_regmap': regs}
    spi = lib.hw.spi(desc)
    spi.config(lsb="lsb")
    return spi, regs


def test_spi_select_idle_and_latch_pulse(lib):
    # attenuator bus: ss_o[0] is the PE43705 latch enable; idle low, pulsed high after each word
    spi, regs = make_spi(lib, 1, 16)
    assert regs.ssr_writes() == [0] and regs.ssr == 0
    lib.hw.AttenuatorPE43705(spi, ch=3, nch=1, le=[0])        # writes 31.75 dB at construction
    assert regs.ssr_writes() == [0, 1, 0]                     # rising edge of LE, back to idle
    # active-low bus (filters, expanders): the device class sets every select high before its first transfer
    spi, regs = make_spi(lib, 4, 8)
    lib.hw.GpioMCP23S08(spi, ch_en=4, dev_addr=0, iodir=0xf0)
    names = [n for n, _ in regs.log]
    first_dtr = names.index('SPI_DTR')
    assert (('SPI_SSR', 0xff) in regs.log[:first_dtr]) and regs.ssr == 0xff


# ---- B35: vendored ZCU208 clock helper ---------------------------------------------------------------------------

def rfdc_params(enabled):
    p = {}
    for typ in ('ADC', 'DAC'):
        for i in range(4):
            idx = i if typ == 'ADC' else 4 + i
            b = '%s%d_' % (typ, i)
            p[b + 'Enable'] = '1' if (typ, i) in enabled else '0'
            p[b + 'Refclk_Freq'] = '245.76'
            p[b + 'Clock_Source'] = str(idx)
            p[b + 'PLL_Enable'] = 'true'
            p[b + 'Fabric_Freq'] = '307.2'
            p[b + 'Multi_Tile_Sync'] = 'false'
            p[b + 'Clock_Dist'] = '0'
    return p


@pytest.mark.parametrize("enabled,adc_ref,dac_ref", [
    ({('DAC', 2)}, False, True),     # DAC PLL only (RF_CLKO_DAC from DAC tile 2)
    ({('ADC', 1)}, True, False),     # ADC PLL only (RF_CLKO_ADC from ADC tile 1)
    ({('ADC', 1), ('DAC', 2)}, True, True),
])
def test_zcu208_pll_reference_outputs(lib, monkeypatch, enabled, adc_ref, dac_ref):
    from qick.ipq_pynq_utils.ipq_pynq_utils import boards
    written = []
    monkeypatch.setattr(boards.ZCU208Board, '_write_registers', lambda spi, regs: written.append(spi))
    board = object.__new__(boards.ZCU208Board)
    board.lmk_srcfile = None
    board.spi_lmk, board.spi_dac, board.spi_adc = 'lmk', 'dac', 'adc'
    ol = types.SimpleNamespace(ip_dict={'usp_rf_data_converter_0': {'parameters': rfdc_params(enabled)}})
    lmx = "LMX2594_REF-245M76__OUT-9830M40_10172019_I.txt"
    board.configure(ol, lmxdac=lmx, lmxadc=lmx, download=False)
    assert board.clk104.RF_PLL_ADC_REF.enable == adc_ref
    assert board.clk104.RF_PLL_DAC_REF.enable == dac_ref
    assert written[-1] == 'lmk'


# ---- converter getters -------------------------------------------------------------------------------------------

class FakeDacBlock:
    def __init__(self):
        self.nqz = 1
        self.reads = 0
        self.writes = []

    @property
    def NyquistZone(self):
        self.reads += 1
        return self.nqz

    @NyquistZone.setter
    def NyquistZone(self, v):
        self.writes.append(v)
        self.nqz = v


def make_rfdc(lib):
    qq = lib.qq
    rf = object.__new__(qq.RFDC)
    rf.REGISTERS = {}
    rf._cfg = {'dacs': {'00': {'index': [0, 0]}}, 'adcs': {}, 'ip_type': qq.RFDC.XRFDC_GEN3, 'dac_power': 'VOP'}
    rf.logger = types.SimpleNamespace(info=lambda *a: None, debug=lambda *a: None)
    rf.settings_cache = {'dac': {'00': {}}, 'adc': {}}
    blk = FakeDacBlock()
    rf.dac_tiles = [types.SimpleNamespace(blocks=[blk])]
    rf.adc_tiles = []
    rf._instance = None
    curr = {'uA': 20000, 'reads': 0, 'vop': []}

    def get_curr(inst, t, b, ptr):
        curr['reads'] += 1
        ptr[0] = curr['uA']

    def set_vop(inst, t, b, ua):
        curr['vop'].append(ua)
        curr['uA'] = ua
    lib.xrfdc._lib.XRFdc_GetOutputCurr = get_curr
    lib.xrfdc._lib.XRFdc_SetDACVOP = set_vop
    return rf, blk, curr


def test_get_nyquist_reads_hardware(lib):
    rf, blk, _ = make_rfdc(lib)
    assert rf.get_nyquist('00') == 1
    blk.nqz = 2                                  # changed behind the library (another process, a direct call)
    assert rf.get_nyquist('00') == 2             # returned the stale cached 1 before the fix
    assert isinstance(rf.get_nyquist('00'), int)


def test_set_nyquist_keeps_the_cache(lib):
    rf, blk, _ = make_rfdc(lib)
    rf.set_nyquist('00', 2)                      # empty cache: one hardware read, then the write
    assert blk.reads == 1 and blk.writes == [2]
    for _ in range(5):                           # as at every program load: no xrfdc calls
        rf.set_nyquist('00', 2)
    assert blk.reads == 1 and blk.writes == [2]
    rf.set_nyquist('00', 1)
    assert blk.writes == [2, 1]
    rf.set_nyquist('00', 1, force=True)
    assert blk.writes == [2, 1, 1]


def test_get_dac_curr_reads_hardware(lib):
    rf, _, curr = make_rfdc(lib)
    assert rf.get_dac_curr('00') == pytest.approx(19.99375)
    curr['uA'] = 25000
    assert rf.get_dac_curr('00') == pytest.approx(24.98125)   # stale 19.99375 before the fix
    assert isinstance(rf.get_dac_curr('00'), float)


def test_set_dac_curr_keeps_the_cache(lib):
    rf, _, curr = make_rfdc(lib)
    got = rf.set_dac_curr('00', 25.0)
    assert curr['reads'] == 1 and len(curr['vop']) == 1 and got == pytest.approx(24.98125)
    rf.set_dac_curr('00', 24.98125)              # cached value equal: no read, no write
    assert curr['reads'] == 1 and len(curr['vop']) == 1
