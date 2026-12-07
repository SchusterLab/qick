"""Mixer NCO word (B38): feat/lib-mixer-freq-word and feat/lib-mixer-word-readback on the lab line, offline.

The RF data converter's fine mixer has a 48-bit frequency word. The library rounds the mixer frequency to a
multiple of fs/2**48; the xrfdc driver converts it to a word in double precision and truncates, and a value a
hair under the integer loses one step. `driver_set_word` below is a model of that arithmetic, line by line
against XRFdc_SetMixerSettings in embeddedsw XilinxProcessorIPLib/drivers/rfdc/src/xrfdc_mixer.c (master),
with the constants from xrfdc.h. The tests run the library's own calc_mixer_freq() and RFDC.set_mixer_freq()
against it, for the sampling rates of QICK firmwares and for sampling-rate doubles formed as the driver forms
them (from the HWH string, or from the PLL dividers) and perturbed by 1 to 4 ulp.

Python floats are IEEE binary64 and every operation below rounds once, as the C does on aarch64 (no extended
precision; no multiply-add in these expressions for the compiler to fuse).
"""
import math
import random
import sys
import types

import numpy as np
import pytest

import qick  # noqa: F401
from qick import get_version
from qick.helpers import nco_driver_freq, nco_driver_word, nco_word
from qick.qick_asm import QickConfig

M48 = 2**48 - 1


# ---- model of the driver -----------------------------------------------------------------------------------------

def driver_set_word(freq, sample_rate_ghz, nqz=1, bwdiv=1, cal_mode1=False):
    """The NCO word register (48 bits, unsigned) XRFdc_SetMixerSettings writes for MixerSettings.Freq = freq.

    sample_rate_ghz is PLL_Settings.SampleRate, a double in GHz (see sample_rate_* below for how it is formed).
    """
    # xrfdc_mixer.c:189  SamplingRate = ...PLL_Settings.SampleRate / BWDiv;   (DAC; BWDiv = XRFDC_HALF_BW_DIVISOR
    #                    = 2 in the half-bandwidth IMR datapath, XRFDC_FULL_BW_DIVISOR = 1 otherwise; ADC: line 184,
    #                    no division)
    sampling_rate = sample_rate_ghz / bwdiv
    # :204  SamplingRate *= XRFDC_MILLI;            XRFDC_MILLI = 1000U (xrfdc.h), converted to double
    sampling_rate *= 1000
    # :253  NCOFreq = MixerSettingsPtr->Freq;       a double, passed bit for bit by the pynq binding (cffi struct
    #                                               field set from a Python float)
    nco = freq
    # :254-277  Gen1/2 RF-ADC in calibration mode 1:  NCOFreq -= SamplingRate / 2.0;
    if cal_mode1:
        nco -= sampling_rate / 2.0
    # :281  if ((NCOFreq < -(SamplingRate / 2.0)) || (NCOFreq > (SamplingRate / 2.0))) {
    if nco < -(sampling_rate / 2.0) or nco > (sampling_rate / 2.0):
        # :282  XRFdc_GetNyquistZone(...)  (reads the converter; 1 odd, 2 even = XRFDC_EVEN_NYQUIST_ZONE)
        # :286-293  do { if (<) NCOFreq += SamplingRate; if (>) NCOFreq -= SamplingRate; } while (outside);
        while True:
            if nco < -(sampling_rate / 2.0):
                nco += sampling_rate
            if nco > (sampling_rate / 2.0):
                nco -= sampling_rate
            if not (nco < -(sampling_rate / 2.0) or nco > (sampling_rate / 2.0)):
                break
        # :295  if ((NyquistZone == XRFDC_EVEN_NYQUIST_ZONE) && (NCOFreq != 0)) NCOFreq *= -1;
        if nqz == 2 and nco != 0:
            nco *= -1
    # :301  Freq = ((NCOFreq * XRFDC_NCO_FREQ_MULTIPLIER) / SamplingRate);
    #       XRFDC_NCO_FREQ_MULTIPLIER = (0x1LLU << 48U), converted to double (exact); Freq is s64, and the
    #       conversion from double truncates toward zero (C11 6.3.1.4)
    word = math.trunc((nco * float(2**48)) / sampling_rate)
    # :302-306  three 16-bit writes: (u16)Freq, (Freq >> 16) & 0xFFFF, (Freq >> 32) & 0xFFFF
    return word & M48


