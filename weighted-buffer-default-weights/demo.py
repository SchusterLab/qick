"""With no weights declared, a weighted readout buffer multiplies the signal by -0.5j, not by a positive real.

Usage: python demo.py /path/to/qick/checkout

Runs offline. What is real upstream code and what is not:
  - real: AveragerProgramV2 compiled with the checkout's library against
    firmware/testbench/qick_testbench/soccfg.json, edited in memory to say that readout 0 has a
    weighted buffer (has_weights=True, wgt_maxlen=1024), as in the tProc v2 RFSoC4x2 standard design;
    QickProgram.load_envelopes() choosing the default weights; the real
    AxisWeightedBuffer.load_weights() packing them into the 32-bit words the DMA sends.
  - stubbed: pynq, xrfclk, xrfdc, cffi and qick.board_utils are replaced by empty modules so the
    drivers import on a PC; the AxisWeightedBuffer instance has no MMIO/DMA (its DMA is a stand-in
    that keeps the words it is given).
  - modelled (transcribed, not run): the arithmetic of axis_weighted_buffer/src/matched_filter.vhd
    lines 250-274 (halves of the data and weight words, four products, bits 31..16 kept) and the
    I/Q order of the accumulator after it (avg.sv lines 118-119: I is the lower half).

It prints the complex factor the buffer applies to a sample for the default weights and for
[0, 32766], and checks whether declare_readout's docstring describes it.
"""
import sys, os, types, json, logging
import numpy as np


def stub_board_modules():
    class _Any:
        def __init__(self, *a, **k): pass
    def mod(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        m.__getattr__ = lambda attr: type(attr, (_Any,), {})
        sys.modules[name] = m
    mod('pynq'); mod('pynq.overlay', DefaultIP=_Any, Overlay=_Any)
    mod('pynq.buffer', allocate=lambda shape, dtype: np.zeros(shape, dtype=dtype))
    mod('pynq.lib'); mod('xrfclk'); mod('xrfdc'); mod('cffi')
    mod('qick.board_utils', read_dac_avtt=None, set_dac_avtt=None)

stub_board_modules()
sys.path.insert(0, os.path.join(sys.argv[1], 'qick_lib'))
import qick
from qick import QickConfig
from qick.asm_v2 import AveragerProgramV2
from qick.drivers.readout import AxisWeightedBuffer

print("qick library:", os.path.dirname(qick.__file__), "version", qick.__version__)
logging.getLogger('qick').setLevel(logging.ERROR)

cfg = json.load(open(os.path.join(sys.argv[1], 'firmware', 'testbench', 'qick_testbench', 'soccfg.json')))
cfg['readouts'][0]['has_weights'] = True
cfg['readouts'][0]['wgt_maxlen'] = 1024
soccfg = QickConfig(cfg)


class Read(AveragerProgramV2):
    def _initialize(self, c):
        self.declare_readout(ch=0, length=0.05, weights=c.get('weights'))
        self.add_readoutconfig(ch=0, name="rc", freq=100)
    def _body(self, c):
        self.send_readoutconfig(ch=0, name="rc", t=0)
        self.trigger(ros=[0], t=0.5)


class FakeDma:
    def __init__(self):
        self.words = None
    @property
    def sendchannel(self):
        return self
    def transfer(self, buf, nbytes):
        self.words = np.array(buf[:nbytes//4], dtype=np.int32)
    def wait(self):
        pass


class FakeSoc:
    """Only what load_envelopes() touches; load_weights goes through the real AxisWeightedBuffer code."""
    def __init__(self):
        buf = object.__new__(AxisWeightedBuffer)
        buf._cfg = {'wgt_maxlen': 1024}
        buf.wgt_buff = np.zeros(1024, dtype=np.int32)
        buf.switch_wgt = None
        buf.dma_wgt = FakeDma()
        buf._start_transfer = lambda sel: None
        buf._stop_transfer = lambda: None
        self.buf = buf
    def load_envelope(self, *a, **k):
        pass
    def load_weights(self, ch, data, addr=0):
        self.buf.load_weights(data, addr)


def halves(word):
    w = int(np.uint32(word))
    hi, lo = (w >> 16) & 0xffff, w & 0xffff
    return (hi - 0x10000 if hi & 0x8000 else hi), (lo - 0x10000 if lo & 0x8000 else lo)


def matched_filter(din_word, wgt_word):
    """matched_filter.vhd 250-274, bit for bit for 16-bit halves (B = 16)."""
    din_ii, din_qq = halves(din_word)        # din_reg(...)(2B-1 downto B), (B-1 downto 0)
    env_ii, env_qq = halves(wgt_word)        # envelope_iq_r(2B-1 downto B), (B-1 downto 0)
    ac, bd, ad, bc = din_ii*env_ii, din_qq*env_qq, din_ii*env_qq, din_qq*env_ii
    filt_ii, filt_qq = ac - bd, ad + bc      # 32-bit results
    q_ii, q_qq = filt_ii >> 16, filt_qq >> 16  # filt(2B-1 downto B): floor division by 2**16
    return (q_ii & 0xffff) << 16 | (q_qq & 0xffff)  # dout_o(2B-1 downto B) <= ii, (B-1 downto 0) <= qq


def factor(wgt_word, amp=10000):
    """Complex factor applied to a sample x = I + jQ, with I in the lower half as avg.sv reads it."""
    out = []
    for I, Q in [(amp, 0), (0, amp)]:
        din = (Q & 0xffff) << 16 | (I & 0xffff)
        hi, lo = halves(matched_filter(din, wgt_word))
        out.append(complex(lo, hi)/complex(I, Q))
    return np.round(np.mean(out), 3)


soc = FakeSoc()
Read(soccfg, reps=1, final_delay=1.0, cfg={}).load_envelopes(soc)
w_default = soc.buf.dma_wgt.words[0]
f_default = factor(w_default)
print("default weights (no weights declared): first word sent 0x%08x -> factor %s (|%.3f|, %.1f deg)"
      % (np.uint32(w_default), f_default, abs(f_default), np.degrees(np.angle(f_default))))

n = Read(soccfg, reps=1, final_delay=1.0, cfg={}).ro_chs[0]['length']
alt = np.zeros((n, 2), dtype=np.int16); alt[:, 1] = 2**15 - 2
soc2 = FakeSoc()
Read(soccfg, reps=1, final_delay=1.0, cfg={'weights': alt}).load_envelopes(soc2)
f_alt = factor(soc2.buf.dma_wgt.words[0])
print("weights [0, 32766]: factor %s (|%.3f|, %.1f deg)" % (f_alt, abs(f_alt), np.degrees(np.angle(f_alt))))

doc = qick.qick_asm.AbsQickProgram.declare_readout.__doc__
says_real = "maximum positive real value" in doc
print("declare_readout docstring says the default is the maximum positive real value:", says_real)
if abs(f_default - (-0.5j)) < 0.01 and says_real:
    print("VERDICT: BUG - default weights rotate by -90 degrees and halve the signal; the docstring says positive real")
elif abs(f_default - (-0.5j)) < 0.01:
    print("VERDICT: OK (documented) - default weights still give -0.5j, and the docstring now says so")
else:
    print("VERDICT: default weights give %s" % f_default)
