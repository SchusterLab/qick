"""Mixer NCO word one step off: offline demonstration against a QICK library checkout.

Usage:  python demo.py /path/to/qick/checkout

What runs for real (from the checkout given):
  - qick.qick_asm.QickConfig.calc_mixer_freq(): rounds the mixer frequency, as declare_gen() does;
  - qick.qick.RFDC.set_nyquist() and RFDC.set_mixer_freq(): what the library hands the xrfdc driver.

What is stubbed:
  - the modules pynq, pynq.overlay, pynq.buffer, xrfdc, xrfclk, cffi and qick.board_utils are replaced by
    empty stand-ins (sys.modules), only so that qick.qick imports on a PC; xrfdc gets the few constants
    set_mixer_freq uses;
  - the RFDC object is built with object.__new__ (no overlay) and given a minimal config dict;
  - one DAC block object stands in for the xrfdc block. Its MixerSettings setter runs a model of the
    driver's word computation, XRFdc_SetMixerSettings in embeddedsw
    XilinxProcessorIPLib/drivers/rfdc/src/xrfdc_mixer.c, which, for a fine-mixer DAC block, does:
        SamplingRate = PLL_Settings.SampleRate (GHz, a double) * 1000
        if NCOFreq is outside [-SamplingRate/2, SamplingRate/2]: add/subtract SamplingRate until inside,
            then negate it if the converter is in an even Nyquist zone (and NCOFreq != 0)
        Freq (s64) = (NCOFreq * XRFDC_NCO_FREQ_MULTIPLIER) / SamplingRate      (multiplier = 2**48)
    The C conversion from double to s64 truncates toward zero; Python floats are IEEE binary64 and each
    operation rounds once, as on the board's aarch64 CPU. The driver model is the only re-implemented
    arithmetic here; nothing from the QICK library is re-implemented.

The sampling-rate double the driver holds is, by default, parsed from the HWH string (e.g. '6.88128' GHz);
the library's fs is f_ref*fs_mult/fs_div (245.76*28 = 6881.28 MHz). Both forms are tried.

"Intended word" = the word for the library's rounded frequency in exact (rational) arithmetic, after the
driver's own folding/negation rules. A word one step off makes the generator run fs/2**48 away from a
frequency-matched readout, i.e. a linear phase drift.
"""
import math
import random
import sys
import types
from fractions import Fraction

if len(sys.argv) != 2:
    sys.exit(__doc__)
sys.path.insert(0, sys.argv[1] + '/qick_lib')


def install_stubs():
    class DefaultIP:
        def __init__(self, description):
            pass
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
    xrfdc.EVENT_MIXER = 1
    xrfdc.MIXER_TYPE_FINE = 2
    xrfdc.MIXER_SCALE_AUTO, xrfdc.MIXER_SCALE_1P0, xrfdc.MIXER_SCALE_0P7 = 0, 1, 2
    xrfclk = types.ModuleType('xrfclk')
    cffi = types.ModuleType('cffi')
    cffi.FFI = None
    bu = types.ModuleType('qick.board_utils')
    bu.read_dac_avtt = bu.set_dac_avtt = None
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer), ('xrfdc', xrfdc),
                      ('xrfclk', xrfclk), ('cffi', cffi), ('qick.board_utils', bu)):
        sys.modules[name] = mod


install_stubs()
import qick                                   # noqa: E402
print("qick from:", qick.__file__)
assert qick.__file__.startswith(sys.argv[1].rstrip('/') + '/'), "imported the wrong qick"
import qick.qick as qq                        # noqa: E402
from qick.qick_asm import QickConfig          # noqa: E402

M48 = 2**48 - 1


# ---- stand-in for the driver (model of XRFdc_SetMixerSettings, see header) --------------------------------------

def driver_set_word(freq, sample_rate_ghz, nqz):
    sampling_rate = sample_rate_ghz * 1000
    nco = freq
    if nco < -(sampling_rate / 2.0) or nco > (sampling_rate / 2.0):
        while True:
            if nco < -(sampling_rate / 2.0):
                nco += sampling_rate
            if nco > (sampling_rate / 2.0):
                nco -= sampling_rate
            if not (nco < -(sampling_rate / 2.0) or nco > (sampling_rate / 2.0)):
                break
        if nqz == 2 and nco != 0:
            nco *= -1
    return math.trunc((nco * float(2**48)) / sampling_rate) & M48