def exact_word(k, nqz=1, cal_mode1=False):
    """The register the same steps give in exact arithmetic, for a frequency of exactly k * fs / 2**48."""
    if cal_mode1:
        k -= 2**47
    if k < -2**47 or k > 2**47:
        while k < -2**47 or k > 2**47:
            k += 2**48 if k < -2**47 else -2**48
        if nqz == 2 and k != 0:
            k = -k
    return k & M48


# ---- sampling rates ----------------------------------------------------------------------------------------------

# (reference clock MHz, feedback divider, HWH C_*_Sampling_Rate string): the library's fs is f_ref*fs_mult/fs_div
RATES = {
    6881.28: (245.76, 28, '6.88128'),
    9584.64: (245.76, 39, '9.58464'),
    4915.2: (245.76, 20, '4.9152'),
    2457.6: (245.76, 10, '2.4576'),
    3072.0: (204.8, 15, '3.072'),
    6144.0: (204.8, 30, '6.144'),
    9830.4: (491.52, 20, '9.8304'),
}


def lib_fs(rate):
    fref, mult, _ = RATES[rate]
    return fref * mult / 1                    # qick.py _read_freqs: f_ref*fs_mult/fs_div


def sample_rate_variants(rate):
    """PLL_Settings.SampleRate (GHz) as the driver may hold it."""
    fref, mult, s = RATES[rate]
    fs = lib_fs(rate)
    out = {
        # XRFdc_CfgInitialize -> XRFdc_UpdatePLLStruct (xrfdc.c): the config's SamplingRate, which the pynq
        # binding parses from the HWH string with float() (xrfdc/config.py)
        'hwh': float(s),
        # XRFdc_DynamicPLLConfig -> XRFdc_SetPLLConfig (xrfdc_clock.c): RefClkFreq /= RefClkDiv;
        # CalcSamplingRate = (FeedbackDiv * RefClkFreq) / OutputDiv; CalcSamplingRate /= XRFDC_MILLI
        'pll': ((2 * mult * (fref / 1)) / 2) / 1000,
    }
    for d in (-4, -3, -2, -1, 1, 2, 3, 4):
        x = fs
        for _ in range(abs(d)):
            x = np.nextafter(x, np.inf if d > 0 else -np.inf)
        out['%+d ulp' % d] = float(x) / 1000
    return out


def soccfg(rate):
    fref, mult, _ = RATES[rate]
    return QickConfig({'sw_version': get_version(), 'refclk_freq': fref,
                       'gens': [{'fs': lib_fs(rate), 'fs_mult': mult, 'fs_div': 1}],
                       'readouts': [{'fs_mult': 10, 'fdds_div': 1, 'b_dds': 32}]})


def sample(rate, n, seed):
    """(setval, nqz, intended register) for random mixer frequencies, through the library's calc_mixer_freq."""
    cfg = soccfg(rate)
    fs = lib_fs(rate)
    rng = random.Random(seed)
    out = []
    for i in range(n):
        nqz = rng.choice([1, 2])
        mf = cfg.calc_mixer_freq(0, rng.uniform(-9000, 9000), nqz, 0 if i % 2 else None)
        out.append((mf['setval'], nqz, exact_word(nco_word(mf['setval'], fs), nqz)))
    return out


# ---- the model itself --------------------------------------------------------------------------------------------

def test_model_on_exact_values():
    # fs = 4096 MHz: every k*fs/2**48 and every step below is exact in binary, so the model must give k exactly
    sr = 4.096
    step = 4096 / 2**48
    for k in (0, 1, -1, 2**46, -2**46, 2**47 - 1, -(2**47 - 1), 2**47):
        assert driver_set_word(k * step, sr) == k & M48
    # folded: 3/4 fs is -1/4 fs in zone 1, +1/4 fs (negated) in zone 2
    assert driver_set_word(3072.0, sr, nqz=1) == (-2**46) & M48
    assert driver_set_word(3072.0, sr, nqz=2) == 2**46
    # truncation toward zero, both signs
    assert driver_set_word(1.9 * step, sr) == 1
    assert driver_set_word(-1.9 * step, sr) == (-1) & M48
    # half-bandwidth IMR: the word is relative to fs/2
    assert driver_set_word(512.0, sr, bwdiv=2) == 2**46
    # calibration mode 1: fs/2 is subtracted first
    assert driver_set_word(2048.0, sr, cal_mode1=True) == 0
    assert driver_set_word(0.0, sr, cal_mode1=True) == 2**47


