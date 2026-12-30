"""
Support functions.
"""
from typing import Union, List
import numpy as np
import json
import base64
from collections import OrderedDict

def to_int(val, scale, quantize=1, parname=None, trunc=False):
    """Convert a parameter value from user units to ASM units.
    Normally this means converting from float to int.
    For the v2 tProcessor this can also convert QickParam to QickRawParam.
    To avoid overflow, values are rounded towards zero using np.trunc().

    Parameters
    ----------
    val : float or QickParam
        parameter value or sweep range
    scale : float
        conversion factor
    quantize : int
        rounding step for ASM value
    parname : str
        parameter type - only for sweeps
    trunc : bool
        round towards zero using np.trunc(), instead of to closest integer using np.round()

    Returns
    -------
    int or QickRawParam
        ASM value
    """
    if hasattr(val, 'to_int'):
        return val.to_int(scale, quantize=quantize, parname=parname, trunc=trunc)
    else:
        if trunc:
            return int(quantize * np.trunc(val*scale/quantize))
        else:
            return int(quantize * np.round(val*scale/quantize))

def check_bytes(val, length, signed=True):
    """Test if an int will fit in the specified number of bytes.

    Parameters
    ----------
    val : int
        value to test
    length : int
        number of bytes
    signed : bool
        use signed int

    Returns
    -------
    bool
        True if value will fit, False otherwise
    """
    try:
        int(val).to_bytes(length=length, byteorder='little', signed=signed)
        return True
    except OverflowError:
        return False

def cosine(length=100, maxv=30000):
    """
    Create a numpy array containing a cosine shaped envelope function
    
    :param length: Length of array
    :type length: int
    :param maxv: Maximum amplitude of cosine flattop function
    :type maxv: float
    :return: Numpy array containing a cosine flattop function
    :rtype: numpy.ndarray
    """
    x = np.linspace(0,2*np.pi,length)
    y = maxv*(1-np.cos(x))/2
    return y


def gauss(mu=0, si=25, length=100, maxv=30000):
    """
    Create a numpy array containing a Gaussian function

    :param mu: Mu (peak offset) of Gaussian
    :type mu: float
    :param sigma: Sigma (standard deviation) of Gaussian
    :type sigma: float
    :param length: Length of array
    :type length: int
    :param maxv: Maximum amplitude of Gaussian
    :type maxv: float
    :return: Numpy array containing a Gaussian function
    :rtype: numpy.ndarray
    """
    x = np.arange(0, length)
    y = maxv * np.exp(-(x-mu)**2/(2*si**2))
    return y

def DRAG(mu, si, length, maxv, delta, alpha, det):
    """
    Create I and Q arrays for a DRAG pulse.
    Based on QubiC and Qiskit-Pulse implementations.
    Follows the definition in https://doi.org/10.1103/PhysRevLett.116.020501.

    :param mu: Mu (peak offset) of Gaussian
    :type mu: float
    :param si: Sigma (standard deviation) of Gaussian
    :type si: float
    :param length: Length of array
    :type length: int
    :param maxv: Maximum amplitude of Gaussian
    :type maxv: float
    :param delta: anharmonicity of the qubit (units of 1/sample time)
    :type delta: float
    :param alpha: alpha parameter of DRAG (order-1 scale factor)
    :type alpha: float
    :param det: constant detuning (units of 1/sample time)
    :type det: float
    :return: Numpy array with I and Q components of the DRAG pulse
    :rtype: numpy.ndarray, numpy.ndarray
    """
    x = np.arange(0, length)
    gaus = maxv * np.exp(-(x-mu)**2/(2*si**2))
    # derivative of the gaussian
    dgaus = -(x-mu)/(si**2)*gaus

    ipulse = gaus
    qpulse = -1 * alpha * dgaus / (2 * np.pi * (delta-det))

    # mix the pulse with the detuning
    idet = np.cos(2 * np.pi * det * x)
    qdet = np.sin(2 * np.pi * det * x)
    idata = ipulse*idet - qpulse*qdet
    qdata = qpulse*idet + ipulse*qdet
    return idata, qdata

