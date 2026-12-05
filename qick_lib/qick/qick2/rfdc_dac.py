"""RF-DAC run-time settings that can matter for small signals and zero crossings, read and set
through PYNQ's xrfdc (the RFDC object of a QickSoc / Qick2Soc: ``soc.rf``).

What each setting is (AMD PG269 "Zynq UltraScale+ RFSoC RF Data Converter", DS926 data sheet,
the embeddedsw rfdc driver; see slab/notes/qick2-dac-floor.md for the sources):

- DecoderMode: 1 maximum SNR (the plain decoder), 2 maximum linearity (the randomized decoder:
  which current cells are switched is randomized). The driver writes the decoder control and
  decoder clock registers; no restriction on Nyquist zone or rate. DS926's mode table (ZU4xDR,
  20 mA, typical) gives the high-linearity mode about 6 dB worse NSD and better HD2/HD3/IM3/SFDR
  (that table names the modes "low noise" and "high linearity"; that these are the decoder
  modes is our reading, not stated). The IP's default C_DAC_Decoder_Mode is 0 (meaning not
  verified; probably max SNR).
- NyquistZone: 1 NRZ, 2 mix-mode (MIX_MODE bit; more output in the second zone).
- InvSincFIR: 0 off, 1 first-zone filter (gain up to ~2.4 dB: back the input off), 2 the
  mix-mode filter (Gen 3).
- OutputCurr (read only, uA) and SetDACVOP(uA) (Gen 3 VOP, DAC_AVTT 3.0 V); 20/32 mA
  compatibility mode excludes VOP (DACCompMode).
- MixerSettings, InterpolationFactor, DataPathMode (1 full-Nyquist DUC, 2 IMR low-pass,
  3 IMR high-pass, 4 DUC bypass), IMRPassMode: the RF-DAC's own digital datapath.
There is no DAC-side dither or calibration in the RFDC (the ADC has both).
"""

DECODER = {"snr": 1, "linearity": 2}
SETTINGS = ("DecoderMode", "NyquistZone", "InvSincFIR", "OutputCurr", "InterpolationFactor", "DataPathMode",
            "IMRPassMode", "DACCompMode", "MixerSettings", "QMCSettings", "BlockStatus")


def block(rf, dac):
    """The xrfdc DAC block for a two-digit DAC name, e.g. "00" (tile, block)."""
    t, b = int(str(dac)[0]), int(str(dac)[1])
    return rf.dac_tiles[t].blocks[b]


def read(rf, dac):
    """Every setting above that the driver gives for this block ({name: value or 'error: ...'})."""
    blk = block(rf, dac)
    out = {}
    for k in SETTINGS:
        try:
            v = getattr(blk, k)
            out[k] = dict(v) if isinstance(v, dict) else v
        except Exception as e:          # not on this silicon / driver version
            out[k] = "error: %s" % type(e).__name__
    return out


def set_decoder(rf, dac, mode):
    """mode: "snr" (1) or "linearity" (2). Returns the mode read back."""
    m = DECODER[mode] if isinstance(mode, str) else int(mode)
    if m not in (1, 2):
        raise ValueError("decoder mode %r: snr (1) or linearity (2)" % (mode,))
    blk = block(rf, dac)
    blk.DecoderMode = m
    got = blk.DecoderMode
    if got != m:
        raise RuntimeError("DAC %s decoder mode read back %r after writing %r" % (dac, got, m))
    return got


def set_invsinc(rf, dac, mode):
    blk = block(rf, dac)
    blk.InvSincFIR = int(mode)
    return blk.InvSincFIR


class FakeBlock:
    """Stands in for an xrfdc DAC block in dry runs."""

    def __init__(self):
        self.DecoderMode, self.NyquistZone, self.InvSincFIR, self.OutputCurr = 1, 1, 0, 20000
        self.InterpolationFactor, self.DataPathMode, self.IMRPassMode, self.DACCompMode = 1, 4, 0, 0
        self.MixerSettings = dict(MixerType=3, MixerMode=0, Freq=0.0)
        self.QMCSettings, self.BlockStatus = {}, {}


class FakeRF:
    def __init__(self):
        self.dac_tiles = [type("T", (), {"blocks": [FakeBlock() for _ in range(4)]})() for _ in range(4)]