# ---- the bug and the fix -----------------------------------------------------------------------------------------

@pytest.mark.parametrize('rate', sorted(RATES))
def test_unfixed_value_loses_a_step(rate):
    """The value the library hands the driver without the fix: a substantial fraction get the wrong word."""
    pts = sample(rate, 1500, seed=int(rate))
    fracs = {}
    for name, sr in sample_rate_variants(rate).items():
        bad = sum(driver_set_word(setval, sr, nqz) != want for setval, nqz, want in pts)
        fracs[name] = bad / len(pts)
    if rate in (3072.0, 6144.0):
        # fs/2**48 is exact in binary here: no error when the driver's double equals the library's ...
        assert fracs['hwh'] == fracs['pll'] == 0
        # ... but a perturbed double still loses a step at about half the frequencies
        assert min(v for k, v in fracs.items() if 'ulp' in k) > 0.2
    else:
        assert min(fracs.values()) > 0.1, fracs
    # every error is one step
    sr = sample_rate_variants(rate)['hwh']
    for setval, nqz, want in pts:
        got = driver_set_word(setval, sr, nqz)
        assert ((got - want + 2**47) % 2**48 - 2**47) in (0, -1, 1)


@pytest.mark.parametrize('rate', sorted(RATES))
def test_fixed_value_hits_every_word(rate):
    fs = lib_fs(rate)
    pts = sample(rate, 3000, seed=int(rate) + 1)
    for name, sr in sample_rate_variants(rate).items():
        for setval, nqz, want in pts:
            v, n, ok = nco_driver_freq(setval, fs, nqz)
            assert ok
            assert n & M48 == want
            assert abs(v) < fs / 2                       # the driver will neither fold nor negate it
            assert driver_set_word(v, sr, nqz) == want, (name, setval, nqz)


def edge_words():
    words = [0, 1, -1, 2, -2, 2**46, -2**46]
    for c in (2**47, 2**48, 3 * 2**47, 2**49):         # around +-fs/2, +-fs, +-1.5 fs, +-2 fs
        for d in (-2, -1, 1, 2):
            words += [c + d, -(c + d)]
    words += [2**48, -2**48, 2**49, -2**49]             # +-fs, +-2 fs: word 0
    return words


@pytest.mark.parametrize('rate', sorted(RATES))
def test_edge_cases(rate):
    fs = lib_fs(rate)
    for name, sr in sample_rate_variants(rate).items():
        for k in edge_words():
            f = k * fs / 2**48
            for nqz in (1, 2):
                v, n, ok = nco_driver_freq(f, fs, nqz)
                assert ok
                assert driver_set_word(v, sr, nqz) == exact_word(k, nqz), (name, k, nqz)
    # exactly +-fs/2 (mod fs): the one word that cannot be guaranteed; flagged, and right when the doubles agree
    sr_equal = fs / 1000
    for k in (2**47, -2**47, 3 * 2**47, -3 * 2**47):
        f = k * fs / 2**48
        for nqz in (1, 2):
            v, n, ok = nco_driver_freq(f, fs, nqz)
            assert not ok and abs(n) == 2**47
            if sr_equal * 1000 == fs:
                assert driver_set_word(v, sr_equal, nqz) == exact_word(k, nqz)


@pytest.mark.parametrize('rate', [6881.28, 9584.64])
def test_half_bandwidth_imr_dac(rate):
    """XRFdc_SetMixerSettings divides the DAC rate by 2 in the half-bandwidth IMR datapath modes."""
    fs = lib_fs(rate) / 2                                # RFDC._nco_fs
    rng = random.Random(7)
    for name, sr in sample_rate_variants(rate).items():
        for _ in range(500):
            k = rng.randrange(-2**49, 2**49)
            nqz = rng.choice([1, 2])
            v, n, ok = nco_driver_freq(k * fs / 2**48, fs, nqz)
            if ok:
                assert driver_set_word(v, sr, nqz, bwdiv=2) == exact_word(k, nqz)