def triang(length=100, maxv=30000):
    """
    Create a numpy array containing a triangle function

    :param length: Length of array
    :type length: int
    :param maxv: Maximum amplitude of triangle function
    :type maxv: float
    :return: Numpy array containing a triangle function
    :rtype: numpy.ndarray
    """
    y = np.zeros(length)

    # if length is even, there are length//2 samples in the ramp
    # if length is odd, there are length//2 + 1 samples in the ramp
    halflength = (length + 1) // 2

    y1 = np.linspace(0, maxv, halflength)
    y[:halflength] = y1
    y[length//2:length] = np.flip(y1)
    return y

class NpEncoder(json.JSONEncoder):
    """
    JSON encoder with support for numpy objects and custom classes with to_dict methods.
    Taken from https://stackoverflow.com/questions/50916422/python-typeerror-object-of-type-int64-is-not-json-serializable
    """
    def default(self, obj):
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            # base64 is considerably more compact and faster to pack/unpack
            # return obj.tolist()
            return (base64.b64encode(obj.tobytes()).decode(), obj.shape, obj.dtype.str)
        if hasattr(obj, "to_dict"):
            return obj.to_dict()
        return super().default(obj)

def decode_array(json_array):
    """
    Convert a base64-encoded array back into numpy.
    An array that is already a numpy array (a program dictionary that came through
    the board server, which carries arrays as raw bytes) is returned as it is.
    """
    if isinstance(json_array, np.ndarray):
        return json_array
    data, shape, dtype = json_array
    return np.frombuffer(base64.b64decode(data), dtype=np.dtype(dtype)).reshape(shape)

def progs2json(proglist):
    """Dump QICK programs to a JSON string.

    Parameters
    ----------
    proglist : list of dict
        A list of program dictionaries to dump.

    Returns
    -------
    str
        A JSON string.
    """
    return json.dumps(proglist, cls=NpEncoder)

def json2progs(s):
    """Read QICK programs from JSON.

    Parameters
    ----------
    s : file-like object or str
        A JSON file or JSON string.

    Returns
    -------
    list of dict
        A list of program dictionaries.
    """
    if hasattr(s, 'read'):
        # input is file-like, we should use json.load()
        # be sure to read dicts back in order (only matters for Python <3.7)
        proglist = json.load(s, object_pairs_hook=OrderedDict)
    else:
        # input is string or bytes
        # be sure to read dicts back in order (only matters for Python <3.7)
        proglist = json.loads(s, object_pairs_hook=OrderedDict)

    return proglist

def ch2list(ch: Union[List[int], int]) -> List[int]:
    """
    convert a channel number or a list of ch numbers to list of integers

    :param ch: channel number or list of channel numbers
    :return: list of channel number(s)
    """
    if ch is None:
        return []
    try:
        ch_list = [int(ch)]
    except TypeError:
        ch_list = ch
    return ch_list

def check_keys(keys, required, optional):
    """Check whether the keys defined for a pulse are supported and sufficient for this generator and pulse type.
    Raise an exception if there is a problem.

    Parameters
    ----------
    params : set-like
        Parameter keys defined for this pulse
    required : list
        Required keys (these must be present)
    optional : list
        Optional keys (these are not required, but may be present)
    """
    required = set(required)
    allowed = required | set(optional)
    defined = set(keys)
    if required - defined:
        raise RuntimeError("missing required pulse parameter(s)", required - defined)
    if defined - allowed:
        raise RuntimeError("unsupported pulse parameter(s)", defined - allowed)

def nqz(f, fs):
    """Compute the Nyquist zone of a given frequency.
    """
    return int(f/(fs/2) + 1)

def folded_freq(f, fs):
    """Compute the zone-1 Nyquist image of a given frequency.
    """
    f_nqz = nqz(f, fs)
    if f_nqz%2 == 0:
        f_folded = -f
    else:
        f_folded = f
    f_folded %= (fs/2)
    return f_folded

def nyquist_image(f, fs, nqz):
    """Compute the Nyquist image of a given frequency in the specified zone.
    """
    f_folded = folded_freq(f, fs)
    return -f_folded*((-1)**nqz) + fs*(nqz//2)

def nco_word(f, fs):
    """The RF data converter NCO frequency word nearest to a frequency.

    The fine mixer's NCO has a 48-bit frequency word; one step is fs/2**48.

    Parameters
    ----------
    f : float
        frequency (MHz)
    fs : float
        sampling rate the NCO runs at (MHz)

    Returns
    -------
    int
        round(f * 2**48 / fs), not folded into the first Nyquist zone
    """
    return int(round(float(f) * 2**48 / fs))

def nco_driver_word(f, fs, nqz=1, cal_mode1=False):
    """The NCO word the xrfdc driver means to set for a frequency, computed in exact arithmetic.

    XRFdc_SetMixerSettings (xrfdc_mixer.c) subtracts fs/2 for a Gen1/2 RF-ADC in calibration mode 1,
    folds the frequency into [-fs/2, fs/2] by adding or subtracting fs, negates it if it was folded and
    the converter is in an even Nyquist zone, and converts it to a word. This does the same on the
    integer word nearest to f.

    Parameters
    ----------
    f : float
        frequency (MHz), as given to the driver
    fs : float
        sampling rate the NCO runs at (MHz)
    nqz : int
        the converter's Nyquist zone (1 or 2); used only if the frequency is folded
    cal_mode1 : bool
        Gen 1/2 RF-ADC in calibration mode 1

    Returns
    -------
    int
        the word, signed, in [-2**47, 2**47]
    """
    k = nco_word(f, fs)
    if cal_mode1:
        k -= 2**47
    if k < -2**47 or k > 2**47:
        k = (k + 2**47) % 2**48 - 2**47
        if nqz == 2 and k != 0:
            k = -k
    return k

def nco_folds(f, fs, cal_mode1=False):
    """Whether the xrfdc driver folds this frequency, which is when it reads the Nyquist zone."""
    k = nco_word(f, fs) - (2**47 if cal_mode1 else 0)
    return k < -2**47 or k > 2**47

def nco_driver_freq(f, fs, nqz=1, cal_mode1=False):
    """The frequency to give the xrfdc driver so that it programs the NCO word it means to set for f.

    The driver computes the word as (s64)((Freq * 2**48) / fs) in double precision, after folding
    (see nco_driver_word); the cast truncates towards zero. A frequency that is an exact multiple of
    fs/2**48 reaches the cast a hair above or below the integer, and a hair below loses one step.
    This function returns a frequency inside the first Nyquist band, so the driver neither folds nor
    negates it, half a step beyond the intended word on the side away from zero, so the truncation
    lands on the intended word for any sampling-rate double within a small fraction of a step of fs.
    (Half a step outside the band would not do: at a few times fs it is only a few ulp, and each
    fold adds a rounding.)

    One word cannot be made safe this way: +-2**47 (+-fs/2, the edge of the band), which only a value
    equal to the driver's own fs/2 bit for bit gives. There the library's fs/2 is returned and the
    result is flagged as not guaranteed. For a Gen1/2 RF-ADC in calibration mode 1 that word is safe
    (0 gives exactly -fs/2 after the driver's own subtraction).

    Parameters
    ----------
    f : float
        frequency (MHz), as it would otherwise be given to the driver
    fs : float
        sampling rate the NCO runs at (MHz): the converter's sampling rate, halved for a DAC in
        a half-bandwidth IMR datapath mode
    nqz : int
        the converter's Nyquist zone (1 or 2); matters only if nco_folds(f, fs, cal_mode1)
    cal_mode1 : bool
        Gen 1/2 RF-ADC in calibration mode 1: the driver first subtracts fs/2

    Returns
    -------
    float
        frequency to give the driver (MHz)
    int
        the intended word, nco_driver_word(f, fs, nqz, cal_mode1)
    bool
        False if the word is at the band edge and the result is not guaranteed
    """
    n = nco_driver_word(f, fs, nqz, cal_mode1)
    if abs(n) == 2**47:
        if cal_mode1:
            return 0.0, n, True
        return n * fs / 2**48, n, False
    x = n + 0.5*((n > 0) - (n < 0))
    if cal_mode1:
        x += 2**47
    return x * fs / 2**48, n, True

class ADCInterruptError(Exception):
    pass

# Lab firmware (qick_processor with a FIFO_GUARD parameter): sticky flags in tProc v2
# AXI register 9, set when a push into a full dispatcher queue was lost and cleared
# when the core is reset or started. Bits 3:0 of that register always read 9.
TPROC_QUEUE_FLAG_BITS = {8: 'trigger', 9: 'data', 10: 'wave'}

def tproc_queue_overflows(reg):
    """Names of the dispatcher queue types whose lost-push flag is set in the
    value of tProc v2 register 9 (lab firmware); empty if none."""
    return [name for bit, name in sorted(TPROC_QUEUE_FLAG_BITS.items()) if (int(reg) >> bit) & 1]

# Lab firmware with the qick_processor parameter LATE_FLAG (revision 30 on lab/tproc-late-flag, 31 here): sticky
# late-dispatch flags in the same register, set when a timed instruction left its
# queue later than its scheduled time (dispatch is on time when its output changes
# at time_abs = scheduled time + 4 t_clk). Bits 23:16 hold the first late dispatch:
# bit 23 valid, bits 22:21 queue type (0 trigger, 1 data, 2 wave), bits 20:16 port.
TPROC_LATE_FLAG_BITS = {11: 'trigger', 12: 'data', 13: 'wave'}
TPROC_QUEUE_TYPES = {0: 'trigger', 1: 'data', 2: 'wave'}

def tproc_late_dispatches(reg):
    """Names of the dispatcher queue types whose late-dispatch flag is set in the
    value of tProc v2 register 9 (lab firmware with LATE_FLAG); empty if none."""
    return [name for bit, name in sorted(TPROC_LATE_FLAG_BITS.items()) if (int(reg) >> bit) & 1]

def tproc_first_late(reg):
    """(queue type, port) of the first late dispatch recorded in register 9, or None."""
    reg = int(reg)
    if not (reg >> 23) & 1:
        return None
    return (TPROC_QUEUE_TYPES.get((reg >> 21) & 3, 'unknown'), (reg >> 16) & 0x1f)

def tproc_late_message(names, first=None):
    """Text of the error raised when tproc_late_dispatches() is not empty."""
    where = ""
    if first is not None:
        where = " The first was on %s port %d of the tProc." % first
    return ("tProc dispatched a timed %s instruction late (%s port queue%s): an output did not "
            "change at its scheduled time, so the program did not run as written.%s Usual causes: "
            "an instruction scheduled less than about 10 tProc clock cycles after the tProc reached "
            "it, two instructions on one port less than 3 cycles apart, instructions on one port not "
            "in time order, the core paused on a full queue, or time stopped or updated."
            % ("/".join(names), ", ".join(names), "s" if len(names) > 1 else "", where))

def tproc_queue_overflow_message(names):
    """Text of the error raised when tproc_queue_overflows() is not empty."""
    return ("tProc dispatcher queue overflow (%s port queue%s): at least one timed %s instruction was "
            "dropped because its queue was full, so the program did not run as written and the data "
            "are incomplete. The tProc ran too far ahead of real time; add wait()/wait_auto() "
            "or fewer instructions per stretch of time."
            % (", ".join(names), "s" if len(names) > 1 else "",
               "/".join(names)))