def exact_word(f, fs, nqz):
    """Same steps in exact arithmetic, on the grid point nearest to f (f is already on the grid)."""
    k = round(Fraction(f) * 2**48 / Fraction(fs))
    if k < -2**47 or k > 2**47:
        k = (k + 2**47) % 2**48 - 2**47
        if nqz == 2 and k != 0:
            k = -k
    return k & M48


class FakeDacBlock:
    def __init__(self, sample_rate_ghz):
        self.sr = sample_rate_ghz
        self.nqz = 1
        self.freq = 0.0
        self.word = 0

    @property
    def MixerSettings(self):
        return {'MixerType': 2, 'MixerMode': 3, 'Freq': self.freq, 'FineMixerScale': 0,
                'EventSource': 0, 'PhaseOffset': 0, 'CoarseMixFreq': 0}

    @MixerSettings.setter
    def MixerSettings(self, d):
        self.freq = d['Freq']
        self.word = driver_set_word(d['Freq'], self.sr, self.nqz)

    @property
    def NyquistZone(self):
        return self.nqz

    @NyquistZone.setter
    def NyquistZone(self, v):
        self.nqz = v

    def UpdateEvent(self, e):
        pass

    def ResetNCOPhase(self):
        pass


def make_rfdc(fs, sample_rate_ghz):
    rf = object.__new__(qq.RFDC)
    rf.REGISTERS = {}
    rf._cfg = {'dacs': {'21': {'index': [2, 1], 'fs': fs, 'datapath': 1}}, 'adcs': {},
               'ip_type': qq.RFDC.XRFDC_GEN3, 'hs_adc': False}
    rf.logger = types.SimpleNamespace(info=lambda m: None, debug=lambda m: None, warning=print)
    rf.settings_cache = {'dac': {'21': {}}, 'adc': {}}
    blk = FakeDacBlock(sample_rate_ghz)
    rf.dac_tiles = [None, None, types.SimpleNamespace(blocks=[None, blk])]
    rf.adc_tiles = []
    return rf, blk


# ---- the run -----------------------------------------------------------------------------------------------------

# (f_ref MHz, fs_mult, HWH sampling-rate string in GHz)
RATES = [(245.76, 28, '6.88128'), (245.76, 10, '2.4576'), (245.76, 39, '9.58464')]
N = 2000
total_bad = 0
example = None
for fref, mult, hwh in RATES:
    fs = fref * mult                                     # as qick.py _read_freqs: f_ref*fs_mult/fs_div
    cfg = QickConfig({'sw_version': qick.get_version(), 'refclk_freq': fref,
                      'gens': [{'fs': fs, 'fs_mult': mult, 'fs_div': 1}],
                      'readouts': [{'fs_mult': 10, 'fdds_div': 1, 'b_dds': 32}]})
    rng = random.Random(1)
    pts = []
    for i in range(N):
        nqz = rng.choice([1, 2])
        # a frequency-matched generator (ro_ch=0) half of the time, as declare_gen(..., ro_ch=...) does
        mf = cfg.calc_mixer_freq(0, rng.uniform(-9000, 9000), nqz, 0 if i % 2 else None)
        pts.append((mf['setval'], nqz))
    for form, sr in (('HWH string', float(hwh)), ('= library fs', fs / 1000)):
        rf, blk = make_rfdc(fs, sr)
        bad = 0
        for setval, nqz in pts:
            rf.set_nyquist('21', nqz)
            rf.set_mixer_freq('21', setval)
            want = exact_word(setval, fs, nqz)
            if blk.word != want:
                bad += 1
                err = (blk.word - want + 2**47) % 2**48 - 2**47
                assert err in (-1, 1)
                if example is None:
                    example = (fs, form, setval, nqz, want, blk.word, err, blk.freq)
        total_bad += bad
        print("fs = %8.2f MHz, driver rate from %-13s: %4d of %d mixer words one step off (%.0f %%)"
              % (fs, form, bad, N, 100 * bad / N))

if example:
    fs, form, setval, nqz, want, got, err, fdrv = example
    step_hz = fs * 1e6 / 2**48
    print("\nexample: fs %.2f MHz (driver rate from %s), nqz %d, mixer setval %r MHz" % (fs, form, nqz, setval))
    print("  value handed to the driver: %r" % fdrv)
    print("  intended word %d, word written %d (error %+d step = %.3g Hz)" % (want, got, err, err * step_hz))
    print("  a readout frequency-matched to this generator drifts by %.2f degrees per minute"
          % (abs(err) * step_hz * 360 * 60))

print()
if total_bad:
    print("VERDICT: BUG - %d mixer words differ from the intended word by one step (driver truncation)" % total_bad)
    sys.exit(1)
print("VERDICT: OK - every mixer word written equals the intended word")