@pytest.mark.parametrize('rate', [4915.2, 3072.0, 2457.6])
def test_adc_calibration_mode1(rate):
    """Gen1/2 RF-ADC in calibration mode 1: the driver subtracts fs/2 first. Including f = 0 (word -2**47)."""
    fs = lib_fs(rate)
    rng = random.Random(8)
    ks = edge_words() + [rng.randrange(-2**49, 2**49) for _ in range(800)]
    for name, sr in sample_rate_variants(rate).items():
        for k in ks:
            for nqz in (1, 2):
                v, n, ok = nco_driver_freq(k * fs / 2**48, fs, nqz, cal_mode1=True)
                if ok:
                    assert driver_set_word(v, sr, nqz, cal_mode1=True) == exact_word(k, nqz, cal_mode1=True), (name, k)
        v, n, ok = nco_driver_freq(0.0, fs, 1, cal_mode1=True)
        assert ok and driver_set_word(v, sr, 1, cal_mode1=True) == 2**47


def test_calc_mixer_freq_is_not_offset():
    """'rounded' (used for readout frequency matching) and 'setval' stay on the grid; only the driver value moves."""
    cfg = soccfg(6881.28)
    fs = lib_fs(6881.28)
    step = cfg.calc_fstep([cfg._get_mixer_cfg(cfg['gens'][0]), cfg['readouts'][0]])
    for f in (5123.456789, -2000.5, 7000.25):
        for nqz in (1, 2):
            mf = cfg.calc_mixer_freq(0, f, nqz, 0)
            assert mf['rounded'] / step == pytest.approx(round(mf['rounded'] / step), abs=1e-6)
            assert abs(mf['setval']) == abs(mf['rounded'])
            v, n, ok = nco_driver_freq(mf['setval'], fs, nqz)
            assert v != mf['setval']


# ---- through RFDC.set_mixer_freq, with stand-ins for pynq and xrfdc ---------------------------------------------

STUBBED = ('qick', 'pynq', 'xrfdc', 'xrfclk', 'cffi')


@pytest.fixture
def qq():
    saved = {n: m for n, m in sys.modules.items() if n.startswith(STUBBED)}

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
    for name in [n for n in sys.modules if n.startswith(('qick.',) + STUBBED[1:])]:
        del sys.modules[name]
    for name, mod in (('pynq', pynq), ('pynq.overlay', overlay), ('pynq.buffer', buffer), ('xrfdc', xrfdc),
                      ('xrfclk', xrfclk), ('cffi', cffi), ('qick.board_utils', bu)):
        sys.modules[name] = mod
    import qick.qick as qq
    yield qq
    for name in [n for n in sys.modules if n.startswith(STUBBED)]:
        del sys.modules[name]
    sys.modules.update(saved)
    import qick as _q
    for n, m in saved.items():
        if n.startswith('qick.') and n.count('.') == 1:
            setattr(_q, n.split('.')[1], m)


class FakeMixerBlock:
    """A DAC block whose MixerSettings setter runs the driver model and keeps the NCO word registers."""
    def __init__(self, sample_rate_ghz, regs, base, nqz=1):
        self.sr = sample_rate_ghz
        self.regs = regs
        self.base = base
        self.nqz = nqz
        self.freq = 0.0                       # the driver's per-process copy of the last request
        self.sets = []

    @property
    def MixerSettings(self):
        return {'MixerType': 2, 'MixerMode': 3, 'Freq': self.freq, 'FineMixerScale': 0,
                'EventSource': 0, 'PhaseOffset': 0, 'CoarseMixFreq': 0}

    @MixerSettings.setter
    def MixerSettings(self, d):
        self.sets.append(d['Freq'])
        self.freq = d['Freq']
        self.write_word(driver_set_word(d['Freq'], self.sr, self.nqz))

    def write_word(self, w):
        for off, sh in ((0x094, 32), (0x098, 16), (0x09C, 0)):
            self.regs[self.base + off] = (w >> sh) & 0xffff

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


def make_rfdc(qq, rate, sr):
    rf = object.__new__(qq.RFDC)
    rf.REGISTERS = {}
    rf._cfg = {'dacs': {'21': {'index': [2, 1], 'fs': lib_fs(rate), 'datapath': 1}}, 'adcs': {},
               'ip_type': qq.RFDC.XRFDC_GEN3, 'hs_adc': False}
    logs = []
    rf.logger = types.SimpleNamespace(info=lambda m: logs.append(m), debug=lambda m: None,
                                      warning=lambda m: logs.append(m))
    rf.settings_cache = {'dac': {'21': {}}, 'adc': {}}
    regs = {}
    blk = FakeMixerBlock(sr, regs, 0x6000 + 0x4000 * 2 + 0x400 * 1)
    rf.dac_tiles = [None, None, types.SimpleNamespace(blocks=[None, blk])]
    rf.adc_tiles = []
    rf.mmio = types.SimpleNamespace(read=lambda a: regs.get(a, 0))
    return rf, blk, logs


@pytest.mark.parametrize('rate', [6881.28, 2457.6])
def test_rfdc_set_mixer_freq(qq, rate):
    fs = lib_fs(rate)
    pts = sample(rate, 300, seed=11)
    for name, sr in sample_rate_variants(rate).items():
        rf, blk, logs = make_rfdc(qq, rate, sr)
        for setval, nqz, want in pts:
            rf.set_nyquist('21', nqz)
            rf.set_mixer_freq('21', setval)
            assert rf.get_mixer_word('21') & M48 == want, (name, setval, nqz)
            # what the library reports is the frequency it was given, not the value handed to the driver
            assert rf.get_mixer_freq('21') == setval
            assert rf.check_mixer_word('21')['error_steps'] == 0
        # the cache still skips a repeated request (no driver call), keyed on the intended frequency
        n = len(blk.sets)
        rf.set_mixer_freq('21', pts[-1][0])
        assert len(blk.sets) == n
        # the log shows the intended frequency
        assert any(m.endswith('setting mixer_freq %f, mixer_scale auto' % pts[-1][0]) for m in logs)


def test_check_mixer_word_sees_the_unfixed_word(qq):
    """check_mixer_word reports the one-step error the unfixed library leaves."""
    rate = 6881.28
    sr = sample_rate_variants(rate)['hwh']
    rf, blk, _ = make_rfdc(qq, rate, sr)
    found = 0
    for setval, nqz, want in sample(rate, 200, seed=12):
        rf.set_nyquist('21', nqz)
        rf.set_mixer_freq('21', setval)
        blk.write_word(driver_set_word(setval, sr, nqz))      # what the driver wrote before the fix
        r = rf.check_mixer_word('21')
        assert r['error_steps'] in (0, -1, 1)
        assert r['error_steps'] == (r['word'] - want + 2**47) % 2**48 - 2**47
        if r['error_steps']:
            found += 1
            assert abs(r['error_hz']) == pytest.approx(lib_fs(rate) * 1e6 / 2**48)
    assert found > 20


def test_nco_driver_word_matches_helpers_exact_word():
    fs = 6881.28
    for k in edge_words():
        for nqz in (1, 2):
            assert nco_driver_word(k * fs / 2**48, fs, nqz) & M48 == exact_word(k, nqz)


# ---- lab: the DAC settings report ---------------------------------------------------------------------------------

def test_dac_settings_report_shows_intended_frequency(qq):
    rate = 6881.28
    sr = sample_rate_variants(rate)['hwh']
    rf, blk, _ = make_rfdc(qq, rate, sr)
    rf._cfg['dac_power'] = 'VOP'
    for name, v in (('DecoderMode', 1), ('InvSincFIR', 0), ('DataPathMode', 1), ('InterpolationFactor', 1),
                    ('IMRPassMode', 0), ('OutputCurr', 20000), ('QMCSettings', {})):
        setattr(blk, name, v)
    for setval, nqz, want in sample(rate, 50, seed=13):
        rf.set_nyquist('21', nqz)
        rf.set_mixer_freq('21', setval)
        s = rf.get_dac_settings('21')
        assert s['mixer_freq'] == setval                      # the intended frequency
        assert s['MixerSettings']['Freq'] != setval           # the driver's copy is the value it was handed
        assert 'half a step' in s['mixer_driver_freq_note']
        assert s['mixer_word']['error_steps'] == 0
        assert s['mixer_word']['word'] & M48 == want
