from __future__ import annotations
import logging
import numpy as np
import textwrap
from collections import OrderedDict, defaultdict
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Callable, NamedTuple, Union, Dict
from abc import ABC, abstractmethod
from fractions import Fraction
import copy
from numbers import Number, Integral

from .tprocv2_assembler import Assembler
from .qick_asm import AbsQickProgram, AcquireMixin
from .helpers import to_int, check_bytes, check_keys

logger = logging.getLogger(__name__)

# lab: dispatch rules of the tProc v2 output queues (slab/notes/tproc-late-flag.md). An entry is dispatched late
# if it is pushed less than LATE_LEAD t_clk before its time, or if it follows the previous entry on its port by
# less than PORT_GAP t_clk (a port pops at most once per PORT_GAP t_clk). Firmware with LATE_FLAG flags both.
LATE_LEAD = 10
PORT_GAP = 3
# lab: how long the core takes to reach an instruction after a WAIT releases, in core clocks (c_clk), measured in
# simulation of the tProc v2 (slab/notes/tproc-late-flag.md, "Entries after a wait"): about 9 to release and reach
# the next instruction, then one per instruction (WPORT_WR from the waveform memory: WPORT_CCLK, below); closing a loop costs about 10 when its jump is taken (back to the
# top of the loop) and about 4 when it falls through. Rounded up; used only for the compile-time warning.
WAIT_RELEASE_CCLK = 10
LOOP_JUMP_CCLK = 10
LOOP_EXIT_CCLK = 4
# lab: program start, measured the same way (slab/sim/t0_reset/): time zero is when the tProc starts; the core pushes
# the entry of its first timed instruction about 61 t_clk later (about 30 core clocks, rounded up to 31 here, NOP and
# start included), and each WPORT_WR from the waveform memory takes about 3 core clocks.
START_CCLK = 31
WPORT_CCLK = 3
# lab: the phase reference of generators and tProc-configured readouts (QickProgramV2.phase_refs()).
# 'free' (the default, as on stock): a channel's phase counts from power-up or its last phase reset.
# 't0': it counts from T0, a fixed legal tick just after the program's time zero, the same for every channel.
# 't0' is used only where it is written: here (set by the user), the class attribute PHASE_REF, or
# declare_gen/declare_readout(phase_ref='t0'). With no 't0' the library adds no phase resets and no compensation.
DEFAULT_PHASE_REF = 'free'
# lab: with QickSoc(dac_dither='auto'), an output gets dither for a program only if that program plays a pulse on it
# whose peak is below this many units of 32768 (the undithered RF-DAC error is above about 1 % there); a program
# class can override it with the attribute ZC_DITHER_BELOW.
ZC_DITHER_BELOW = 1024
# lab: what to do when the compiler finds a timed instruction the tProc will dispatch late (the dispatch rules above,
# e.g. the first entry of a shot after a short final_delay). False: a warning (the program is not changed).
# True: an error. A program class can override it with the attribute STRICT_DISPATCH.
STRICT_DISPATCH = False

# user units, multi-dimension
class QickParam:
    """Defines a parameter for use in pulses or times.
    This may be a floating-point scalar or a multi-dimensional sweep.
    This class isn't usually instantiated by user code:
    if you want to make a sweep, it's easier to use QickSweep1D or <start_val>+QickSpan+QickSpan....

    The lifecycle of the various sweep classes:

    User code builds a QickParam from scalars, QickSpans, and QickParams.

    When the pulse or timed instruction is defined, the QickParam might get additional scalar operations (mostly, if it's a readout freq for an RO that's freq-matched with a mixer generator).
    (are there cases where delay_auto values might get added to sweeps?)
    Then it gets converted to a QickRawParam by to_int.
    The QickRawParam may be scaled by int or Fraction multiplication, or offset by an int, e.g. to convert from flat-top to ramp gain, to apply mixer freq to a freq-matched RO freq. These are in-place operations.
    The "quantize" parameter ensures that the scaled QickRawParams will get stepped in the same way.

    When the loop dims are known, the QickRawParam gets divided into steps by to_steps.
    The same QickRawParam may be used for multiple Waveforms.

    QickRawParam gets converted back to QickParam to get user units by float division.
    This is used to get pulse durations; the resulting QickParam may get operated on and get used for an auto time.
    It is also used by get_pulse_param, but we will probably use get_actual_values instead?

    get_actual_values works as follows:

    derived_param and conversion_from_derived_param are updated whenever a new QickParam is created by scalar operation.
    Note that if the same QickParam is used in two places, the derived_param pointer gets overwritten.
    Pulse and timed-instruction parameters are copied at use, so get_pulse_param and get_time_param are safe.
    Code that calls get_actual_values directly on a QickParam relies on the step sizes being the same everywhere a sweep is used.

    raw_param and raw_scale are set by to_int.
    Normally the QickRawParam created by to_int is then stepped.

    When get_actual_values is called on the pulse parameter, it recurses through the derived_param pointers until it finds the QickParam that got converted by to_int.
    Then raw_param is used to get the rounded+stepped QickRawParam.
    """
    def __init__(self, start: float, spans: dict={}):
        self.start = start
        self.spans = spans

        # these get assigned when to_int is called and are used by get_actual_values
        self.raw_param: QickRawParam | None = None
        self.raw_scale: float | int | None = None

        # these get assigned when a mathematical operation is performed on this QickParam
        self.derived_param: QickParam | None = None
        self.conversion_from_derived_param: Callable | None = None

    def is_sweep(self):
        return bool(self.spans)

    def __float__(self):
        if self.is_sweep():
            raise RuntimeError("tried to cast a swept QickParam to float, which is not safe")
        return self.start

    def to_int(self, scale, quantize, parname, trunc=False):
        # this check catches the situation where a QickParam might get used in two different places and confuse get_actual_values
        # this shouldn't happen, because we copy the pulse and timed-instruction parameters
        if self.raw_param is not None:
            logger.warn("the same QickParam is being converted to QickRawParam twice")
        start = to_int(self.start, scale, quantize=quantize, parname=parname, trunc=trunc)
        spans = {k: to_int(v, scale, quantize=quantize, parname=parname, trunc=trunc) for k,v in self.spans.items()}
        self.raw_param = QickRawParam(par=parname, start=start, spans=spans, quantize=quantize)
        self.raw_scale = scale
        return self.raw_param

    def get_rounded(self, loop_counts: dict[str, int]=None) -> QickParam:
        """Calculate the param values after rounding to ASM units.
        loop_counts parameter is optional and will be used to compute steps if they have not already been computed.

        Parameters
        ----------
        loop_counts : dict[str, int]
            Number of iterations for each loop, outermost first.
        """
        if self.raw_param is not None:
            if self.raw_param.steps is None:
                # this shouldn't happen as part of get_pulse_param/get_time_param, because those only operate on converted+stepped QickParam
                logger.info("to_steps was never called on this QickRawParam")
                self.raw_param.to_steps(loop_counts)
            assert self.raw_scale is not None
            # convert QickRawParam to QickParam
            rounded_param = self.raw_param.to_rounded()
            # undo the scale that got applied by to_int
            rounded_param /= self.raw_scale
            return rounded_param

        if self.derived_param is not None:
            assert self.conversion_from_derived_param is not None
            return self.conversion_from_derived_param(
                self.derived_param.get_rounded(loop_counts)
            )

        raise RuntimeError("to_int has not been called on this QickParam or its descendants")

    def to_array(self, loop_counts, all_loops=False):
        """Calculate the sweep points.
        This calculation is based on the span values in the sweep.
        If you call this on a QickParam that you defined, the result will differ from the actual sweep points due to rounding.
        If you want exact actual values, use get_actual_values() or call this on an already-rounded QickParam (like one returned by get_pulse_param()/get_time_param().

        Parameters
        ----------
        loop_counts : dict[str, int]
            Number of iterations for each loop, outermost first.
        all_loops : bool
            If a loop in loop_counts doesn't increment this QickParam, include it in the output array as a dimension of size 1.

        Returns
        -------
        values : numpy.ndarray
            Each dimension corresponds to a loop in loop_counts.
        """
        values = self.start
        for name, count in loop_counts.items():
            if name in self.spans:
                span = self.spans[name]
                steps = np.linspace(0, span, count)
                values = np.add.outer(values, steps)
            elif all_loops:
                values = np.add.outer(values, [0])
        return values

    def get_actual_values(self, loop_counts: dict[str, int]) -> np.ndarray:
        """Calculate the actual sweep points after rounding to ASM units.

        Parameters
        ----------
        loop_counts : dict[str, int]
            Number of iterations for each loop, outermost first.

        Returns
        -------
        values : numpy.ndarray
            Each dimension corresponds to a loop in loop_counts. The size of the dimension is 1 if the loop does not increment this QickParam.
        """
        rounded_param = self.get_rounded(loop_counts)
        return rounded_param.to_array(loop_counts, all_loops=True)

    def __copy__(self):
        self.derived_param = QickParam(self.start, self.spans.copy())
        self.conversion_from_derived_param = lambda x: x
        return self.derived_param
    def __add__(self, a):
        if isinstance(a, Number):
            param = self
            scalar = a
        elif isinstance(a, QickParam):
            if len(a.spans) == 0:  # `a` is actually a scalar
                param = self
                scalar = a.start
            elif len(self.spans) == 0:  # `self` is actually a scalar
                param = a
                scalar = self.start
            else:  # both `a` and `self` are sweeps
                new_start = self.start + a.start
                new_spans = self.spans.copy()
                for loop, r in a.spans.items():
                    new_spans[loop] = new_spans.get(loop, 0) + r
                return QickParam(new_start, new_spans)
        else:  # `a` is neither a scalar nor a QickParam
            return NotImplemented

        # add the scalar to the QickParam
        new_start = param.start + scalar
        param.derived_param = QickParam(new_start, param.spans)
        param.conversion_from_derived_param = lambda x: x - scalar
        return param.derived_param

    def __radd__(self, a):
        return self+a
    def __sub__(self, a):
        return self + (-a)
    def __rsub__(self, a):
        return (-self) + a
    def __mul__(self, a):
        if isinstance(a, (int, float)):
            new_start = self.start * a
            new_spans = {k: v * a for k, v in self.spans.items()}
            self.derived_param = QickParam(new_start, new_spans)
            self.conversion_from_derived_param = lambda x: x / a
            return self.derived_param
        return NotImplemented
    def __neg__(self):
        return self * -1
    def __rmul__(self, a):
        return self * a
    def __truediv__(self, a):
        return self * (1 / a)
    def minval(self):
        val = self.start
        if self.spans: val += min([min(r, 0) for r in self.spans.values()])
        return val
    def maxval(self):
        val = self.start
        if self.spans: val += max([max(r, 0) for r in self.spans.values()])
        return val
    def __gt__(self, a):
        # used when comparing timestamps, or range-checking before converting to raw
        # compares a to the min possible value of the sweep
        return self.minval() > a
    def __lt__(self, a):
        # compares a to the max possible value of the sweep
        return self.maxval() < a

# user units, single dimension
def QickSweep1D(loop, start, end):
    """Convenience shortcut for a one-dimensional QickParam.

    Parameters
    ----------
    loop : str
        The name of the loop to use for the sweep.
    start : float
        The desired value at the start of the loop.
    end : float
        The desired value at the end of the loop.
    """
    return QickParam(start, {loop: end-start})

def QickSpan(loop, span):
    """Convenience shortcut for building multi-dimensional QickParams.
    A QickSpan equals 0 at the start of the specified loop, and the specified "span" value at the end of the loop.
    You may sum QickSpans and floats to build a multi-dimensional QickParam.

    Parameters
    ----------
    loop : str
        The name of the loop to use for the sweep.
    span : float
        The desired value at the end of the loop. Can be positive or negative.
    """
    return QickParam(0.0, {loop: span})

class SimpleClass:
    """
    """

    # if you print this class, it will print the attributes listed in self._fields
    def __repr__(self):
        # based on https://docs.python.org/3/library/types.html#types.SimpleNamespace
        items = (f"{k}={getattr(self,k)!r}" for k in self._fields)
        return "{}({})".format(type(self).__name__, ", ".join(items))

# ASM units, multi-dimension
class QickRawParam(SimpleClass):
    """
    """

    _fields = ['par', 'start', 'spans', 'quantize', 'steps']
    def __init__(self, par: str, start: int, spans: Dict[str, int], quantize: int=1):
        # identifies the parameter being swept, so EndLoop can apply the sweep
        self.par = par
        # the initial value, which will be written to the register or waveform memory
        self.start = start
        # dict of sweep spans to cover in each loop
        self.spans = spans
        # when sweeping, the step size will be rounded to a multiple of this value
        self.quantize = quantize
        # dict of sweep steps for each loop, computed by to_steps() after the loop lengths are known
        self.steps = None

        self.scale = 1
        self.offset = 0

    def is_sweep(self):
        return bool(self.spans)

    def __int__(self):
        if self.is_sweep():
            raise RuntimeError("tried to cast a swept QickRawParam to int, which is not safe")
        return self.start

    def to_steps(self, loops):
        if self.steps is not None:
            logger.warn("to_steps is getting called twice on this QickRawParam")
        self.steps = {}
        for loop, r in self.spans.items():
            nSteps = loops[loop]
            if nSteps==1 or r==0:
                # a loop with one step or zero span isn't really a sweep, we can set a stepsize of 0
                stepsize = 0
                # TODO: continue, and get rid of zero sweep checks?
            else:
                # to avoid overflow, values are rounded towards zero using np.trunc()
                stepsize = int(self.quantize * np.trunc(r/(nSteps-1)/self.quantize))
                if stepsize==0:
                    raise RuntimeError("requested sweep step is smaller than the available resolution: span=%d, steps=%d"%(r, nSteps-1))
            self.steps[loop] = {"step":stepsize, "span":stepsize*(nSteps-1)}

    def to_rounded(self):
        """Reverse the conversion from QickParam to QickRawParam.
        This is used by QickParam.get_rounded().
        """
        # convert to QickParam
        rounded_param = self/1.0
        # undo the offset+scale that got applied
        rounded_param -= self.offset
        rounded_param /= self.scale
        return rounded_param

    def __copy__(self):
        newparam = QickRawParam(self.par, self.start, copy.copy(self.spans), self.quantize)
        newparam.steps = copy.copy(self.steps)
        return newparam
    def __imul__(self, a):
        # multiplying a QickRawParam by a int or Fraction yields a QickRawParam
        # used when scaling parameters (e.g. flat_top segment gain) or flipping the sign of downconversion freqs
        # this will only happen before steps have been defined
        if self.steps is not None:
            raise RuntimeError("QickRawParam can only be multiplied before steps have been defined")
        if isinstance(a, Fraction):
            if not all([x%a.denominator==0 for x in [self.start, self.quantize] + list(self.spans.values())]):
                raise RuntimeError("cannot multiply %s evenly by %d"%(str(self), a))
        elif isinstance(a, int): pass
        else:
            raise RuntimeError("QickRawParam can only be multiplied by int or Fraction")
        self.start = int(self.start*a)
        self.quantize = int(self.quantize*a)
        for k,v in self.spans.items():
            self.spans[k] = int(v*a)
        self.scale *= a
        self.offset *= a
        #spans = {k:int(v*a) for k,v in self.spans.items()}
        #return QickRawParam(self.par, int(self.start*a), spans, int(self.quantize*a))
        return self
    def __iadd__(self, a):
        # used when adding a scalar value to a param (when ReadoutManager adds a mixer freq to a readout freq)
        self.start += a
        self.offset += a
        return self
    def __mod__(self, a):
        # used in freq2reg etc.
        # do nothing - mod will be applied when compiling the Waveform
        return self
    def __truediv__(self, a):
        # dividing a QickRawParam by a number yields a QickParam
        # this is used to convert duration to us (for updating timestamps)
        # or generally to convert raw params back to user units (for getting rounded values)
        # this will only happen after steps have been defined
        if self.steps is None:
            raise RuntimeError("QickRawParam can only be divided after steps have been defined")
        spans = {k:v['span']/a for k,v in self.steps.items()}
        return QickParam(self.start/a, spans)
    def minval(self):
        # used to check for out-of-range values
        val = self.start
        if self.spans:
            val += min([min(r, 0) for r in self.spans.values()])
        return val
    def maxval(self):
        val = self.start
        if self.spans:
            val += max([max(r, 0) for r in self.spans.values()])
        return val

class Waveform(Mapping, SimpleClass):
    widths = [4, 4, 3, 4, 4, 2]
    _fields = ['name', 'freq', 'phase', 'env', 'gain', 'length', 'conf']
    def __init__(self, freq: Union[int, QickRawParam], phase: Union[int, QickRawParam], env: int, gain: Union[int, QickRawParam], length: Union[int, QickRawParam], conf: int, name: str=None):
        self.freq = freq
        self.phase = phase
        self.env = env
        self.gain = gain
        self.length = length
        self.conf = conf
        # name is assigned when the parent pulse is processed to fill the wave list
        self.name = name

    def compile(self):
        # use the field ordering, skipping the name
        params = [getattr(self, f) for f in self._fields[1:]]
        # if a parameter is swept, the start value is what we write to the wave memory
        startvals = [x.start if isinstance(x, QickRawParam) else x for x in params]
        # convert to bytes to get a 168-bit word (this is what actually ends up in the wave memory)
        # we truncate each parameter to its correct length using mod
        # some generator parameter lengths are smaller than the waveform parameter length:
        # e.g. int4 uses 16 bits for all params, full-speed uses 16 bits for length
        # in these cases the sg_translator will apply the additional truncation
        # truncation causes parameters to wrap, which is good for some params (freq, phase) not for others (gain, length)
        rawbytes = b''.join([int(i%2**(8*w)).to_bytes(length=w, byteorder='little', signed=False) for i, w in zip(startvals, self.widths)])
        # pad with zero bytes to get the 256-bit word (this is the format for DMA transfers)
        paddedbytes = rawbytes[:11]+bytes(1)+rawbytes[11:]+bytes(10)
        # pack into a numpy array
        return np.frombuffer(paddedbytes, dtype=np.int32)
    def sweeps(self):
        return [r for r in [self.freq, self.phase, self.gain, self.length] if isinstance(r, QickRawParam)]
    def fill_steps(self, loops):
        for sweep in self.sweeps():
            sweep.to_steps(loops)
    # implement Mapping interface to simplify converting this to a dict and back to a Waveform
    def __len__(self):
        return len(self._fields)
    def __getitem__(self, k):
        v = getattr(self, k)
        if isinstance(v, QickRawParam):
            return v.start
        else:
            return v
    def __iter__(self):
        return iter(self._fields)
    def to_dict(self):
        # for JSON serialization with helpers.NpEncoder
        # note that if a Waveform has swept parameters, the sweeps will be lost
        # this is OK because the sweeps should already have been converted to ASM
        d = OrderedDict()
        for k in self._fields:
            d[k] = getattr(self, k)
            if isinstance(d[k], QickRawParam):
                d[k] = d[k].start
        return d

class QickPulse(SimpleClass):
    """A pulse is mostly just a list of waveforms.
    It also contains some metadata to allow the rounded/swept values of the original pulse parameters to be extracted.
    You will not normally instantiate this class yourself.
    Use QickProgramV2.add_pulse() instead.

    Parameters
    ----------
    params : dict
        Parameter values
    ch_mgr : AbsRegisterManager
        The generator or readout manager associated with this pulse's definition.
        Used to calculate pulse lengths.
    """
    _fields = ['waveforms']

    SPECIAL_WAVEFORMS = {
            "dummy": Waveform(freq=0, phase=0, env=0, gain=0, length=3, conf=0, name="dummy"),
            "phrst": Waveform(freq=0, phase=0, env=0, gain=0, length=3, conf=0b010000, name="phrst"),
            }

    def __init__(self, prog: 'QickProgramV2', ch_mgr: 'AbsRegisterManager', params: dict={}):
        self.prog = prog
        self.ch_mgr = ch_mgr
        if ch_mgr is None:
            self.numeric_params = []
        else:
            self.numeric_params = list(params.keys() & ch_mgr.PARAMS_NUMERIC) + ['total_length']
        self.params = params
        self.waveforms = []
        # channels that this pulse can be played on
        self.gen_chs = None
        self.ro_chs = None

    def add_wave(self, waveform):
        """Add a Waveform or a waveform name to this pulse.
        """
        self.waveforms.append(waveform)
        if not isinstance(waveform, Waveform):
            # if we're adding a waveform by name, it must already be registered in the program
            # if it's one of the predefined "special" waveforms, we can register it now
            if waveform in self.prog.wave2idx:
                pass
            elif waveform in self.SPECIAL_WAVEFORMS:
                self.prog._register_wave(self.SPECIAL_WAVEFORMS[waveform], waveform)
            else:
                raise RuntimeError("add_wave argument {waveform} is neither a Waveform nor a waveform name")

    def get_length(self):
        # always returns a QickParam
        length = QickParam(start=0)
        if self.ch_mgr is None:
            logger.warning("no channel manager defined for this pulse, get_length() will return 0")
        else:
            for w in self.waveforms:
                if isinstance(w, Waveform):
                    wave = w
                else:
                    wave = self.prog._get_wave(w)
                length += wave.length/self.ch_mgr.f_clk # convert to us
        return length

    def get_wavenames(self, exclude_special=False):
        names = []
        for w in self.waveforms:
            if isinstance(w, Waveform):
                names.append(w.name)
            else:
                if exclude_special and w in self.SPECIAL_WAVEFORMS:
                    continue
                names.append(w)
        return names

# possible arguments:
# int
# QickRawParam
# * scalar
# * sweep
# str
# * allocated register name
# * special register name
# "register name" can be "user-defined name" or full address
# "full address" = "register type" + "register address"
# full address also sometimes referred to as "ASM address"
# register alias: things like "s_time"
class QickRegisterV2(SimpleClass):
    """A user-allocated data register, possibly with an initial (swept) value.

    This is for internal use; user code should not use this class.
    """
    _fields = ['addr', 'init']
    def __init__(self, addr: int, init: QickParam=None):
        self.addr = addr
        self.init = init

    def full_addr(self):
        return 'r%d'%(self.addr)

class Macro(SimpleNamespace):
    def translate(self, prog):
        logger.debug("translating %s" % (self))
        # translate to ASM and push to prog_list
        insts = self.expand(prog)
        for inst in insts:
            inst.translate(prog)

    def expand(self, prog):
        # expand to other instructions
        # TODO: raise exception if this is undefined and translate is not overriden?
        pass

    def preprocess(self, prog):
        # allocate registers and stuff?
        # this runs after loop_dict is filled and waveform sweeps are stepped
        pass

class AsmInst(Macro):
    def translate(self, prog):
        logger.debug("adding ASM %s, addr_inc=%d" % (self.inst, self.addr_inc))
        prog._add_asm(self.inst.copy(), self.addr_inc)

class Label(Macro):
    def translate(self, prog):
        logger.debug("adding label %s" % (self.label))
        prog._add_label(self.label)

class WriteLabel(Macro):
    # write a program memory address to the special s_addr register
    # label
    def expand(self, prog):
        return [AsmInst(inst={'CMD':'REG_WR', 'DST':'s15', 'SRC':'label', 'LABEL':self.label}, addr_inc=1)]

class End(Macro):
    def expand(self, prog):
        if prog.tproccfg['pmem_size'] > 2**11:
            insts = []
            insts.append(WriteLabel(label='NEXT'))
            insts.append(AsmInst(inst={'CMD':'JUMP', 'ADDR':'s15'}, addr_inc=1))
            return insts
        else:
            return [AsmInst(inst={'CMD':'JUMP', 'LABEL':'HERE'}, addr_inc=1)]

# register operations

class WriteReg(Macro):
    # set a register to a literal or register
    # dst, src
    def expand(self, prog):
        dst = prog._get_reg(self.dst)
        if isinstance(self.src, Integral):
            return [AsmInst(inst={'CMD':"REG_WR", 'DST': dst, 'SRC':'imm', 'LIT': "#%d"%(self.src)}, addr_inc=1)]
        if isinstance(self.src, str):
            src = prog._get_reg(self.src)
            return [AsmInst(inst={'CMD':"REG_WR", 'DST': dst, 'SRC':'op', 'OP': src}, addr_inc=1)]
        raise RuntimeError(f"invalid src: {self.src}")

class IncReg(Macro):
    # increment a register by a literal or register
    # dst, src
    def expand(self, prog):
        insts = []
        dst = prog._get_reg(self.dst)
        if isinstance(self.src, Integral):
            # immediate arguments to operations must be 24-bit
            if check_bytes(self.src, 3):
                src = '#%d'%(self.src)
            else:
                # constrain the value to signed 32-bit
                trunc = np.int64(self.src).astype(np.int32)
                prog.add_reg("scratch", allow_reuse=True)
                insts.append(WriteReg(dst="scratch", src=trunc))
                src = prog._get_reg("scratch")
        elif isinstance(self.src, str):
            src = prog._get_reg(self.src)
        else:
            raise RuntimeError(f"invalid src: {self.src}")
        insts.append(AsmInst(inst={'CMD':"REG_WR", 'DST': dst, 'SRC':'op', 'OP': '%s + %s'%(dst, src)}, addr_inc=1))
        return insts

class ReadWmem(Macro):
    # name
    def expand(self, prog):
        addr = prog.wave2idx[self.name]
        return [AsmInst(inst={'CMD':'REG_WR', 'DST':'r_wave', 'SRC':'wmem', 'ADDR':f'&{addr}'}, addr_inc=1)]

class WriteWmem(Macro):
    # name
    def expand(self, prog):
        addr = prog.wave2idx[self.name]
        return [AsmInst(inst={'CMD':'WMEM_WR', 'DST':f'&{addr}'}, addr_inc=1)]

class ReadDmem(Macro):
    # copy a dmem value into a register, using an int literal or register for the dmem address
    # dst, addr
    def expand(self, prog):
        dst = prog._get_reg(self.dst)
        if isinstance(self.addr, Integral):
            addr = '&%d'%(self.addr)
        elif isinstance(self.addr, str):
            addr = '&%s'%(prog._get_reg(self.addr))
        else:
            raise RuntimeError(f"invalid addr: {self.addr}")
        return [AsmInst(inst={'CMD': 'REG_WR', 'DST': dst, 'SRC': 'dmem', 'ADDR': addr}, addr_inc=1)]

class WriteDmem(Macro):
    # write an int literal or register into dmem, using an int literal or register for the dmem index
    # addr, src
    def expand(self, prog):
        if isinstance(self.addr, Integral):
            dst = '[&%d]'%(self.addr)
        elif isinstance(self.addr, str):
            dst = '[&%s]'%(prog._get_reg(self.addr))
        else:
            raise RuntimeError(f"invalid addr: {self.addr}")

        if isinstance(self.src, Integral):
            return [AsmInst(inst={'CMD':"DMEM_WR", 'DST': dst, 'SRC':'imm', 'LIT': "#%d"%(self.src)}, addr_inc=1)]
        if isinstance(self.src, str):
            src = prog._get_reg(self.src)
            return [AsmInst(inst={'CMD':"DMEM_WR", 'DST': dst, 'SRC':'op', 'OP': src}, addr_inc=1)]
        raise RuntimeError(f"invalid src: {self.src}")

#feedback and branching

class ReadInput(Macro):
    # ro_ch
    def expand(self, prog):
        tproc_input = prog.soccfg['readouts'][self.ro_ch]['tproc_ch']
        return [AsmInst(inst={'CMD':"DPORT_RD", 'DST':str(tproc_input)}, addr_inc=1)]

class Jump(Macro):
    # label
    def expand(self, prog):
        insts = []
        if prog.tproccfg['pmem_size'] > 2**11:
            # NOTE: to jump to address > 11bits, use s_addr/s15 reg
            insts.append(WriteLabel(label=self.label))
            insts.append(AsmInst(inst={'CMD':'JUMP', 'ADDR':'s15'}, addr_inc=1))
        else:
            insts.append(AsmInst(inst={'CMD':'JUMP', 'LABEL':self.label}, addr_inc=1))
        return insts

class Call(Macro):
    # label
    def expand(self, prog):
        insts = []
        if prog.tproccfg['pmem_size'] > 2**11:
            # NOTE: to jump to address > 11bits, use s_addr/s15 reg
            insts.append(WriteLabel(label=self.label))
            insts.append(AsmInst(inst={'CMD':'CALL', 'ADDR':'s15'}, addr_inc=1))
        else:
            insts.append(AsmInst(inst={'CMD':'CALL', 'LABEL':self.label}, addr_inc=1))
        return insts

class CondJump(Macro):
    # arg1, arg2, op, test, label
    def expand(self, prog):
        insts = []
        if prog.tproccfg['pmem_size'] > 2**11:
            # NOTE: to jump to address > 11bits, use s_addr/s15 reg
            insts.append(WriteLabel(label=self.label))
        arg1 = prog._get_reg(self.arg1)
        if self.arg2 is not None:
            if self.op is None:
                raise RuntimeError("a second operand was supplied, but no operation")
            op = {'+': '+',
                  '-': '-',
                  '>>': 'ASR',
                  '&': 'AND'}[self.op]
            if isinstance(self.arg2, Integral):
                arg2 = '#%d'%(self.arg2)
            elif isinstance(self.arg2, str):
                arg2 = prog._get_reg(self.arg2)
            else:
                raise RuntimeError(f"invalid arg2: {self.arg2}")
            insts.append(AsmInst(inst={'CMD': 'TEST', 'OP': " ".join([arg1, op, arg2]), 'UF': '1'}, addr_inc=1))
        else:
            if self.op is not None:
                raise RuntimeError("an operation was supplied, but no second operand")
            insts.append(AsmInst(inst={'CMD': 'TEST', 'OP': arg1, 'UF': '1'}, addr_inc=1))
        if prog.tproccfg['pmem_size'] > 2**11:
            insts.append(AsmInst(inst={'CMD': 'JUMP', 'IF': self.test, 'ADDR':'s15'}, addr_inc=1))
        else:
            insts.append(AsmInst(inst={'CMD': 'JUMP', 'IF': self.test, 'LABEL': self.label}, addr_inc=1))
        return insts

# loops

class OpenLoop(Macro):
    # name, reg, n
    def preprocess(self, prog):
        # allocate a register with the same name
        prog.add_reg(name=self.name)

    def expand(self, prog):
        insts = []
        prog.loop_stack.append((self.name, self.n))
        # initialize the loop counter to zero and set the loop label
        insts.append(WriteReg(dst=self.name, src=0))
        label = self.name
        insts.append(Label(label=label))
        return insts

class CloseLoop(Macro):
    def expand(self, prog):
        insts = []

        # the loop we're closing is the one at the top of the loop stack
        lname, lcount = prog.loop_stack.pop()
        label = lname

        # check for wave sweeps
        wave_sweeps = []
        for wave in prog.waves:
            spans_to_apply = []
            for sweep in wave.sweeps():
                # skip zero sweeps
                if lname in sweep.steps and sweep.steps[lname]['step']!=0:
                    spans_to_apply.append((sweep.par, sweep.steps[lname]))
            if spans_to_apply:
                wave_sweeps.append((wave.name, spans_to_apply))

        # check for register sweeps
        reg_sweeps = []
        for reg in prog.reg_dict.values():
            # skip zero sweeps
            if isinstance(reg.init, QickRawParam) and lname in reg.init.spans and reg.init.steps[lname]['step']!=0:
                reg_sweeps.append((reg, reg.init.steps[lname]))

        # increment waves and registers
        for wname, spans_to_apply in wave_sweeps:
            insts.append(ReadWmem(name=wname))
            for par, steps in spans_to_apply:
                insts.append(IncReg(dst="w_"+par, src=steps['step']))
            insts.append(WriteWmem(name=wname))
        for reg, steps in reg_sweeps:
            insts.append(IncReg(dst=reg.full_addr(), src=steps['step']))

        # increment and test the loop counter
        reg = prog.reg_dict[lname].full_addr()
        # test i-n

        if prog.tproccfg['pmem_size'] > 2**11:
            # NOTE: to jump to address > 11bits, use s_addr/s15 reg
            insts.append(WriteLabel(label=label))

        insts.append(AsmInst(inst={'CMD':'TEST', 'OP':'%s - #%d'%(reg, lcount-1)}, addr_inc=1))
        # if i!=n, jump to the start and increment i
        if prog.tproccfg['pmem_size'] > 2**11:
            insts.append(AsmInst(inst={'CMD':'JUMP', 'ADDR':'s15', 'IF':'NZ', 'WR':'%s op'%(reg), 'OP':'%s + #1'%(reg)}, addr_inc=1))
        else:
            insts.append(AsmInst(inst={'CMD':'JUMP', 'LABEL':label, 'IF':'NZ', 'WR':'%s op'%(reg), 'OP':'%s + #1'%(reg)}, addr_inc=1))

        # if we swept a parameter, we should restore it to its original value
        for wname, spans_to_apply in wave_sweeps:
            insts.append(ReadWmem(name=wname))
            for par, steps in spans_to_apply:
                insts.append(IncReg(dst="w_"+par, src=-steps['step']-steps['span']))
            insts.append(WriteWmem(name=wname))
        for reg, steps in reg_sweeps:
            insts.append(IncReg(dst=reg.full_addr(), src=-steps['step']-steps['span']))

        return insts

class TimedMacro(Macro):
    """Timed instructions have parameters corresponding to times or durations.

    Add additional methods used for handling these time parameters.
    """
    def __init__(self, *args, **kwargs):
        # pass through any init arguments
        super().__init__(*args, **kwargs)
        self.t_params = {}
        self.t_regs = {}

    def convert_time(self, prog, t, name):
        # helper method, to be used in preprocess()
        # if the time value is swept, we need to allocate a register and initialize it at the beginning of the program
        # return actual (rounded, stepped) time value
        # if t is None (can happen with wait_auto/delay_auto), pass that through

        if t is None:
            t_reg = None
            t_rounded = None
        else:
            # if t is a QickParam, store a copy
            if isinstance(t, QickParam):
                t = copy.copy(t)
            # if t is scalar, convert to QickParam
            else:
                t = QickParam(start=t, spans={})

            t_reg = prog.us2cycles(t)
            t_reg.to_steps(prog.loop_dict)
            if t_reg.is_sweep():
                # allocate a register and initialize with the swept value
                # TODO: pick a meaningful register name?
                t_reg = prog.add_reg(init=t_reg)
            else:
                # this is just an int literal
                t_reg = int(t_reg)
            #logger.info("%s %s"%(name, t.raw_param))
            t_rounded = t.get_rounded()
        # t_params gets a QickParam, for later reference
        # t_regs gets an int or a register name, for use in ASM
        self.t_params[name] = t
        self.t_regs[name] = t_reg
        return t_rounded

    def list_time_params(self):
        return list(self.t_params.keys())

    def get_time_param(self, name):
        if name not in self.t_params:
            raise RuntimeError("invalid parameter name; use list_time_params() to get the list of valid names for this instruction")
        return self.t_params[name].get_rounded()

    def set_timereg(self, prog, name):
        # helper method, to be used in expand()
        t_reg = self.t_regs[name]
        return WriteReg(dst='s_out_time', src=t_reg)

    def inc_timereg(self, prog, name):
        # helper method, to be used in expand()
        t_reg = self.t_regs[name]
        return IncReg(dst='s_out_time', src=t_reg)

# timeline management

class Delay(TimedMacro):
    # t, auto, gens, ros (last two only defined if auto=True)
    def preprocess(self, prog):
        delay = self.t
        if isinstance(delay, Number):
            delay = QickParam(delay)
        if self.auto:
            # TODO: check for cases where auto doesn't work
            max_t = prog.get_max_timestamp(gens=self.gens, ros=self.ros)
            if max_t is None: # no relevant channels
                delay = None
            else:
                delay += max_t
        grid = prog._time_grid
        if getattr(self, 'align', False) and delay is not None and grid.strict:
            if delay.is_sweep():
                # a swept delay can't keep the reference on the grid: use the longest value
                logger.warning("delay with align=True would be swept (%s), so using its max value of %f us" % (delay, delay.maxval()))
                delay = QickParam(delay.maxval())
            cycles = int(np.ceil(np.round(prog.us2cycles(float(delay), as_float=True), 6)))
            before = cycles
            if grid.ref is not None:
                # round up so that the reference time after the delay is on the grid
                cycles = grid.next_tick(cycles)
            else:
                # absolute time unknown: at least keep the delay a multiple of the period
                cycles = -(-cycles//grid.period)*grid.period
            # lab: recorded for lab_settings(): the delay was lengthened to keep the shot on the grid
            prog._lab_log['align'].append({'what': ("delay_auto(%s)" if self.auto else "delay(%s)") % (self.t),
                    'by': getattr(self, '_align_by', 'align=True'), 'from_cycles': before, 'cycles': cycles,
                    'added_us': prog.cycles2us(cycles - before)})
            delay = QickParam(prog.cycles2us(cycles))
        delay_rounded = self.convert_time(prog, delay, "t")
        prog.decrement_timestamps(delay_rounded)
    def expand(self, prog):
        t_reg = self.t_regs["t"]
        if t_reg is None:
            # if this was a delay_auto and we have no relevant channels, it should compile to nothing
            return []
        elif isinstance(t_reg, int):
            if not check_bytes(t_reg, 4):
                raise RuntimeError("DELAY argument (%d ticks) is too big to fit in a 32-bit signed int"%(t_reg))
            return [AsmInst(inst={'CMD':'TIME', 'C_OP':'inc_ref', 'LIT':f'#{t_reg}'}, addr_inc=1)]
        else:
            return [AsmInst(inst={'CMD':'TIME', 'C_OP':'inc_ref', 'R1':prog._get_reg(t_reg)}, addr_inc=1)]

class Wait(TimedMacro):
    # t, auto, gens, ros (last two only defined if auto=True)
    # t is float or QickParam
    def preprocess(self, prog):
        wait = self.t
        if isinstance(wait, Number):
            wait = QickParam(wait)
        if self.auto:
            max_t = prog.get_max_timestamp(gens=self.gens, ros=self.ros)
            if max_t is None: # no relevant channels
                wait = None
            else:
                wait += max_t
        if wait is not None and wait.is_sweep():
            # TODO: maybe rounding up should be optional?
            # TODO: track wait time in timestamps and do safety checks vs. sync and pulse times?
            waitmax = wait.maxval()
            if not self.no_warn:
                #TODO: now that we support register arguments, we could do swept waits
                logger.warning("WAIT can only take a scalar argument, but in this case it would be %s, so rounding up to the max val of %f." % (wait, waitmax))
            wait = waitmax
        wait_rounded = self.convert_time(prog, wait, "t")
        # TODO: we could do something with this value
    def expand(self, prog):
        insts = []
        t_reg = self.t_regs["t"]
        if t_reg is None:
            # if this was a wait_auto and we have no relevant channels, it should compile to nothing
            pass
        elif isinstance(t_reg, int):
            if check_bytes(t_reg, 3):
                # we can use the assembler's built-in WAIT (note that WAIT is a directive, and takes up two instructions)
                src = '@%d'%(t_reg)
                if prog.tproccfg['pmem_size'] > 2**11:
                    # NOTE: to allow jump to address > 11bits user s_addr/s15 reg
                    # the wait expands to three instructions (write s15, test, jump) and we need to jump to the last of them, so we write HERE+2 to s15
                    insts.append(WriteLabel(label='SKIP'))
                    insts.append(AsmInst(inst={'CMD':'WAIT', 'ADDR':'s15', 'C_OP':'time', 'TIME': src}, addr_inc=2))
                else:
                    insts.append(AsmInst(inst={'CMD':'WAIT', 'C_OP':'time', 'TIME': src}, addr_inc=2))
            elif check_bytes(t_reg, 4):
                # we need to write to a scratch register
                # WAIT with a register argument is not supported by the assembler, but we can translate to basic instructions ourselves
                # constrain the value to signed 32-bit
                trunc = np.int64(t_reg).astype(np.int32)
                prog.add_reg("scratch", allow_reuse=True)
                src = prog._get_reg("scratch")
                insts.append(WriteReg(dst="scratch", src=trunc-Assembler.WAIT_TIME_OFFSET))
                if prog.tproccfg['pmem_size'] > 2**11:
                    # NOTE: to allow jump to address > 11bits user s_addr/s15 reg
                    # the wait expands to four instructions (write time, write s15, test, jump) and we need to jump to the last of them, so we write HERE+2 to s15
                    insts.append(WriteLabel(label='SKIP'))
                    insts.append(AsmInst(inst={'CMD': 'TEST', 'OP': 's11 - %s'%(src)}, addr_inc=1))
                    insts.append(AsmInst(inst={'CMD': 'JUMP', 'OP': 's11 - %s'%(src), 'IF': 'S', 'UF': '1', 'ADDR':'s15'}, addr_inc=1))
                else:
                    # the wait expands to three instructions (write time, test, jump)
                    insts.append(AsmInst(inst={'CMD': 'TEST', 'OP': 's11 - %s'%(src)}, addr_inc=1))
                    insts.append(AsmInst(inst={'CMD': 'JUMP', 'OP': 's11 - %s'%(src), 'IF': 'S', 'UF': '1', 'LABEL':'HERE'}, addr_inc=1))
            else:
                raise RuntimeError("WAIT argument (%d ticks) is too big to fit in a 32-bit signed int"%(t_reg))
        else:
            raise RuntimeError("WAIT can only take a scalar argument, not a sweep")
        return insts

class Resync(TimedMacro):
    # t, auto, gens, ros (last two only defined if auto=True)
    def preprocess(self, prog):
        delay = self.t
        if isinstance(delay, Number):
            delay = QickParam(delay)
        delay_rounded = self.convert_time(prog, delay, "t")
        prog.decrement_timestamps(delay_rounded)
        # TODO: can we be smarter with timestamps?
    def expand(self, prog):
        t = self.t_regs["t"]
        prog.add_reg("scratch", allow_reuse=True)
        s_reg = prog._get_reg("scratch")
        u_reg = prog._get_reg("s_usr_time")
        insts = []
        if isinstance(t, int):
            t_reg = '#%d'%(t)
        else:
            t_reg = prog._get_reg(t)
        # set scratch register to the current time plus t
        insts.append(AsmInst(inst={'CMD':'REG_WR', 'DST':s_reg, 'SRC':'op', 'OP':'%s + %s'%(u_reg, t_reg), 'UF':'1'}, addr_inc=1))
        # if result is negative (i.e. we already had sufficient slack), set it to zero
        insts.append(AsmInst(inst={'CMD':'REG_WR', 'DST':s_reg, 'SRC':'op', 'OP':'s0', 'IF':'S'}, addr_inc=1))
        #insts.append(AsmInst(inst={'CMD':'REG_WR', 'DST':s_reg, 'SRC':'imm', 'LIT':'#0', 'IF':'S'}, addr_inc=1))
        # apply the computed delay
        insts.append(AsmInst(inst={'CMD': 'TIME', 'C_OP': 'inc_ref', 'R1':s_reg}, addr_inc=1))
        return insts

# pulses and triggers

class Pulse(TimedMacro):
    # ch, name, t
    def preprocess(self, prog):
        if self.name not in prog.pulses:
            raise RuntimeError("trying to play pulse %s, but it hasn't been defined"%(self.name))
        pulse = prog.pulses[self.name]
        if pulse.gen_chs is None or self.ch not in pulse.gen_chs:
            raise RuntimeError("trying to play pulse %s on generator %d, but the pulse was only defined for gens %s"%(self.name, self.ch, pulse.gen_chs))
        pulse_length = pulse.get_length() # in us
        ts = prog.get_timestamp(gen_ch=self.ch)
        t = self.t
        if t == 'auto':
            t = ts #TODO: 0?
            prog.set_timestamp(t + pulse_length, gen_ch=self.ch)
        else:
            if t<ts:
                if prog._time_grid.strict and prog._time_grid.has_phrst(pulse, gen_ch=self.ch):
                    # the generator would apply the reset when the previous pulse ends, not at t
                    t_max = t.maxval() if isinstance(t, QickParam) else t
                    ts_min = ts.minval() if isinstance(ts, QickParam) else ts
                    raise RuntimeError("pulse '%s' on gen %d has a phase reset, but its time (%.4f us) is before the end of the previous pulse on that generator (%.4f us)"%(self.name, self.ch, t_max, ts_min))
                logger.warn("warning: pulse time %s appears to conflict with previous pulse ending at %s?"%(t, ts))
                prog.set_timestamp(ts + pulse_length, gen_ch=self.ch)
            else:
                prog.set_timestamp(t + pulse_length, gen_ch=self.ch)
        self.convert_time(prog, t, "t")

    def expand(self, prog):
        insts = []
        pulse = prog.pulses[self.name]
        tproc_ch = prog.soccfg['gens'][self.ch]['tproc_ch']
        t_reg = self.t_regs['t']
        # if the time is in a register, we need to copy it to the time register
        # otherwise, we can save an instruction by using a immediate value
        # TODO: clean this up a bit, maybe fold this into set_timereg somehow?
        imm_time = isinstance(t_reg, Integral)
        if not imm_time:
            insts.append(self.set_timereg(prog, "t"))
        # lab: on firmware with the late flag, word k of a multi-word pulse is stamped t + k*PORT_GAP. The port pops
        # one word per PORT_GAP t_clk, so the dispatch is the same as with equal stamps, but no word is flagged late.
        gap = prog._word_gap()
        for k, wave in enumerate(pulse.get_wavenames()):
            idx = prog.wave2idx[wave]
            if k and gap and not imm_time:
                insts.append(IncReg(dst='s_out_time', src=gap))
            insts.append(AsmInst(inst={'CMD':'WPORT_WR', 'DST':str(tproc_ch) ,'SRC':'wmem', 'ADDR':'&'+str(idx)}, addr_inc=1))
            # add the immediate value
            if imm_time: insts[-1].inst['TIME'] = '@'+str(t_reg + k*gap)
        return insts

class ConfigReadout(TimedMacro):
    # ch, name, t
    def preprocess(self, prog):
        t = self.t
        self.convert_time(prog, t, "t")

    def expand(self, prog):
        insts = []
        pulse = prog.pulses[self.name]
        tproc_ch = prog.soccfg['readouts'][self.ch]['tproc_ctrl']
        t_reg = self.t_regs['t']
        # if the time is in a register, we need to copy it to the time register
        # otherwise, we can save an instruction by using a immediate value
        # TODO: clean this up a bit, maybe fold this into set_timereg somehow?
        imm_time = isinstance(t_reg, Integral)
        if not imm_time:
            insts.append(self.set_timereg(prog, "t"))
        gap = prog._word_gap()
        for k, wave in enumerate(pulse.get_wavenames()):
            idx = prog.wave2idx[wave]
            if k and gap and not imm_time:
                insts.append(IncReg(dst='s_out_time', src=gap))
            if imm_time:
                insts.append(AsmInst(inst={'CMD':'WPORT_WR', 'DST':str(tproc_ch) ,'SRC':'wmem', 'ADDR':'&'+str(idx), 'TIME':'@'+str(t_reg + k*gap)}, addr_inc=1))
            else:
                insts.append(AsmInst(inst={'CMD':'WPORT_WR', 'DST':str(tproc_ch) ,'SRC':'wmem', 'ADDR':'&'+str(idx)}, addr_inc=1))
        return insts

class Trigger(TimedMacro):
    # ros, pins, t, width, ddr4, mr
    def preprocess(self, prog):
        if self.width is None: self.width = prog.cycles2us(10)
        if self.ros is None: self.ros = []
        if self.pins is None: self.pins = []
        if self.tts is None: self.tts = []
        self.outdict = defaultdict(int)
        self.trigset = set()

        #treg = self.us2cycles(t)
        self.convert_time(prog, self.t, "t")
        self.convert_time(prog, self.width, "width")

        special_ros = []
        if self.ddr4: special_ros.append(prog.soccfg['ddr4_buf'])
        if self.mr: special_ros.append(prog.soccfg['mr_buf'])
        for rocfg in special_ros:
            if rocfg['trigger_type'] == 'dport':
                self.outdict[rocfg['trigger_port']] |= (1 << rocfg['trigger_bit'])
            else:
                self.trigset.add(rocfg['trigger_port'])

        for ro in self.ros:
            rocfg = prog.soccfg['readouts'][ro]
            if ro not in prog.ro_chs:
                raise RuntimeError("RO channel %d is triggered but never declared"%(ro))
            if rocfg['trigger_type'] == 'dport':
                self.outdict[rocfg['trigger_port']] |= (1 << rocfg['trigger_bit'])
            else:
                self.trigset.add(rocfg['trigger_port'])
            ts = prog.get_timestamp(ro_ch=ro)
            if self.t is not None:
                if self.t < ts: logger.warning("Readout time %d appears to conflict with previous readout ending at %f?"%(self.t, ts))
                ro_length = prog.ro_chs[ro]['length']
                ro_length /= prog.soccfg['readouts'][ro]['f_output']
                prog.set_timestamp(self.t + ro_length, ro_ch=ro)
            # update trigger count for this readout
            prog.ro_chs[ro]['trigs'] += 1
        for tt in self.tts:
            tt_trigcfg = prog.soccfg['time_taggers'][tt]['trigger']
            if tt_trigcfg['type'] == 'dport':
                self.outdict[tt_trigcfg['port']] |= (1 << tt_trigcfg['bit'])
            else:
                self.trigset.add(tt_trigcfg['port'])
        for pin in self.pins:
            porttype, portnum, pinnum, _ = prog.tproccfg['output_pins'][pin]
            if porttype == 'dport':
                self.outdict[portnum] |= (1 << pinnum)
            else:
                self.trigset.add(portnum)

    def expand(self, prog):
        insts = []
        t_reg = self.t_regs['t']
        width_reg = self.t_regs['width']
        # if the time or width is in a register, we need to use the time register
        # otherwise, we can save an instruction by using immediate values
        # TODO: clean this up a bit, maybe fold this into set_timereg somehow?
        imm_time = t_reg is not None and isinstance(t_reg, Integral) and isinstance(width_reg, Integral)
        if self.t is not None and not imm_time:
            insts.append(self.set_timereg(prog, "t"))
        if self.outdict:
            for outport, out in self.outdict.items():
                insts.append(AsmInst(inst={'CMD':'DPORT_WR', 'DST':str(outport), 'SRC':'imm', 'DATA':str(out)}, addr_inc=1))
                if imm_time: insts[-1].inst['TIME'] = '@'+str(t_reg)
        if self.trigset:
            for outport in self.trigset:
                insts.append(AsmInst(inst={'CMD':'TRIG', 'SRC':'set', 'DST':str(outport)}, addr_inc=1))
                if imm_time: insts[-1].inst['TIME'] = '@'+str(t_reg)
        if not imm_time:
            insts.append(self.inc_timereg(prog, "width"))
        if self.outdict:
            for outport, out in self.outdict.items():
                insts.append(AsmInst(inst={'CMD':'DPORT_WR', 'DST':str(outport), 'SRC':'imm', 'DATA':'0'}, addr_inc=1))
                if imm_time: insts[-1].inst['TIME'] = '@'+str(t_reg+width_reg)
        if self.trigset:
            for outport in self.trigset:
                insts.append(AsmInst(inst={'CMD':'TRIG', 'SRC':'clr', 'DST':str(outport)}, addr_inc=1))
                if imm_time: insts[-1].inst['TIME'] = '@'+str(t_reg+width_reg)
        return insts

def _has_phrst(prog, pulse, gen_ch=None):
    # whether a pulse (played on gen_ch) or readout config (gen_ch=None) carries a phase reset
    if gen_ch is not None and not isinstance(prog._gen_mgrs[gen_ch], StandardGenManager):
        # for muxed generators this bit of the config word is a tone mask bit
        return False
    return any(int(prog._get_wave(w).conf) & TimeGrid.PHRST_BIT for w in pulse.get_wavenames())

class ResetPhases(TimedMacro):
    # gens (list of int), ros (dict of readout channel: readout config name), t (float or None)
    # expands to a phase-reset pulse on each generator and a readout config on each readout, all at the same time,
    # followed by a delay that moves the reference time past the resets
    def preprocess(self, prog):
        grid = prog._time_grid
        if self.t is None:
            # the earliest time at which all the named channels are free
            ts = [prog.get_timestamp(gen_ch=ch) for ch in self.gens] + [prog.get_timestamp(ro_ch=ch) for ch in self.ros]
            t = max([0] + [x.maxval() if isinstance(x, QickParam) else x for x in ts])
            cycles = int(np.ceil(np.round(prog.us2cycles(t, as_float=True), 6)))
            # guard against float rounding putting the resets just before the end of a pulse
            while prog.cycles2us(cycles) < t: cycles += 1
        else:
            if isinstance(self.t, QickParam) and self.t.is_sweep():
                raise RuntimeError("reset_phases() can't take a swept time, but got %s" % (self.t))
            if grid.strict:
                cycles = int(np.ceil(np.round(prog.us2cycles(float(self.t), as_float=True), 6)))
            else:
                cycles = prog.us2cycles(float(self.t))
        # on firmware with a period, the next legal tick
        cycles = grid.next_tick(cycles)

        self.macros = []
        lengths = [0]
        for ch in self.gens:
            name = "phrst_gen%d" % (ch)
            self.macros.append(Pulse(ch=ch, name=name, t=prog.cycles2us(cycles), tag=None))
            lengths.append(prog.pulses[name].get_length().maxval())
        # lab: readouts configured through one tProc port (all dynamic readouts share one) can't all be
        # dispatched at one time: the k-th on a port goes k steps later, a step being the period (so it stays
        # on a legal tick) or PORT_GAP t_clk without one. Each readout's phase is still fixed by its own reset time.
        # The slot is the readout's rank on its port (QickProgramV2._ro_slot()), so a readout always gets the same
        # offset, which its 't0' phase compensation (_t0_phase_comp()) assumes.
        step = prog._ro_slot_step()
        for ch, name in self.ros.items():
            k = prog._ro_slot(ch)
            self.macros.append(ConfigReadout(ch=ch, name=name, t=prog.cycles2us(cycles + k*step), tag=None))
            lengths.append(prog.pulses[name].get_length().maxval() + prog.cycles2us(k*step))
        # move the reference time to the end of the resets, rounded up to the grid
        length = int(np.ceil(np.round(prog.us2cycles(max(lengths), as_float=True), 6)))
        if grid.strict:
            length = -(-length//grid.period)*grid.period
        self.macros.append(Delay(t=prog.cycles2us(cycles + length), auto=False, tag=None))
        for m in self.macros:
            m.preprocess(prog)
        self.t_params = self.macros[-1].t_params

    def expand(self, prog):
        return self.macros

class _ListHandler(logging.Handler):
    # lab: keeps the text of warnings logged while a program compiles
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records = []
    def emit(self, record):
        try:
            self.records.append(record.getMessage())
        except Exception:
            pass

class TimeGrid:
    """Follows the absolute tProc time of every phase reset, and checks that each one is issued on a legal tick.

    On firmware with a time-sync period (the tProc parameter TIME_SYNC_PERIOD), time zero falls on a fixed point of the common period of the tProc, generator and readout clocks.
    A phase reset lands on a reproducible sample only if it is issued at an absolute tProc time (reference time + t) that is a multiple of that period.
    This class follows the reference time through the macro list during preprocessing and raises an error for any phase reset that is not on a legal tick, or whose time is not known at compile time.
    Nothing is moved: a program that breaks the rule is refused.

    If the period is 0 or 1 (no time-sync option), the class only records the times of the phase resets for phase_reset_times(), and never raises:
    if it fails on an unusual program it stops recording, and the compiled program is unaffected.
    """
    PHRST_BIT = 0b010000
    BRANCHES = {Label: 'label', Jump: 'jump', Call: 'call', CondJump: 'cond_jump'}

    def __init__(self, prog, period):
        self.prog = prog
        self.period = period
        # enforce the rule only if there is a period; otherwise just record
        self.strict = period > 1
        self.mod = period if self.strict else 1
        # reference time (cycles) in the first iteration of every loop, None if not known at compile time
        self.ref = 0
        self.why = None
        # open loops, innermost last
        self.loops = []
        # first label/jump/call, first phase reset, first change of the reference time that is not a known multiple of the period
        self.branch = None
        self.first_phrst = None
        self.off_grid = None
        # every phase reset seen, for phase_reset_times()
        self.resets = []
        # in recording-only mode: why recording stopped, if it did
        self.failed = None
        # lab: per output port, the loop context and absolute time of the last word, for the dispatch-rule check
        self.port_last = {}
        # lab: entries that will be dispatched late (strings), reported by finish()
        self.late_risks = []
        # lab: the last wait the core passes: {'t': absolute time it releases, 'cost': core clocks since then, 'what'}
        self.since_wait = None
        # lab: every lead the dispatch check computed (QickProgramV2.lab_settings()): dicts with 'kind', 'what',
        # 'lead' and 'needed' (t_clk), and 'loop' for entries at the top of a loop
        self.leads = []
        try:
            self.ratio = prog.tproccfg['f_time']/prog.tproccfg['f_core']
        except (KeyError, TypeError, ZeroDivisionError):
            self.ratio = None
        # lab: the program start holds the core like a wait that releases at time zero (the sweep registers, initialized
        # before the first macro, are added when preprocessing starts: start_cost())
        if self.ratio is not None:
            self.since_wait = {'t': 0, 'cost': START_CCLK - WAIT_RELEASE_CCLK, 'start': True}
        # lab: late entries among those the library added itself (an error: the user can't fix them)
        self.auto_late = []

    def _fmt(self, cycles):
        return "%d cycles (%.4f us)" % (cycles, self.prog.cycles2us(cycles))

    def _period_str(self):
        return "the time-sync period of %s" % (self._fmt(self.period))

    def _hint(self):
        prog = self.prog
        if not isinstance(prog, AveragerProgramV2):
            return ""
        hints = []
        if prog.align is not True and (prog.initial_delay is not None or prog.final_delay is not None):
            # nothing is padded unless asked
            hints.append("align=%s pads nothing; with align=True it pads initial_delay and final_delay so every "
                         "shot is a multiple of the period" % (prog.align))
        if prog.initial_delay is None:
            hints.append("with initial_delay=None, start the loops on the grid with delay_auto(..., align=True) in _initialize()")
        if prog.final_delay is None:
            hints.append("with final_delay=None, end the shot with delay_auto(..., align=True) so every shot is a multiple of the period")
        return (" In AveragerProgramV2: " + "; ".join(hints) + ".") if hints else ""

    def _raise(self, msg):
        if self.strict:
            raise RuntimeError(msg + self._hint())

    def _bad_step(self, raw):
        # first loop where a swept value (QickRawParam) steps by a non-multiple of the period
        for loop, steps in raw.steps.items():
            if steps['step'] % self.mod:
                return loop, steps['step']
        return None

    def has_phrst(self, pulse, gen_ch=None):
        return _has_phrst(self.prog, pulse, gen_ch)

    def next_tick(self, t):
        """The smallest time >= t (cycles, relative to the reference time) that is on the grid.
        Without a period, t itself."""
        if not self.strict:
            return t
        if self.ref is None:
            raise RuntimeError("can't place a phase reset on the grid: the absolute tProc time is not known at compile time (%s)" % (self.why))
        return -((-(self.ref + t))//self.period)*self.period - self.ref

    def set_unknown(self, why):
        self.ref = None
        self.why = why
        if self.off_grid is None: self.off_grid = why

    def shift(self, cycles, what):
        # cycles is an int or a stepped QickRawParam
        if isinstance(cycles, QickRawParam):
            bad = self._bad_step(cycles)
            if bad is not None:
                self.set_unknown("%s is swept in loop '%s' with step %d cycles, not a multiple of %d" % (what, bad[0], bad[1], self.period))
                return
            cycles = cycles.start
        if cycles % self.mod and self.off_grid is None:
            self.off_grid = "%s moves the reference time by %d cycles, not a multiple of %d" % (what, cycles, self.period)
        if self.ref is not None:
            self.ref += cycles

    def start_cost(self, cclk):
        # lab: core clocks spent before the first macro (sweep-register initialization)
        if self.since_wait is not None and self.since_wait.get('start') and not self.loops:
            self.since_wait['cost'] += cclk

    def open_loop(self, name, count):
        self._cost(1)
        # lab: 'head' = entries before the first wait in the loop body, with the core clocks from the top of the body
        self.loops.append({'name': name, 'count': count, 'ref0': self.ref, 'phrst': None,
                           'head': [], 'has_wait': False, 'cost': 0})

    def _cost(self, cclk):
        # lab: the core spends about cclk core clocks on the macro just observed
        if self.since_wait is not None:
            self.since_wait['cost'] += cclk
        for l in self.loops:
            l['cost'] += cclk

    def _lead(self, t_abs, cost):
        # lab: t_clk between the moment the core pushes an entry and its time, if the core was held by the last wait
        return t_abs - self.since_wait['t'] - int(np.ceil(self.ratio*(WAIT_RELEASE_CCLK + cost)))

    def _late_text(self, lead):
        # in simulation an entry pushed `lead` t_clk before its time leaves about 6 - lead t_clk late (lead < 6)
        when = ("%d cycles before its time" % lead) if lead >= 0 else ("%d cycles after its time" % -lead)
        late = 6 - lead
        if late > 0:
            return "%s, where %d are needed, so it will be dispatched about %d cycles (%.3f us) late" % (when, LATE_LEAD, late, self.prog.cycles2us(late))
        return "%s, where %d are needed, so it may be dispatched late" % (when, LATE_LEAD)

    def wait(self, t):
        """Lab: a wait releases the core at reference + t (cycles; int or QickRawParam; None if unknown)."""
        for l in self.loops:
            l['has_wait'] = True
        if isinstance(t, QickRawParam):
            t = t.maxval()
        if self.ref is None or self.ratio is None or not isinstance(t, Integral):
            self.since_wait = None
        else:
            self.since_wait = {'t': self.ref + int(t), 'cost': 0}

    def _close_loop_lead(self, loop, body):
        # lab: in every iteration after the first, the entries at the top of the body are pushed only after the
        # wait in the previous iteration releases the core, plus the rest of the body and the jump back
        sw = self.since_wait
        if sw is None:
            return
        if loop['count'] > 1 and loop['has_wait'] and body is not None:
            for t_abs, cost, what in loop['head']:
                lead = self._lead(t_abs + body, sw['cost'] + LOOP_JUMP_CCLK + cost)
                self.leads.append({'kind': 'loop_top', 'loop': loop['name'], 'what': what, 'lead': lead, 'needed': LATE_LEAD})
                if lead < LATE_LEAD:
                    self.late_risks.append("%s is at the top of loop '%s', after the wait at the end of the previous iteration; in every iteration after the first "
                            "the core pushes it about %s. "
                            "Give it at least %.3f us more between that wait and its time (e.g. a larger final_delay, or a later time in the shot)."
                            % (what, loop['name'], self._late_text(lead), self.prog.cycles2us(LATE_LEAD - lead)))
        sw['cost'] += LOOP_EXIT_CCLK
        if body is not None:
            sw['t'] += (loop['count'] - 1)*body
        else:
            self.since_wait = None

    def close_loop(self):
        loop = self.loops.pop()
        body = None
        if self.ref is not None and loop['ref0'] is not None:
            body = self.ref - loop['ref0']
        try:
            self._close_loop_lead(loop, body)
        except Exception:
            self.since_wait = None
        if loop['count'] > 1 and loop['phrst'] is not None:
            if body is None:
                self._raise("%s has a phase reset inside loop '%s', and the time taken by one iteration of that loop is not known at compile time (%s), so the reset would not be on a legal tick in later iterations."
                        % (loop['phrst'], loop['name'], self.why))
            elif body % self.mod:
                self._raise("%s has a phase reset inside loop '%s', and one iteration of that loop moves the reference time by %s, which is not a multiple of %s; the reset would land on a different tick in each iteration. "
                        "Make the loop body a multiple of the period, e.g. with delay_auto(..., align=True)."
                        % (loop['phrst'], loop['name'], self._fmt(body), self._period_str()))
        if body is not None:
            self.ref = loop['ref0'] + loop['count']*body

    def check(self, what, t, chname, ch, auto=False):
        # what: description of the instruction; t: its time relative to the reference, int or QickRawParam (cycles)
        # auto: a phase_ref reset added by the library at T0 (on a legal tick, before any branch or loop): recorded only
        if not auto:
            for loop in self.loops:
                if loop['phrst'] is None: loop['phrst'] = what
            if self.first_phrst is None: self.first_phrst = what
        swept = isinstance(t, QickRawParam)
        t0 = t.start if swept else t
        t_abs = None if self.ref is None else self.ref + t0
        self.resets.append({'what': what, chname: ch, 't': t0, 'swept': swept,
                            'cycles': t_abs, 'us': None if t_abs is None else self.prog.cycles2us(t_abs),
                            'loops': [l['name'] for l in self.loops],
                            'by': 'library (phase_ref t0)' if auto else getattr(self, '_by', 'program'),
                            'on_grid': None if not self.strict else (t_abs is not None and t_abs % self.period == 0 and (not swept or self._bad_step(t) is None))})
        if t_abs is None:
            self._raise("%s has a phase reset, but its absolute tProc time is not known at compile time: %s." % (what, self.why))
            return
        if swept:
            bad = self._bad_step(t)
            if bad is not None:
                self._raise("%s has a phase reset, and its time is swept in loop '%s' with step %d cycles, which is not a multiple of %s."
                        % (what, bad[0], bad[1], self._period_str()))
        off = t_abs % self.mod
        if off:
            lo = t_abs - off
            hi = lo + self.period
            loopnote = " (first iteration of loops %s)" % ([l['name'] for l in self.loops]) if self.loops else ""
            self._raise("%s has a phase reset at tProc time %s after time zero%s, which is not a multiple of %s. "
                    "The nearest legal times are %.4f us and %.4f us after time zero, i.e. t=%.4f us or t=%.4f us for this instruction "
                    "(the reference time is %s). round_up_to_sync_tick() rounds a time up to the grid, and reset_phases() picks a legal tick for you."
                    % (what, self._fmt(t_abs), loopnote, self._period_str(),
                       self.prog.cycles2us(lo), self.prog.cycles2us(hi),
                       self.prog.cycles2us(t0-off), self.prog.cycles2us(t0-off+self.period), self._fmt(self.ref)))

    def _t0_check(self, macro, kind, what):
        # lab: nothing may be sent to a 't0' channel before its automatic phase reset has been issued
        guard = getattr(self.prog, '_t0_guard', {}).get((kind, macro.ch))
        if guard is None or getattr(macro, '_phase_ref', False) or self.ref is None:
            return
        t = self._raw(macro.t_regs['t'])
        if isinstance(t, QickRawParam):
            t = t.start
        if isinstance(t, Integral) and self.ref + t < guard[0]:
            raise RuntimeError("%s is at tProc time %d cycles, before %s (phase_ref 't0', T0 = %d cycles); start it at %d cycles or later "
                    "(e.g. a delay() before it), or declare the channel with phase_ref='free'"
                    % (what, self.ref + t, guard[1], self.prog._phase_refs['t0'], guard[0]))

    def _raw(self, t_reg):
        # the time of a timed macro, as an int or a stepped QickRawParam
        if isinstance(t_reg, str):
            return self.prog.reg_dict[t_reg].init
        return t_reg

    def port_entry(self, port, t, what, nwords):
        """Lab: check one timed entry (nwords words from time t, relative to the reference) on an output port
        against the dispatch rules (LATE_LEAD, PORT_GAP). Only times known at compile time are checked, and only
        the first iteration of loops; this never raises."""
        try:
            if isinstance(t, QickRawParam):
                t = t.start
            if self.ref is None or not isinstance(t, Integral):
                self.port_last.pop(port, None)
                return
            t_abs = self.ref + int(t)
            ctx = tuple(id(l) for l in self.loops)
            if self.since_wait is not None:
                lead = self._lead(t_abs, self.since_wait['cost'])
                start = self.since_wait.get('start', False)
                self.leads.append({'kind': 'start' if start else 'after_wait', 'what': what, 'lead': lead, 'needed': LATE_LEAD})
                if lead < LATE_LEAD:
                    if start:
                        self.late_risks.append("%s is at tProc time %d cycles after time zero; the core reaches it only after the program "
                                "start and the instructions before it, and pushes it about %s. Put it at least %.3f us later "
                                "(initial_delay, or a delay() before it)."
                                % (what, t_abs, self._late_text(lead), self.prog.cycles2us(LATE_LEAD - lead)))
                    else:
                        self.late_risks.append("%s is at tProc time %d cycles, %d cycles after a wait releases the core; the core pushes it about %s. "
                                "Put it at least %.3f us later."
                                % (what, t_abs, t_abs - self.since_wait['t'], self._late_text(lead), self.prog.cycles2us(LATE_LEAD - lead)))
            for l in self.loops:
                if not l['has_wait']:
                    l['head'].append((t_abs, l['cost'], what))
            prev = self.port_last.get(port)
            if prev is not None and prev[0] == ctx and t_abs - prev[1] < PORT_GAP:
                self.late_risks.append("%s is at tProc time %d cycles, %d cycles after %s on the same tProc output port (%s %d); a port dispatches "
                        "at most one entry every %d cycles, so it will be dispatched late." % (what, t_abs, t_abs - prev[1], prev[2], port[0], port[1], PORT_GAP))
            gap = self.prog._word_gap() or PORT_GAP
            self.port_last[port] = (ctx, t_abs + (nwords - 1)*gap, what)
        except Exception:
            self.port_last.pop(port, None)

    def observe(self, macro):
        """Update the state after a macro has been preprocessed."""
        n0 = len(self.late_risks)
        try:
            self._observe_checked(macro)
        finally:
            if getattr(macro, '_phase_ref', False) and len(self.late_risks) > n0:
                self.auto_late.extend(self.late_risks[n0:])

    def _observe_checked(self, macro):
        if self.strict:
            self._observe(macro)
        elif self.failed is None:
            try:
                self._observe(macro)
            except Exception as e:
                self.failed = "%s while processing %s" % (repr(e), macro)

    def _observe(self, macro):
        self._observe1(macro)
        # lab: the core time the macro takes (estimate; see WAIT_RELEASE_CCLK)
        if isinstance(macro, (Pulse, ConfigReadout)):
            try:
                self._cost(WPORT_CCLK*len(self.prog.pulses[macro.name].get_wavenames()))
            except Exception:
                self._cost(WPORT_CCLK)
        elif isinstance(macro, Trigger):
            self._cost(2)
        elif not isinstance(macro, (ResetPhases, OpenLoop, CloseLoop, Wait, Label)):
            self._cost(1)

    def _observe1(self, macro):
        prog = self.prog
        if isinstance(macro, ResetPhases):
            self._by = 'reset_phases()'
            try:
                for m in macro.macros:
                    self._observe(m)
            finally:
                self._by = 'program'
        elif isinstance(macro, OpenLoop):
            self.open_loop(macro.name, macro.n)
        elif isinstance(macro, CloseLoop):
            self.close_loop()
        elif isinstance(macro, Delay):
            if macro.t_regs['t'] is not None:
                what = "delay_auto()" if macro.auto else "delay()"
                if macro.tag is not None: what += " (tag '%s')" % (macro.tag)
                self.shift(self._raw(macro.t_regs['t']), what)
        elif isinstance(macro, Resync):
            self.set_unknown("resync() adds a delay that is computed at run time")
        elif isinstance(macro, Wait):
            self.wait(None if macro.t_regs.get('t') is None else self._raw(macro.t_regs['t']))
        elif isinstance(macro, Pulse):
            self._t0_check(macro, 'gen', "pulse '%s' on gen %d" % (macro.name, macro.ch))
            if self.has_phrst(prog.pulses[macro.name], gen_ch=macro.ch):
                self.check("pulse '%s' on gen %d" % (macro.name, macro.ch), self._raw(macro.t_regs['t']), 'gen', macro.ch,
                        auto=getattr(macro, '_phase_ref', False))
            self.port_entry(('wave port', prog.soccfg['gens'][macro.ch]['tproc_ch']), self._raw(macro.t_regs['t']),
                    "pulse '%s' on gen %d" % (macro.name, macro.ch), len(prog.pulses[macro.name].get_wavenames()))
        elif isinstance(macro, ConfigReadout):
            self._t0_check(macro, 'ro', "readout config '%s' on readout %d" % (macro.name, macro.ch))
            if self.has_phrst(prog.pulses[macro.name]):
                self.check("readout config '%s' on readout %d" % (macro.name, macro.ch), self._raw(macro.t_regs['t']), 'ro', macro.ch,
                        auto=getattr(macro, '_phase_ref', False))
            self.port_entry(('wave port', prog.soccfg['readouts'][macro.ch]['tproc_ctrl']), self._raw(macro.t_regs['t']),
                    "readout config '%s' on readout %d" % (macro.name, macro.ch), len(prog.pulses[macro.name].get_wavenames()))
        elif type(macro) in self.BRANCHES:
            if self.branch is None: self.branch = "%s('%s')" % (self.BRANCHES[type(macro)], macro.label)
        elif isinstance(macro, AsmInst):
            inst = macro.inst
            if inst.get('CMD') == 'TIME':
                lit = inst.get('LIT')
                try:
                    if inst.get('C_OP') != 'inc_ref' or lit is None or 'R1' in inst:
                        raise ValueError
                    self.shift(int(str(lit).lstrip('#')), "a TIME inc_ref instruction")
                except ValueError:
                    self.set_unknown("a TIME %s instruction (%s) sets or moves the time at run time" % (inst.get('C_OP'), inst))
            elif inst.get('CMD') in ['JUMP', 'CALL', 'RET']:
                if self.branch is None: self.branch = "%s instruction" % (inst.get('CMD'))

    def finish(self):
        """Check the whole program, after all macros have been observed."""
        # with labels, jumps or calls the macro list is not the order of execution
        # the reference time is then on the grid at every point only if every change to it is a multiple of the period
        if self.branch is not None and self.first_phrst is not None and self.off_grid is not None:
            self._raise("%s has a phase reset, and the program uses %s, so the library can't follow the time along every path. "
                    "That is allowed only if every change of the reference time is a multiple of %s, but %s."
                    % (self.first_phrst, self.branch, self._period_str(), self.off_grid))

class AsmV2:
    """A list of tProc v2 assembly instructions.
    You can think of this as a code snippet that you can insert in a program.
    """

    def __init__(self, *args, **kwargs):
        # this also gets reset in _init_declarations, but that's OK
        self.macro_list = []

        # pass through any init arguments
        super().__init__(*args, **kwargs)

    # start of ASM code
    def append_macro(self, macro):
        """Add a macro to the program's macro list.

        Parameters
        ----------
        macro : Macro
            macro to be added
        """
        self.macro_list.append(macro)

    def extend_macros(self, asm):
        """Append all the given instructions onto this list of instructions.
        Named by analogy to Python list.extend().

        Parameters
        ----------
        asm : AsmV2
            instruction list to append
        """
        self.macro_list.extend(asm.macro_list)

    def asm_inst(self, inst, addr_inc=1):
        """Add a macro-wrapped ASM instruction to the program's macro list.
        If you are mixing ASM and macros (you probably are), this is what you want to use.

        Parameters
        ----------
        inst : dict
            ASM instruction in dictionary format
        addr_inc : int
            number of machine-code words this instruction will occupy. Only used for WAIT.
        """
        self.append_macro(AsmInst(inst=inst, addr_inc=addr_inc))

    # low-level macros

    def label(self, label):
        """Apply the specified label to the next instruction.
        If the next instruction is a macro that expands to multiple ASM instructions, the label goes on the first ASM instruction.
        That's what you want.

        Parameters
        ----------
        label : str
            label to be applied
        """
        self.append_macro(Label(label=label))

    def nop(self):
        """Do a NOP instruction.
        This is a no-op - it doesn't do anything except waste a tProcessor cycle.
        """
        self.asm_inst({'CMD': 'NOP'})

    def end(self):
        """Do an END instruction, which will end execution.
        This is implemented as an infinite loop (the v2 doesn't really have an "end" state).
        """
        self.append_macro(End())

    def jump(self, label):
        """Do a JUMP instruction, jumping to the location of the specified label.
        """
        self.append_macro(Jump(label=label))

    def call(self, label):
        """Do a CALL instruction, storing the current program counter and jumping to the location of the specified label.
        The next RET instruction will cause the program to jump back to the CALL.
        This is used to call subroutines, where a subroutine is defined as a block of code starting with a label and ending with a RET.
        """
        self.append_macro(Call(label=label))

    def ret(self):
        """Do a RET instruction, returning from a CALL.
        """
        self.asm_inst({'CMD': 'RET'})

    def set_ext_counter(self, addr=1, val=0):
        """Set one of the externally readable registers.
        This is usually used to initialize the shot counter.

        Parameters
        ----------
        addr : int
            register number, 1 or 2
        val : int
            value to write (signed 32-bit)
        """
        # initialize the data counter
        reg = {1:'s_core_w1', 2:'s_core_w2'}[addr]
        self.write_reg(dst=reg, src=val)

    def inc_ext_counter(self, addr=1, val=1):
        """Increment one of the externally readable registers.
        This is usually used to increment the shot counter.

        Parameters
        ----------
        addr : int
            register number, 1 or 2
        val : int
            value to add (signed 32-bit)
        """
        # increment the data counter
        reg = {1:'s_core_w1', 2:'s_core_w2'}[addr]
        self.inc_reg(dst=reg, src=val)

    # register operations

    def write_reg(self, dst, src):
        """Write to a register.

        Parameters
        ----------
        dst : str
            Name of destination register
        src : int or str
            Literal value, or name of source register
        """
        self.append_macro(WriteReg(dst=dst, src=src))

    def inc_reg(self, dst, src):
        """Increment a register.

        Parameters
        ----------
        dst : str
            Name of destination register
        src : int or str
            Literal value, or name of source register
        """
        self.append_macro(IncReg(dst=dst, src=src))

    def read_wmem(self, name):
        """Copy a waveform from waveform memory to waveform registers.
        This is usually used in combination with write_wmem() to make changes to a waveform.
        You will usually get the waveform name using QickProgramV2.list_pulse_waveforms().

        Parameters
        ----------
        name : str
            Waveform name
        """
        self.append_macro(ReadWmem(name=name))

    def write_wmem(self, name):
        """Copy a waveform from waveform registers to waveform memory.
        This is usually used in combination with read_wmem() to make changes to a waveform.
        You will usually get the waveform name using QickProgramV2.list_pulse_waveforms().

        Parameters
        ----------
        name : str
            Waveform name
        """
        self.append_macro(WriteWmem(name=name))

    def read_dmem(self, dst, addr):
        """Copy a number from data memory to a register.
        The memory address can be specified as an int or a register.

        Parameters
        ----------
        dst : str
            Name of destination register
        addr : int or str
            Literal address, or name of register
        """
        self.append_macro(ReadDmem(dst=dst, addr=addr))

    def write_dmem(self, addr, src):
        """Copy a number into data memory.
        Both the value and the memory address can be specified as an int or a register.

        Parameters
        ----------
        addr : int or str
            Literal address, or name of register
        src : int or str
            Literal value, or name of source register
        """
        self.append_macro(WriteDmem(addr=addr, src=src))

    # feedback and branching

    def read_input(self, ro_ch):
        """Read an accumulated I/Q value from one of the tProc inputs.
        The readout must have already pushed the value into the input, otherwise you will get a stale value.
        The value you read gets stored in two special registers (s_port_l/s_port_h or I/Q) until you are ready to use it.
        Parameters
        ----------
        ro_ch : int
            readout channel (index in 'readouts' list)
        """
        self.append_macro(ReadInput(ro_ch=ro_ch))

    def cond_jump(self, label, arg1, test, op=None, arg2=None):
        """Do a conditional jump (do a test, then jump if the test passes).
        A test is done by executing an operation on two operands and testing the resulting value.
        If val2 and reg2 are both None, the test will just use reg1, no operation.

        Parameters
        ----------
        label : str
            the label to jump to
        arg1 : str
            the name of the register for operand 1
        test: str
            the name of the test: 1/0 (always/never), Z/NZ (==0/!=0), S/NS (<0/>=0), F/NF (external flag)
        op : str
            the name of the operation: +, -, AND (bitwise AND, &), or ASR (shift-right, >>)
        arg2 : int or str
            24-bit signed value or register name for operand 2
        """
        self.append_macro(CondJump(label=label, arg1=arg1, test=test, op=op, arg2=arg2))

    def read_and_jump(self, ro_ch, component, threshold, test, label):
        """Read an input I/Q value and jump based on a threshold.
        This just combines read_input() and cond_jump().
        As noted in read_input(), you must be sure your readout has already completed.

        Parameters
        ----------
        ro_ch : int
            readout channel (index in 'readouts' list)
        component : str
            I or Q
        threshold : int or str
            24-bit signed value or register name
        test: str
            ">=" or "<"
        label : str
            the label to jump to
        """
        test = {'>=':'NS', '<':'S'}[test]
        reg = {'I':'s_port_l', 'Q':'s_port_h'}[component]
        self.read_input(ro_ch)
        self.cond_jump(label=label, arg1=reg, op='-', test=test, arg2=threshold)

    # loops

    def open_loop(self, n, name=None):
        """Start a loop.
        This will use a register.
        If you're using AveragerProgramV2, you should use add_loop() instead.

        Parameters
        ----------
        n : int
            number of iterations
        name : str
            number of iterations
        """
        self.append_macro(OpenLoop(n=n, name=name))

    def close_loop(self):
        """End whatever loop you're in.
        This will increment whatever sweeps are tied to this loop.
        """
        self.append_macro(CloseLoop())

    # timeline management

    def delay(self, t, tag=None, align=False):
        """Increment the reference time.
        This will have the effect of delaying all timed instructions executed after this one.

        Parameters
        ----------
        t : float or QickParam
            time (us)
        tag: str
            arbitrary name for use with get_time_param()
        align : bool
            On firmware with a time-sync period (see time_sync_period_us()), lengthen the delay so the reference time after it is on the grid
            (if the absolute time is not known at compile time, round the delay up to a multiple of the period).
            A swept delay is replaced by its max value. No effect on other firmware.
        """
        # align is only stored if set, so programs that don't use it print as before
        self.append_macro(Delay(t=t, auto=False, tag=tag, **({'align': True} if align else {})))

    def delay_auto(self, t=0, gens=True, ros=True, tag=None, align=False):
        """Set the reference time to the end of the last pulse/readout, plus the specified value.
        You can select whether this accounts for pulses, readout windows, or both.

        Parameters
        ----------
        t : float or QickParam
            time (us)
        gens : bool
            check the ends of generator pulses
        ros : bool
            check the ends of readout windows
        tag: str
            arbitrary name for use with get_time_param()
        align : bool
            On firmware with a time-sync period (see time_sync_period_us()), lengthen the delay so the reference time after it is on the grid
            (if the absolute time is not known at compile time, round the delay up to a multiple of the period).
            A swept delay is replaced by its max value. No effect on other firmware.
        """
        # align is only stored if set, so programs that don't use it print as before
        self.append_macro(Delay(t=t, auto=True, gens=gens, ros=ros, tag=tag, **({'align': True} if align else {})))

    def wait(self, t, tag=None):
        """Pause tProc execution until the time reaches the specified value, relative to the reference time.

        Parameters
        ----------
        t : float
            time (us)
        tag: str
            arbitrary name for use with get_time_param()
        """
        self.append_macro(Wait(t=t, auto=False, tag=tag, no_warn=False))

    def wait_auto(self, t=0, gens=False, ros=True, tag=None, no_warn=False):
        """Pause tProc execution until the time reaches the specified value, relative to the end of the last pulse/readout.
        You can select whether this accounts for pulses, readout windows, or both.

        Parameters
        ----------
        t : float
            time (us)
        gens : bool
            check the ends of generator pulses
        ros : bool
            check the ends of readout windows
        tag: str
            arbitrary name for use with get_time_param()
        no_warn : bool
            don't warn if the "auto" logic results in a swept wait which gets rounded up to a scalar
        """
        self.append_macro(Wait(t=t, auto=True, gens=gens, ros=ros, tag=tag, no_warn=no_warn))

    def resync(self, t=0.05, tag=None):
        """Apply the appropriate delay to create some slack between the execution and reference times.
        In other words, increment the reference time to ensure it exceeds the execution time by at least t.
        This will never decrement the reference time, so if the slack already exceeded t it won't change.

        This is useful if your program waits for external input for an unknown time.
        Without resyncing, you run the risk that you will run out of slack and your future timed instructions will pile up on each other.

        Cautions:

        * The appropriate delay is computed at execution time, so it is not generally possible to determine at compile time how much delay will be added.
        * The amount of delay added will fluctuate by tens of ns.
        * If t=0, you will probably end up with a small negative slack due to this macro's execution time. Better to keep t positive (the default is safe).

        If you know (or can put an upper bound on) how long your program waits, you may prefer to use delay().

        Parameters
        ----------
        t : float or QickParam
            time (us)
        tag: str
            arbitrary name for use with get_time_param()
        """
        self.append_macro(Resync(t=t, tag=tag))

    # pulses and triggers
    def pulse(self, ch, name, t=0, tag=None):
        """Play a pulse.

        Parameters
        ----------
        ch : int
            generator channel (index in 'gens' list)
        name : str
            pulse name (as used in add_pulse())
            If you use the special name "dummypulse", a zero-gain pulse will be added for you, for stopping periodic pulses from repeating.
        t : float, QickParam, or "auto"
            time (us), or the end of the last pulse on this generator
        tag: str
            arbitrary name for use with get_time_param()
        """
        if name=='dummypulse' and name not in self.pulses:
            gen_chs = [i for i, chmgr in enumerate(self._gen_mgrs) if isinstance(chmgr, StandardGenManager)]
            self.add_raw_pulse("dummypulse", ["dummy"], gen_ch=gen_chs)
        self.append_macro(Pulse(ch=ch, name=name, t=t, tag=tag))

    def send_readoutconfig(self, ch, name, t=0, tag=None):
        """Send a previously defined readout config to a readout.

        Parameters
        ----------
        ch : int
            readout channel (index in 'readouts' list)
        name : str
            config name (as used in add_readoutconfig())
        t : float or QickParam
            time (us)
        tag: str
            arbitrary name for use with get_time_param()
        """
        self.append_macro(ConfigReadout(ch=ch, name=name, t=t, tag=tag))

    def reset_phases(self, gens=None, ros=None, t=None):
        """Reset the phase of generators and readouts, all at the same time.
        The usual place for this is the start of the body of a program: self.reset_phases().

        On firmware with a time-sync period (see time_sync_period_us()), the resets are issued on a legal tick:
        an absolute tProc time that is a multiple of the period. Only the resets are constrained; nothing else is.
        On other firmware they are issued at the time given (or as soon as the channels are free), with no rounding.

        A reset zeroes the time counter from which the generator or readout computes the phase of every later pulse or config,
        so pulses and readout configs sent later, without phrst, keep the reset.
        Generators get the built-in "phrst" waveform: zero output for 3 fabric cycles.
        A readout gets a copy of its readout config with phrst set (named "<config>_phrst", made once),
        so its frequency and phase stay as configured; the readout keeps that config until you send another.

        Afterwards the reference time is moved to the end of the resets, so t=0 is free on every reset channel.
        With a period it is rounded up to the next legal tick (at most one period later), so a loop or shot made of
        resets and delays that are multiples of the period stays on the grid, and round_up_to_sync_tick() gives legal times after it.

        Parameters
        ----------
        gens : None, int or list of int
            Generator channels (index in 'gens' list).
            None: every declared generator that supports phase reset (others are skipped).
            [] for none.
        ros : None, list of int, or dict
            Readout channels (index in 'readouts' list).
            None: every declared tProc-configured readout that has a readout config (others are skipped).
            A list resets those readouts, each of which must have exactly one readout config.
            A dict {channel: config name} says which config to copy, for a readout with several.
            [] for none.
        t : float or None
            Time (us) relative to the reference time; rounded up to the next legal tick if there is a period.
            If None, the earliest (legal) time at which the reset generators have finished their pulses and the reset readouts their windows.
        """
        if gens is None:
            # every declared generator that can be reset
            gens = []
            for ch in self.gen_chs:
                try:
                    self._gen_mgrs[ch].check_phrst()
                    gens.append(ch)
                except RuntimeError:
                    pass
        else:
            gens = [gens] if isinstance(gens, Number) else list(gens)
            for ch in gens:
                if ch not in self.gen_chs:
                    raise RuntimeError("reset_phases() on generator %d, but only generators %s are declared" % (ch, list(self.gen_chs.keys())))
                self._gen_mgrs[ch].check_phrst()
        if ros is None:
            # every declared tProc-configured readout with a readout config
            ros = {ch: None for ch in self.ro_chs if self._ro_mgrs[ch] is not None and self._ro_configs(ch)}
        elif isinstance(ros, Number):
            ros = {ros: None}
        elif not isinstance(ros, dict):
            ros = {ch: None for ch in ros}
        ros = {ch: self._ro_reset_config(ch, name) for ch, name in ros.items()}
        if not gens and not ros:
            raise RuntimeError("reset_phases(): no generator or readout to reset")
        for ch in gens:
            name = "phrst_gen%d" % (ch)
            if name not in self.pulses:
                self.add_raw_pulse(name, ["phrst"], gen_ch=ch)
        self.append_macro(ResetPhases(gens=gens, ros=ros, t=t))

    def _ro_configs(self, ch):
        # names of the readout configs defined with add_readoutconfig() for this readout, not counting reset copies
        names = []
        for name, pulse in self.pulses.items():
            if not isinstance(pulse.ch_mgr, ReadoutManager) or not pulse.params or hasattr(pulse, 'phrst_of'):
                continue
            chs = [c for x in pulse.ro_chs for c in (x if isinstance(x, list) else [x])]
            if ch in chs:
                names.append(name)
        return names

    def _ro_reset_config(self, ch, name=None):
        # the name of a readout config for this readout with phrst set, making a copy of its config if needed
        if ch not in self.ro_chs:
            raise RuntimeError("reset_phases() on readout %d, but only readouts %s are declared" % (ch, list(self.ro_chs.keys())))
        if self._ro_mgrs[ch] is None:
            raise RuntimeError("readout %d is not configured by the tProc, so reset_phases() can't reset its phase" % (ch))
        if name is None:
            names = self._ro_configs(ch)
            if not names:
                raise RuntimeError("reset_phases(): readout %d has no readout config to copy; define one with add_readoutconfig()" % (ch))
            if len(names) > 1:
                raise RuntimeError("reset_phases(): readout %d has several readout configs %s; say which one to use with ros={%d: name}" % (ch, names, ch))
            name = names[0]
        elif name not in self.pulses:
            raise RuntimeError("reset_phases() on readout %d with readout config %s, which isn't defined" % (ch, name))
        pulse = self.pulses[name]
        if _has_phrst(self, pulse):
            return name
        copyname = name + "_phrst"
        if copyname not in self.pulses:
            params = copy.deepcopy(pulse.params)
            params['phrst'] = 1
            chs = [c for x in pulse.ro_chs for c in (x if isinstance(x, list) else [x])]
            self.add_readoutconfig(ch=chs[0] if len(chs) == 1 else chs, name=copyname, **params)
            self.pulses[copyname].phrst_of = name
        return copyname

    def trigger(self, ros=None, tts=None, pins=None, t=0, width=None, ddr4=False, mr=False, tag=None):
        """Pulse readout triggers and output pins.

        Parameters
        ----------
        ros : list of int
            Readout channels to trigger (index in 'readouts' list).
        tts : list of int
            Time tagger blocks to arm (index in 'time_taggers' list).
            Note that the time tagger captures data only for the duration of the arm signal;
            you must therefore pay attention to the `width` parameter.
            This differs from the other readouts and buffers, which don't care about the width of the trigger pulse.
        pins : list of int
            Output pins to trigger (index in output pins list in QickConfig printout).
        t : float, QickParam, or None
            Time (us).
            If None, the current value of the time register (s_out_time) will be used;
            in this case, the channel timestamps will not be updated.
        width : float or QickParam
            Pulse width (us), default of 10 cycles of the tProc timing clock.
        ddr4 : bool
            Trigger the DDR4 buffer.
        mr : bool
            Trigger the MR buffer.
        tag: str
            arbitrary name for use with get_time_param()
        """
        self.append_macro(Trigger(ros=ros, tts=tts, pins=pins, t=t, width=width, ddr4=ddr4, mr=mr, tag=tag))


class AbsRegisterManager(ABC):
    """Generic class for managing registers that will be written to a tProc-controlled block (signal generator or readout).
    """
    def __init__(self, prog, chcfg, ch_name):
        self.prog = prog
        # the soccfg for this generator/readout
        self.chcfg = chcfg
        # the name of this block (for messages)
        self.ch_name = ch_name
        # the following will be set by subclass:
        # the tProc output channel that connects to this block
        self.tproc_ch = None
        # if a tProc mux is used, the mux channel that connects to this block
        self.tmux_ch = None
        # the clock frequency to use for converting time units
        self.f_clk = None

    def make_pulse(self, kwargs):
        """Set pulse parameters.
        This is called by QickProgramV2.add_pulse().

        Parameters
        ----------
        kwargs : dict
            Parameter values
        """
        # check the final param set for validity, and convert param types as needed
        pulse_params = self.check_params(kwargs)
        return self.params2pulse(pulse_params)

    @abstractmethod
    def check_params(self, params) -> tuple[dict, list]:
        ...

    @abstractmethod
    def params2pulse(self, params) -> QickPulse:
        ...

    def cfg2reg(self, outsel, mode, stdysel, phrst):
        """Creates generator config register value, by setting flags.
        The bit ordering here is the one expected by the input to sg_translator.
        The translator will remap the bits to whatever the peripheral expects.

        Parameters
        ----------
        outsel : str
            Selects the output source. The output is complex. Tables define envelopes for I and Q.
            The default is "product".

            * If "product", the output is the product of table and DDS.

            * If "dds", the output is the DDS only.

            * If "input", the output is from the table for the real part, and zeros for the imaginary part.

            * If "zero", the output is always zero.

        mode : str
            Selects whether the output is "oneshot" or "periodic". The default is "oneshot".

        stdysel : str
            Selects what value is output continuously by the signal generator after the generation of a waveform.
            The default is "zero".

            * If "last", it is the last calculated sample of the waveform.

            * If "zero", it is a zero value.

        phrst : int
            If 1, it resets the phase coherent accumulator. The default is 0.

        Returns
        -------
        int
            Compiled mode code in binary
        """
        if outsel is None: outsel = "product"
        if mode is None: mode = "oneshot"
        if stdysel is None: stdysel = "zero"
        if phrst is None: phrst = 0
        outsel_reg = {"product": 0, "dds": 1, "input": 2, "zero": 3}[outsel]
        mode_reg = {"oneshot": 0, "periodic": 1}[mode]
        stdysel_reg = {"last": 0, "zero": 1}[stdysel]

        cfgreg = phrst*0b010000 + stdysel_reg*0b01000 + mode_reg*0b00100 + outsel_reg
        if self.tmux_ch is not None:
            cfgreg += (self.tmux_ch << 8)
        return cfgreg

class AbsGenManager(AbsRegisterManager):
    """Manages the envelope and pulse information for a signal generator channel.
    """
    PARAMS_REQUIRED = {}
    PARAMS_OPTIONAL = {}
    PARAMS_NUMERIC = []
    # generators that support phase reset
    PHRST_GENS = ['axis_signal_gen_v6', 'axis_sg_b_v1', 'axis_sg_int4_v1', 'axis_sg_int4_v2']

    def check_phrst(self):
        """Raise the same errors as add_pulse(..., phrst=1) if this generator can't do a phase reset."""
        if self.chcfg['type'] not in self.PHRST_GENS:
            raise RuntimeError("phrst not supported for %s, only for %s" % (self.chcfg['type'], self.PHRST_GENS))
        if not self.chcfg['has_dds']:
            raise RuntimeError("gen %d has a pulse with phrst, but this generator has no DDS" % (self.ch))

    def __init__(self, prog, gen_ch):
        self.ch = gen_ch
        chcfg = prog.soccfg['gens'][gen_ch]
        super().__init__(prog, chcfg, "generator %d"%(gen_ch))
        self.tproc_ch = chcfg['tproc_ch']
        self.tmux_ch = chcfg.get('tmux_ch') # default to None if undefined
        self.f_clk = chcfg['f_fabric']

        # dictionary of defined envelopes
        self.envelopes = prog.envelopes[gen_ch]['envs']

        # a hashable value that can be used to check whether different generators are of the same type+configuration
        self.cfg_hash = (self.chcfg['type'], self.chcfg['fs'])

    def param_hash(self, params):
        """Returns a hashable value that can be used to check whether the same set of parameters will result in the same pulse definition on different generators.
        """
        return None

    def check_params(self, params):
        """Check whether the parameters defined for a pulse are supported and sufficient for this generator and pulse type.
        Raise an exception if there is a problem.

        Parameters
        ----------
        params : dict
            Parameter values

        Returns
        -------
        dict
            Parameter dictionary to be stored with the pulse.
            Scalar numeric parameters are converted to QickParam, QickParams are copied.
        """
        style = params['style']
        check_keys(params.keys(), self.PARAMS_REQUIRED[style], self.PARAMS_OPTIONAL[style])

        pulse_params = {}
        for k,v in params.items():
            if k in self.PARAMS_NUMERIC and not isinstance(v, QickParam):
                pulse_params[k] = QickParam(start=v, spans={})
            else:
                pulse_params[k] = copy.copy(v)
        return pulse_params

class StandardGenManager(AbsGenManager):
    """Manager for the full-speed and interpolated signal generators.
    """
    PARAMS_REQUIRED = {'const': ['style', 'freq', 'phase', 'gain', 'length'],
            'arb': ['style', 'freq', 'phase', 'gain', 'envelope'],
            'flat_top': ['style', 'freq', 'phase', 'gain', 'length', 'envelope']}
    PARAMS_OPTIONAL = {'const': ['ro_ch', 'phrst', 'stdysel', 'mode'],
            'arb': ['ro_ch', 'phrst', 'stdysel', 'mode', 'outsel'],
            'flat_top': ['ro_ch', 'phrst', 'stdysel']}
    PARAMS_NUMERIC = ['freq', 'phase', 'gain', 'length']

    def param_hash(self, params):
        """Returns a hashable value that can be used to check whether the same set of parameters will result in the same pulse definition on different generators.
        """
        if 'envelope' in params:
            env = self.envelopes[params['envelope']]
            env_length = env['data'].shape[0]
            env_addr = env['addr']
            return (env_addr, env_length)
        else:
            return None

    def params2wave(self, freqreg, phasereg, gainreg, lenreg, env=0, mode=None, outsel=None, stdysel=None, phrst=None):
        confreg = self.cfg2reg(outsel=outsel, mode=mode, stdysel=stdysel, phrst=phrst)
        # range-check the length
        maxlen = lenreg
        minlen = lenreg
        if isinstance(lenreg, QickRawParam):
            maxlen = lenreg.maxval()
            minlen = lenreg.minval()
        if maxlen >= 2**16:
            raise RuntimeError("Pulse length of %d cycles exceeds the max of 2**16 - use multiple pulses or a periodic pulse?" % (maxlen))
        if minlen < 3:
            raise RuntimeError("Pulse length of %d cycles is shorter than the min of 3 - zero-pad the envelope?" % (minlen))
        wavereg = Waveform(freqreg, phasereg, env, gainreg, lenreg, confreg)
        return wavereg

    def params2pulse(self, par):
        """Write whichever pulse registers are fully determined by the defined parameters.

        The following pulse styles are supported:

        * const: A constant (rectangular) pulse.
          There is no outsel setting for this pulse style; "dds" is always used.

        * arb: An arbitrary-envelope pulse.

        * flat_top: A flattop pulse with arbitrary ramps.
          The waveform is played in three segments: ramp up, flat, and ramp down.
          To use these pulses one should use add_pulse to add the ramp envelope which should go from 0 to maxamp and back down to zero with the up and down having the same length, the first half will be used as the ramp up and the second half will be used as the ramp down.

          If the envelope is not of even length, the middle sample will be skipped.
          It's recommended to use an even-length envelope with flat_top.

          There is no outsel setting for flat_top; the ramps always use "product" and the flat segment always uses "dds".
          There is no mode setting; it is always "oneshot".

        Parameters
        ----------
        par : dict
            Pulse parameters
        """
        phrst_gens = self.PHRST_GENS
        if par.get('phrst') is not None and self.chcfg['type'] not in phrst_gens:
            raise RuntimeError("phrst not supported for %s, only for %s" % (self.chcfg['type'], phrst_gens))

        if not self.chcfg['has_dds'] :
            if par['freq'].maxval() != 0 or par['freq'].minval()!=0:
                raise RuntimeError("gen %d has a pulse with a nonzero freq, but this generator has no DDS" % (self.ch))
            if par['phase'].maxval() != 0 or par['phase'].minval()!=0:
                raise RuntimeError("gen %d has a pulse with a nonzero phase, but this generator has no DDS" % (self.ch))
            if par.get('phrst') == 1:
                raise RuntimeError("gen %d has a pulse with phrst, but this generator has no DDS" % (self.ch))

        pulse = QickPulse(self.prog, self, par)

        w = {}
        if self.prog.ABSOLUTE_FREQS and self.chcfg['has_mixer']:
            mixer_freq = self.prog.gen_chs[self.ch]['mixer_freq']['rounded']
            f_dds = par['freq'] - mixer_freq
            f_offset = mixer_freq
        else:
            f_dds = par['freq']
            f_offset = 0
        w['freqreg'] = self.prog.freq2reg(gen_ch=self.ch, f=f_dds, ro_ch=par.get('ro_ch'))

        w['phasereg'] = self.prog.deg2reg(gen_ch=self.ch, deg=par['phase'])

        # gain is a fraction of full scale, a value past +/-1 does not fit in the gain register and would be truncated by Waveform.compile()
        # raise an error instead
        if par['gain'].maxval() > 1 or par['gain'].minval() < -1:
            raise RuntimeError("gen %d has a pulse with gain in the range [%f, %f], but gain must be in [-1, 1] (a fraction of full scale, not DAC units)" % (self.ch, par['gain'].minval(), par['gain'].maxval()))

        # gains should be rounded towards zero to avoid overflow
        if par['style']=='flat_top':
            # the flat segment is played at half gain, to match the ramps
            flat_scale = Fraction("1/2")
            # for int4 gen, the envelope amplitude will have been limited to maxv_scale
            # we need to reduce the flat segment amplitude by a corresponding amount
            flat_scale *= Fraction(self.chcfg['maxv_scale']).limit_denominator(20)

            # this is the gain that will be used for the ramps
            # because the flat segment will be scaled by flat_scale, we need this to be an even multiple of the flat_scale denominator
            w['gainreg'] = to_int(par['gain'], self.chcfg['maxv'], parname='gain', quantize=flat_scale.denominator, trunc=True)
        elif par['style']=='const':
            # it's not strictly necessary to apply maxv_scale here, but if we don't the amplitudes for different styles will be extra confusing?
            w['gainreg'] = to_int(par['gain'], self.chcfg['maxv']*self.chcfg['maxv_scale'], parname='gain', trunc=True)
        else:
            w['gainreg'] = to_int(par['gain'], self.chcfg['maxv'], parname='gain', trunc=True)
        # warn if a nonzero requested gain is being rounded to zero
        if not par['gain'].spans and par['gain'].start != 0 and w['gainreg'].start == 0:
            logger.warning("gen %d has a pulse with gain %g, which rounds to 0 (the gain step is 1/%d of full scale)" % (self.ch, par['gain'].start, self.chcfg['maxv']))

        if 'envelope' in par:
            env = self.envelopes[par['envelope']]
            env_length = env['data'].shape[0] // self.chcfg['samps_per_clk']
            env_addr = env['addr'] // self.chcfg['samps_per_clk']

        waves = []
        if par['style']=='const':
            w.update({k:par.get(k) for k in ['mode', 'stdysel', 'phrst']})
            w['outsel'] = 'dds'
            w['lenreg'] = self.prog.us2cycles(gen_ch=self.ch, us=par['length'])
            pulse.add_wave(self.params2wave(**w))
        elif par['style']=='arb':
            w.update({k:par.get(k) for k in ['mode', 'outsel', 'stdysel', 'phrst']})
            w['env'] = env_addr
            w['lenreg'] = env_length
            pulse.add_wave(self.params2wave(**w))
        elif par['style']=='flat_top':
            w.update({k:par.get(k) for k in ['stdysel']})
            w['mode'] = 'oneshot'
            if env_length % 2 != 0:
                logger.warning("Envelope length %d is an odd number of fabric cycles.\n"
                "The middle cycle of the envelope will not be used.\n"
                "If this is a problem, you could use the even_length parameter for your envelope."%(env_length))
            # we want to make sure the original QickRawParam created from each pulse parameter ends up in exactly one waveform
            # so the parameters of the later segments are copies, except for the flat length
            w1 = w
            w2 = {k:copy.copy(v) for k,v in w.items()}
            w1['env'] = env_addr
            w1['outsel'] = 'product'
            w1['lenreg'] = env_length//2
            w2['outsel'] = 'dds'
            w2['lenreg'] = self.prog.us2cycles(gen_ch=self.ch, us=par['length'])
            w2['gainreg'] *= flat_scale
            w3 = {k:copy.copy(v) for k,v in w1.items()}
            w3['env'] = env_addr + (env_length+1)//2
            # only the first segment should have phrst
            w1['phrst'] = par.get('phrst')
            pulse.add_wave(self.params2wave(**w1))
            pulse.add_wave(self.params2wave(**w2))
            pulse.add_wave(self.params2wave(**w3))

            if self.chcfg['type'] in ['axis_sg_int4_v1', 'axis_sg_int4_v2']:
                # workaround for FIR bug: we play a zero-gain min-length DDS pulse after the ramp-down, which brings the FIR to zero
                pulse.add_wave("dummy")

        return pulse

class MultiplexedGenManager(AbsGenManager):
    """Manager for the muxed signal generators.
    """
    PARAMS_REQUIRED = {'const': ['style', 'mask', 'length']}
    PARAMS_OPTIONAL = {'const': []}
    PARAMS_NUMERIC = ['length']

    def params2wave(self, maskreg, lenreg):
        cfgreg = maskreg
        if self.tmux_ch is not None:
            cfgreg += (self.tmux_ch << 8)
        if isinstance(lenreg, QickRawParam):
            if lenreg.maxval() >= 2**32 or lenreg.minval() < 3:
                raise RuntimeError("Pulse length of %d cycles is out of range (exceeds 32 bits, or less than 3) - use multiple pulses, or zero-pad the envelope" % (lenreg))
        else:
            if lenreg >= 2**32 or lenreg < 3:
                raise RuntimeError("Pulse length of %d cycles is out of range (exceeds 32 bits, or less than 3) - use multiple pulses, or zero-pad the envelope" % (lenreg))
        wavereg = Waveform(freq=0, phase=0, env=0, gain=0, length=lenreg, conf=cfgreg)
        return wavereg

    def params2pulse(self, par):
        pulse = QickPulse(self.prog, self, par)
        lenreg = self.prog.us2cycles(gen_ch=self.ch, us=par['length'])

        tones = self.prog.gen_chs[self.ch]['mux_tones']
        maskreg = 0
        for maskch in par['mask']:
            if maskch not in range(len(tones)):
                raise RuntimeError("mask includes tone %d, but only %d tones are declared" % (maskch, len(tones)))
            maskreg |= (1 << maskch)
        pulse.add_wave(self.params2wave(lenreg=lenreg, maskreg=maskreg))
        return pulse

class ReadoutManager(AbsRegisterManager):
    """Manages the configurations for a dynamically configured readout channel.
    """
    PARAMS_REQUIRED = ['freq']
    PARAMS_OPTIONAL = ['length', 'phase', 'phrst', 'mode', 'outsel', 'gen_ch']
    PARAMS_NUMERIC = ['freq', 'length', 'phase']

    def __init__(self, prog, ro_ch):
        self.ch = ro_ch
        chcfg = prog.soccfg['readouts'][self.ch]
        super().__init__(prog, chcfg, "readout %d"%(self.ch))
        self.tproc_ch = chcfg['tproc_ctrl']
        self.tmux_ch = chcfg.get('tmux_ch') # default to None if undefined
        self.f_clk = chcfg['f_output']

        # a hashable value that can be used to check whether different readouts are of the same type+configuration
        self.cfg_hash = (self.chcfg['ro_type'], self.chcfg['fs'])

    def check_params(self, params):
        """Check whether the parameters defined for a pulse are supported and sufficient for this generator and pulse type.
        Raise an exception if there is a problem.

        Parameters
        ----------
        params : dict
            Parameter values
        """
        check_keys(params.keys(), self.PARAMS_REQUIRED, self.PARAMS_OPTIONAL)

        pulse_params = {}
        for k,v in params.items():
            if k in self.PARAMS_NUMERIC and not isinstance(v, QickParam):
                pulse_params[k] = QickParam(start=v, spans={})
            else:
                pulse_params[k] = copy.copy(v)
        return pulse_params

    def params2pulse(self, par):
        """Write whichever pulse registers are fully determined by the defined parameters.

        Parameters
        ----------
        par : dict
            Pulse parameters
        """
        pulse = QickPulse(self.prog, self, par)

        # convert the requested freq, frequency-matching to the generator if specified
        # freqreg may be an int or a QickRawParam
        # if the matching generator has a mixer, that frequency needs to be added to this one
        # it should already be rounded to the readout and mixer frequency steps, so no additional rounding is needed
        # the relevant quantization step is still going to be the readout+generator step
        gen_ch = par.get('gen_ch')
        if gen_ch is not None and gen_ch not in self.prog.gen_chs:
            raise RuntimeError("readout %d is frequency-matched to generator %d, but that generator is not declared in this program"%(self.ch, gen_ch))
        if gen_ch is not None and 'mixer_freq' in self.prog.gen_chs[gen_ch]:
            # the mixer_freq should already be rounded to a valid RO freq (by specifying ro_ch in declare_gen)
            # but we round here anyway - TODO: we could warn if it's not rounded
            mixer_freq = self.prog.gen_chs[gen_ch]['mixer_freq']['rounded']
            mixer_freq = self.prog.roundfreq(mixer_freq, [self.chcfg])
        else:
            mixer_freq = 0
        if self.prog.ABSOLUTE_FREQS:
            f_dds = par['freq'] - mixer_freq
        else:
            f_dds = par['freq']
        freqreg = self.prog.freq2reg_adc(ro_ch=self.ch, f=f_dds, gen_ch=gen_ch)
        freqreg += self.prog.freq2reg_adc(ro_ch=self.ch, f=mixer_freq)
        if self.prog.FLIP_DOWNCONVERSION: freqreg *= -1

        """
        freq = self.prog.soccfg.adcfreq(f=par['freq'], ro_ch=self.ch, gen_ch=par.get('gen_ch'))
        # if the matching generator has a mixer, that frequency needs to be added to this one
        # it should already be rounded to the readout and mixer frequency steps, so no additional rounding is needed
        if 'gen_ch' in par and self.prog.gen_chs[par['gen_ch']]['mixer_freq'] is not None:
            freq += self.prog.gen_chs[par['gen_ch']]['mixer_freq']['rounded']
        freqreg = self.prog.freq2reg_adc(ro_ch=self.ch, f=freq)
        """

        if 'phase' in par:
            phasereg = self.prog.deg2reg(gen_ch=None, ro_ch=self.ch, deg=par['phase'])
        else:
            phasereg = 0

        if 'length' in par:
            lenreg = self.prog.us2cycles(ro_ch=self.ch, us=par['length'])
        else:
            lenreg = 3
        if isinstance(lenreg, QickRawParam):
            if lenreg.maxval() >= 2**16 or lenreg.minval() < 3:
                raise RuntimeError("Pulse length of %d cycles is out of range (exceeds 16 bits, or less than 3) - use multiple pulses, or zero-pad the envelope" % (lenreg))
        else:
            if lenreg >= 2**16 or lenreg < 3:
                raise RuntimeError("Pulse length of %d cycles is out of range (exceeds 16 bits, or less than 3) - use multiple pulses, or zero-pad the envelope" % (lenreg))

        confpars = {k:par.get(k) for k in ['outsel', 'mode', 'phrst']}
        confpars['stdysel'] = None
        confreg = self.cfg2reg(**confpars)
        pulse.add_wave(Waveform(freqreg, phasereg, 0, 0, lenreg, confreg))
        return pulse

class QickProgramV2(AsmV2, AbsQickProgram):
    """Base class for all tProc v2 programs.

    Parameters
    ----------
    soccfg : QickConfig
        The QICK firmware configuration dictionary.
    """
    gentypes = {'axis_signal_gen_v4': StandardGenManager,
                'axis_signal_gen_v5': StandardGenManager,
                'axis_signal_gen_v6': StandardGenManager,
                'axis_sg_b_v1': StandardGenManager,
                'axis_sg_int4_v1': StandardGenManager,
                'axis_sg_int4_v2': StandardGenManager,
                'axis_sg_mux4_v1': MultiplexedGenManager,
                'axis_sg_mux4_v2': MultiplexedGenManager,
                'axis_sg_mux4_v3': MultiplexedGenManager,
                'axis_sg_mux8_v1': MultiplexedGenManager,
                'axis_sg_mixmux8_v1': MultiplexedGenManager,
                }

    REG_ALIASES = {
               'w_freq'        : 'w0'  ,
               'w_phase'       : 'w1'  ,
               'w_env'         : 'w2'  ,
               'w_gain'        : 'w3'  ,
               'w_length'      : 'w4'  ,
               'w_conf'        : 'w5'  ,
               's_zero'        : 's0'  ,
               's_rand'        : 's1'  ,
               's_cfg'         : 's2'  ,
               's_ctrl'        : 's2'  ,
               's_arith_l'     : 's3'  ,
               's_div_q'       : 's4'  ,
               's_div_r'       : 's5'  ,
               's_core_r1'     : 's6'  ,
               's_core_r2'     : 's7'  ,
               's_port_l'      : 's8'  ,
               's_port_h'      : 's9'  ,
               's_status'      : 's10' ,
               's_usr_time'    : 's11' ,
               's_core_w1'     : 's12' ,
               's_core_w2'     : 's13' ,
               's_out_time'    : 's14' ,
               's_addr'        : 's15' ,
            }

    # duration units in declare_readout and envelope definitions are in user units (float, us), not raw (int, clock ticks)
    USER_DURATIONS = True
    # frequencies are always absolute, even if there's a digital mixer invovled
    ABSOLUTE_FREQS = True
    # downconversion frequencies are negative
    FLIP_DOWNCONVERSION = True

    # supported revisions of the tProc v2 core
    ASM_REVISIONS = [21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31]  # 28-31: lab firmware (slab/CHANGES.md)

    def __init__(self, soccfg):
        super().__init__(soccfg)

        if self.tproccfg['type']!='qick_processor':
            raise RuntimeError("tProc v2 programs can only be run on a tProc v2 firmware")
        if self.tproccfg['revision'] not in self.ASM_REVISIONS:
            raise RuntimeError("this version of the QICK library only supports tProc v2 revisions in the list %s, you have %d"%(self.ASM_REVISIONS, self.tproccfg['revision']))

        # all current v1 programs are processed in one pass:
        # * init the program
        # * fill the ASM list (using make_program or by calling ASM wrappers directly)
        # * compile the ASM list to binary as needed
        #
        # v2 programs require multiple passes:
        # * init the program
        # * fill the macro_list (using make_program or by calling macro wrappers directly)
        # * preprocess the macro_list, put register initialization in ASM
        # * expand the macro_list to fill the ASM list
        # * compile the ASM list to binary
        #
        # things that get added to a program:
        # * declare_gen, declare_readout
        # * add_pulse
        # * macros
        #
        # user commands can add macros and/or waveforms+pulses to the program
        # macros are user commands
        # preprocessing: allocate registers, convert params from physical units to ASM values, define the timeline
        # preprocessing allows us to initialize registers at the start of the program
        # expanding/translating: convert macros to lower-level macros and then to ASM

        # to convert sweeps from user values to ASM, we need:
        # loop lengths
        # the timeline

        # Attributes to dump when saving the program to JSON.
        # The dump just keeps enough information to execute the program - ASM and initial waveform values.
        # Most of the high-level information (macros, sweeps) is lost.
        self.dump_keys += ['waves', 'prog_list', 'labels']

    def _init_declarations(self):
        # initialize the high-level objects that get filled in manually, or by a make_program()

        super()._init_declarations()

        # high-level macros
        # this also gets reset in AsmV2.__init__(), but that's OK
        self.macro_list = []

        # generator managers handle a gen's envelopes and add_pulse logic
        self._gen_mgrs = [self.gentypes[ch['type']](self, iCh) for iCh, ch in enumerate(self.soccfg['gens'])]
        self._ro_mgrs = [ReadoutManager(self, iCh) if 'tproc_ctrl' in ch else None for iCh, ch in enumerate(self.soccfg['readouts'])]

        # pulses are software constructs, each is a set of 1 or more waveforms
        self.pulses = {}

        # waveforms consist of initial parameters (to be written to the wave memory) and sweeps (to be applied when looping)
        self.waves = []
        self.wave2idx = {}

        # allocated registers
        self.reg_dict = {}

    def _init_instructions(self):
        # initialize the low-level objects that get filled by macro expansion

        # this will also reset self.binprog
        super()._init_instructions()

        # high-level program structure

        self.time_dict = {} # lookup dict for timed instructions with tags

        self.loop_dict = OrderedDict()
        self.loop_stack = []

        # on firmware with a time-sync period, phase resets must be issued on multiples of the period
        period = self.tproccfg.get('time_sync_period', 0)
        # without a period it only records the times of the phase resets, for phase_reset_times()
        self._time_grid = TimeGrid(self, period)
        # lab: what the library decided for this program, for lab_settings() and describe()
        self._lab_log = {'align': [], 'ro_phase_comp': {}, 'warnings': [], 'strict': None}

        # low-level ASM management

        # the initial values here are copied from command_recognition() and label_recognition() in tprocv2_assembler.py
        self.prog_list = [{'CMD':'NOP', 'P_ADDR':0}]
        self.labels = {}
        # address in program memory
        self.p_addr = 1
        # line number
        self.line = 1

    def load_prog(self, progdict):
        # note that we only dump+load the raw waveforms and ASM (the low-level stuff that gets converted to binary)
        # we don't load the macros, pulses, or sweeps (the high-level stuff that gets translated to the low-level stuff)
        super().load_prog(progdict)
        # re-create the Waveform objects
        self.waves = [Waveform(**w) for w in self.waves]
        # make the binary (this will prevent compile() from running and wiping out the low-level stuff)
        self._make_binprog()

    def _compile_prog(self):
        # the assembler modifies some of the command dicts, so do a copy first
        plist_copy = copy.deepcopy(self.prog_list)
        _, p_mem = Assembler.list2bin(plist_copy, self.labels)
        return p_mem

    def _compile_waves(self):
        if self.waves:
            return [w.compile().tolist() for w in self.waves]
        else:
            return None

    def compile_datamem(self):
        """Generate the data that should be written to data memory before running the program.
        For basic QICK programs no data needs to be written, and this method returns no values.
        If you need to write data, you should override this method.

        Returns
        -------
        numpy.ndarray of int or None
            data to write
        """
        d_mem = None
        return d_mem

    def compile(self):
        self._make_asm()
        self._make_binprog()

    def _make_binprog(self):
        # convert the low-level program definition (ASM and waveform list) to binary
        self.binprog = {}
        self.binprog['pmem'] = self._compile_prog()
        self.binprog['wmem'] = self._compile_waves()
        self.binprog['dmem'] = self.compile_datamem()
        # check that the program will fit
        for name in ['pmem', 'wmem', 'dmem']:
            progsize = 0
            if self.binprog[name] is not None:
                progsize = len(self.binprog[name])
            memsize = self.tproccfg[name+'_size']
            if progsize > memsize:
                raise RuntimeError("compiled program uses %d words of %s, but the size of that tProc memory is only %d"%(progsize, name, memsize))

    def _word_gap(self):
        """Lab: t_clk between the time stamps of consecutive words of one pulse or readout config.
        PORT_GAP on firmware with the late flag (the dispatch is the same as with equal stamps, which that firmware
        flags as late), 0 otherwise (upstream's equal stamps)."""
        return PORT_GAP if self.tproccfg.get('late_flags', False) else 0

    def _time_zero_gens(self):
        # lab: declared generators whose phase counts from the tProc's time zero (TIME_ZERO)
        return [ch for ch in self.gen_chs if self.soccfg['gens'][ch].get('time_zero', False)]

    def _reset_ros(self, macros):
        # lab: readouts whose phase some macro in the list resets (reset_phases(), or a readout config with phrst)
        ros = set()
        for m in macros:
            if isinstance(m, ResetPhases):
                ros.update(m.ros.keys())
            elif isinstance(m, ConfigReadout) and m.name in self.pulses and _has_phrst(self, self.pulses[m.name]):
                ros.add(m.ch)
        return ros

    def _reset_gens(self, macros):
        # lab: generators whose phase some macro in the list resets (reset_phases(), or a pulse with phrst)
        gens = set()
        for m in macros:
            if isinstance(m, ResetPhases):
                gens.update(m.gens)
            elif isinstance(m, Pulse) and m.name in self.pulses and _has_phrst(self, self.pulses[m.name], gen_ch=m.ch):
                gens.add(m.ch)
        return gens

    def _ro_slot(self, ch):
        """Lab: the rank of a tProc-configured readout among the declared readouts configured through the same tProc
        port (all dynamic readouts share one), in channel order. Phase resets of readout k on a port are issued
        k slots after the requested time (a port takes one entry at a time)."""
        port = self.soccfg['readouts'][ch]['tproc_ctrl']
        same = sorted(c for c in self.ro_chs if self._ro_mgrs[c] is not None and self.soccfg['readouts'][c]['tproc_ctrl'] == port)
        return same.index(ch) if ch in same else 0

    def _ro_slot_step(self):
        # lab: t_clk between slots: the time-sync period (stays on legal ticks), or PORT_GAP without one
        period = self.tproccfg.get('time_sync_period', 0)
        return period if period > 1 else PORT_GAP

    def _default_phase_ref(self):
        mode = getattr(self, 'PHASE_REF', None)
        if mode is None:
            mode = DEFAULT_PHASE_REF
        if mode is None:
            mode = 'free'
        return mode

    def phase_refs(self):
        """Lab: the phase reference of every declared generator and readout, as used by this program.

        'free': the channel's phase counts from power-up or its last phase reset (stock).
        't0': it counts from T0 (phase_ref_t0()), a legal tick just after the program's time zero, the same for every channel:
        a pulse at time t with phase p has carrier phase p + 360*f*(t - T0) degrees, on every start and after every power-up.
        The library gives a 't0' channel a phase reset at T0 (generators: the built-in "phrst" waveform; readouts: a copy of the
        readout config with phrst, the k-th readout on a shared tProc port k slots later, with its phase compensated),
        unless the program resets that channel itself (reset_phases(), or phrst=1), which re-references it from that reset.
        Channels that can't be reset (muxed generators, readouts not configured by the tProc) are always 'free'.

        The mode of a channel is set with declare_gen(..., phase_ref=) / declare_readout(..., phase_ref=); None takes the
        program default: the class attribute PHASE_REF, else qick.asm_v2.DEFAULT_PHASE_REF ('free' unless the user sets it).
        A program default of 't0' applies to the channels that can be reset; the others stay 'free' (lab_settings() says
        which). On firmware without a time-sync period a 't0' reset lands on a start-dependent sample (a warning).
        Nothing is sent to a 't0' channel before its reset: a program that does so does not compile.

        Returns
        -------
        dict
            {'gens': {ch: mode}, 'ros': {ch: mode}, 't0': T0 in tProc cycles}
        """
        default = self._default_phase_ref()
        if default not in ('free', 't0'):
            raise RuntimeError("phase reference must be 'free' or 't0', not %r" % (default,))
        gens, ros = {}, {}
        # channels a program default of 't0' does not apply to, and why (for lab_settings())
        self._phase_ref_skipped = {}
        for ch, cfg in self.gen_chs.items():
            mode = cfg.get('phase_ref')
            explicit = mode is not None
            mode = mode if explicit else default
            if mode not in ('free', 't0'):
                raise RuntimeError("gen %d: phase_ref must be None, 'free' or 't0', not %r" % (ch, mode))
            if mode == 't0':
                try:
                    self._gen_mgrs[ch].check_phrst()
                except RuntimeError as e:
                    if explicit:
                        raise RuntimeError("gen %d was declared with phase_ref='t0', but its phase can't be reset: %s" % (ch, e))
                    mode = 'free'
                    self._phase_ref_skipped[('gen', ch)] = "its phase can't be reset"
            gens[ch] = mode
        for ch, cfg in self.ro_chs.items():
            mode = cfg.get('phase_ref')
            explicit = mode is not None
            mode = mode if explicit else default
            if mode not in ('free', 't0'):
                raise RuntimeError("readout %d: phase_ref must be None, 'free' or 't0', not %r" % (ch, mode))
            if mode == 't0' and self._ro_mgrs[ch] is None:
                if explicit:
                    raise RuntimeError("readout %d was declared with phase_ref='t0', but it is not configured by the tProc, so its phase can't be reset" % (ch))
                mode = 'free'
                self._phase_ref_skipped[('ro', ch)] = "not configured by the tProc"
            if mode == 't0' and not self._ro_configs(ch):
                if explicit:
                    raise RuntimeError("readout %d was declared with phase_ref='t0', but has no readout config (add_readoutconfig()) to reset it with" % (ch))
                mode = 'free'
                self._phase_ref_skipped[('ro', ch)] = "no readout config to reset it with"
            ros[ch] = mode
        n = sum(1 for m in gens.values() if m == 't0') + sum(1 for m in ros.values() if m == 't0')
        return {'gens': gens, 'ros': ros, 't0': self.phase_ref_t0(max(n, 1))}

    def _n_reg_inits(self):
        # lab: the sweep registers initialized at the start of the program, before the first macro (one instruction each)
        return sum(1 for v in getattr(self, 'reg_dict', {}).values() if getattr(v, 'init', None) is not None)

    def phase_ref_t0(self, entries=1):
        """Lab: T0 of the 't0' phase reference, in tProc cycles after time zero: the first legal tick at which the
        core can push all `entries` phase resets the library adds at the start of the program on time (the program
        start, START_CCLK, plus WPORT_CCLK per entry before the last, plus LATE_LEAD; the dispatch check uses the same
        model). On the ZCU216 (period 28): 84 cycles for up to 2 resets, 112 for 3 to 6."""
        period = self.tproccfg.get('time_sync_period', 0)
        try:
            ratio = self.tproccfg['f_time']/self.tproccfg['f_core']
        except (KeyError, TypeError, ZeroDivisionError):
            ratio = 2
        cost = START_CCLK + self._n_reg_inits() + WPORT_CCLK*max(entries - 1, 0)
        t = int(np.ceil(ratio*cost)) + LATE_LEAD
        return -(-t//period)*period if period > 1 else t

    def _phrst_cycles(self, ch):
        # lab: tProc cycles the built-in "phrst" waveform occupies generator ch
        name = "phrst_gen%d" % (ch)
        if name not in self.pulses:
            self.add_raw_pulse(name, ["phrst"], gen_ch=ch)
        return int(np.ceil(np.round(self.us2cycles(self.pulses[name].get_length().maxval(), as_float=True), 6)))

    def _early_entries(self, refs):
        """Lab: 't0' channels that the program sends something to before their automatic reset at T0, estimated from
        the macro list before it is processed (the reference time is taken as the sum of the delays before the entry,
        a lower bound). Returns {('gen'|'ro', ch): description}."""
        t0 = refs['t0']
        step = self._ro_slot_step()
        limit = {('gen', ch): t0 + self._phrst_cycles(ch) for ch, m in refs['gens'].items() if m == 't0'}
        limit.update({('ro', ch): t0 + self._ro_slot(ch)*step + 1 for ch, m in refs['ros'].items() if m == 't0'})
        early = {}
        ref = 0.0
        for m in self.macro_list:
            if isinstance(m, Delay):
                t = m.t
                if isinstance(t, QickParam):
                    t = t.minval()
                if not isinstance(t, Number):
                    break
                ref += float(t)
            elif isinstance(m, (Pulse, ConfigReadout)):
                key = ('gen' if isinstance(m, Pulse) else 'ro', m.ch)
                if key not in limit or key in early:
                    continue
                t = m.t
                if isinstance(t, QickParam):
                    t = t.minval()
                if isinstance(t, Number) and self.us2cycles(ref + float(t), as_float=True) < limit[key] - 1e-6:
                    early[key] = "%s '%s' at %.4f us" % ('pulse' if key[0] == 'gen' else 'readout config', m.name, ref + float(t))
            elif isinstance(m, (Wait, Resync)) or type(m) in TimeGrid.BRANCHES or isinstance(m, AsmInst):
                # beyond this the reference time is not followed; later entries are checked during processing
                if isinstance(m, AsmInst) and m.inst.get('CMD') not in ('TIME', 'JUMP', 'CALL', 'RET'):
                    continue
                break
        return early

    def _phase_ref_macros(self, refs):
        """Lab: the phase resets added at the start of the program for 't0' channels the program doesn't reset itself.
        They don't move the reference time, so the rest of the program is unchanged."""
        t0 = refs['t0']
        gens = [ch for ch, m in refs['gens'].items() if m == 't0' and ch not in self._reset_gens(self.macro_list)]
        ros = [ch for ch, m in refs['ros'].items() if m == 't0' and ch not in self._reset_ros(self.macro_list)]
        macros = []
        self._t0_guard = {}
        for ch in gens:
            length = self._phrst_cycles(ch)
            m = Pulse(ch=ch, name="phrst_gen%d" % (ch), t=self.cycles2us(t0), tag=None)
            m._phase_ref = True
            macros.append(m)
            # the reset occupies the generator for its length
            self._t0_guard[('gen', ch)] = (t0 + length, "its phase reset at T0")
        step = self._ro_slot_step()
        for ch in ros:
            names = self._ro_configs(ch)
            t = t0 + self._ro_slot(ch)*step
            m = ConfigReadout(ch=ch, name=self._ro_reset_config(ch, names[0]), t=self.cycles2us(t), tag=None)
            m._phase_ref = True
            macros.append(m)
            self._t0_guard[('ro', ch)] = (t + 1, "its phase reset at T0 + %d cycles" % (t - t0))
        # a port's queue dispatches in order: push the resets in time order (readouts sharing a port are staggered by slot)
        macros.sort(key=lambda m: m.t)
        if self.tproccfg.get('time_sync_period', 0) <= 1 and (gens or ros):
            logger.warning("phase_ref 't0' on firmware without a time-sync period: a phase reset lands on a sample that depends on the "
                    "start, so the phase reference has a start-to-start jitter of up to one DAC/ADC clock")
        return macros

    def _t0_phase_comp(self, refs):
        """Lab: a 't0' readout in slot k on its port is reset k*step cycles after T0 (or after the time asked of
        reset_phases()); add the phase its DDS advances in that time to every readout config of that readout,
        so that its phase counts from T0 like the others. Applied once, before sweep steps are computed."""
        done = getattr(self, '_t0_comp_done', set())
        self._t0_comp_done = done
        step = self._ro_slot_step()
        f_time = self.tproccfg['f_time']
        wave_comp = {}
        for name, pulse in self.pulses.items():
            if not isinstance(pulse.ch_mgr, ReadoutManager) or not pulse.params:
                continue
            chs = [c for x in pulse.ro_chs for c in (x if isinstance(x, list) else [x])]
            comps = set()
            for ch in chs:
                if refs['ros'].get(ch) != 't0':
                    comps.add(None)
                    continue
                k = self._ro_slot(ch)
                rocfg = self.soccfg['readouts'][ch]
                # DDS samples in k slots, in units of the phase register per unit of the frequency register
                m = Fraction(k*step) * Fraction(rocfg['f_dds']).limit_denominator(10**6) / Fraction(f_time).limit_denominator(10**6)
                m *= Fraction(2**rocfg['b_phase'], 2**rocfg['b_dds'])
                comps.add(m if k else None)
            if len(comps) > 1:
                raise RuntimeError("readout config '%s' is used on readouts %s, which need different 't0' phase compensations; "
                        "use one readout config per readout" % (name, chs))
            m = comps.pop() if comps else None
            if m is None:
                continue
            self._lab_log['ro_phase_comp'][name] = {'readouts': chs, 'slot': self._ro_slot(chs[0]), 'cycles': self._ro_slot(chs[0])*step,
                    'phase_per_freq': float(m)}
            for wname in pulse.get_wavenames():
                if wname in done:
                    continue
                wave_comp[wname] = (m, name)
        for wname, (m, name) in wave_comp.items():
            w = self._get_wave(wname)
            if isinstance(w.phase, QickRawParam) and w.phase.is_sweep():
                raise RuntimeError("readout config '%s' sweeps its phase on a 't0' readout that needs a phase compensation; "
                        "declare the readout with phase_ref='free', or don't sweep the phase" % (name))
            phase = int(w.phase.start if isinstance(w.phase, QickRawParam) else w.phase)
            if isinstance(w.freq, QickRawParam) and w.freq.is_sweep():
                if m.denominator != 1:
                    raise RuntimeError("readout config '%s' sweeps its frequency on a 't0' readout whose reset offset is not a whole "
                            "number of DDS samples (no time-sync period); declare the readout with phase_ref='free'" % (name))
                p = copy.copy(w.freq)
                p.par = 'phase'
                p *= int(m)
                p += phase
                w.phase = p
            else:
                w.phase = (phase + round(int(w.freq.start if isinstance(w.freq, QickRawParam) else w.freq)*m)) % 2**32
            comp = self._lab_log['ro_phase_comp'].get(name)
            if comp is not None:
                if isinstance(w.phase, QickRawParam):
                    comp['phase_added'] = 'swept with the frequency'
                else:
                    comp['phase_added'] = (w.phase - phase) % 2**32
                comp['phase_added_deg'] = None if isinstance(w.phase, QickRawParam) else comp['phase_added']*360/2**32
            done.add(wname)

    def dac_peaks(self):
        """Lab: for each generator this program plays a pulse on, the smallest peak of those pulses in DAC units
        (of 32768), the minimum over sweeps (0 if a swept gain crosses zero); None if a pulse's peak is not known
        (raw waveforms). Arbitrary-envelope and flat-top pulses reach half of full scale on v6 (B21), which is
        counted, so the estimate errs toward small."""
        peaks = {}
        for m in self.macro_list:
            if not isinstance(m, Pulse) or m.name not in self.pulses or getattr(m, '_phase_ref', False):
                continue
            if m.name.startswith('phrst_gen'):
                continue
            pulse = self.pulses[m.name]
            par = pulse.params or {}
            gain = par.get('gain')
            p = None
            if gain is not None and par.get('style') in ('const', 'arb', 'flat_top'):
                lo, hi = gain.minval(), gain.maxval()
                g = 0.0 if lo <= 0 <= hi else min(abs(lo), abs(hi))
                chcfg = self.soccfg['gens'][m.ch]
                full = chcfg.get('maxv', 32766) * chcfg.get('maxv_scale', 1)
                if par['style'] == 'const':
                    p = g*full
                elif par['style'] == 'flat_top':
                    p = g*full/2
                else:
                    env = self.envelopes[m.ch]['envs'][par['envelope']]['data']
                    emax = float(np.max(np.abs(env[:, 0] + 1j*env[:, 1]))) if np.ndim(env) == 2 else float(np.max(np.abs(env)))
                    p = g*emax/(2 if par.get('outsel', 'product') == 'product' else 1)
                    if par.get('outsel') == 'dds':
                        p = g*full
            if m.ch in peaks and (peaks[m.ch] is None or p is None):
                peaks[m.ch] = None
            else:
                peaks[m.ch] = p if m.ch not in peaks else min(peaks[m.ch], p)
        return peaks

    def dac_dither_plan(self):
        """Lab: {generator: (dither wanted, smallest peak)} for QickSoc.program_dac_dither(): wanted if the smallest
        peak (dac_peaks()) is below ZC_DITHER_BELOW or unknown."""
        below = getattr(self, 'ZC_DITHER_BELOW', ZC_DITHER_BELOW)
        return {ch: (p is None or p < below, None if p is None else int(p)) for ch, p in self.dac_peaks().items()}

    def lab_settings(self, soc=None):
        """Lab: everything the library decided for this program that the program did not write itself, as a dict.
        Nothing here changes the program; describe() prints the same as text, and print(prog) includes it.

        Keys:
        "phase_ref": T0 (cycles) and, per generator and readout, the mode and where it came from
            ('declared', 'PHASE_REF', 'library default' (qick.asm_v2.DEFAULT_PHASE_REF), or why a program default of 't0'
            does not apply to the channel).
        "phase_resets": every phase reset with its absolute time and who added it ('program', 'reset_phases()',
            or 'library (phase_ref t0)'); see phase_reset_times().
        "ro_phase_comp": per readout config, the phase the library added for a 't0' readout reset k slots after T0.
        "board_reset": what creating the RF-board object did to the board's devices (left as they were, or reset),
            from soccfg['board_reset']; None without an RF board.
        "dither": the dither in the stage registers ("state", read from soc, or as recorded when the program was
            loaded), the QickSoc mode, what QickSoc set at initialization ("init"), and "auto_plan", what the
            opt-in mode dac_dither='auto' writes for this program.
        "stamps": multi-word pulses whose words are stamped t + k*gap (firmware with the late flag).
        "align": delays the library lengthened to keep the shot on the time-sync grid.
        "dispatch": final_delay, the lead of every entry the dispatch check followed, the smallest margin over the
            needed lead (LATE_LEAD), the late entries, and whether STRICT_DISPATCH makes them an error.
        "weights": readouts with default weights, and the gain and floor the processed data are corrected for.
        "warnings": every warning logged while compiling (and notes shown only once per session).

        Parameters
        ----------
        soc : QickSoc, optional
            If given, the dither state is read from its stage registers.
        """
        if self.binprog is None:
            self.compile()
        log = self._lab_log
        out = {}
        # phase references
        refs = getattr(self, '_phase_refs', None) or {'gens': {}, 'ros': {}, 't0': None}
        cls_ref = getattr(self, 'PHASE_REF', None)
        def src(kind, ch, cfg):
            skipped = getattr(self, '_phase_ref_skipped', {})
            if (kind, ch) in skipped:
                return "program default 't0' does not apply: " + skipped[(kind, ch)]
            if cfg.get('phase_ref') is not None:
                return 'declared'
            if cls_ref is not None:
                return 'PHASE_REF'
            return 'library default'
        out['phase_ref'] = {'t0': refs.get('t0'),
                'gens': {ch: {'mode': m, 'source': src('gen', ch, self.gen_chs[ch])} for ch, m in refs['gens'].items()},
                'ros': {ch: {'mode': m, 'source': src('ro', ch, self.ro_chs[ch])} for ch, m in refs['ros'].items()}}
        out['phase_resets'] = [dict(r) for r in self._time_grid.resets]
        out['ro_phase_comp'] = {k: dict(v) for k, v in log['ro_phase_comp'].items()}
        # dither: the state of the stage registers (read from soc, or recorded when the program was loaded),
        # and the per-program plan that the opt-in mode dac_dither='auto' would write
        below = getattr(self, 'ZC_DITHER_BELOW', ZC_DITHER_BELOW)
        plan = {}
        try:
            for ch, (want, peak) in self.dac_dither_plan().items():
                why = ("peak unknown (raw waveform)" if peak is None else
                       "smallest peak %d of 32768 is %s %d" % (peak, "below" if want else "not below", below))
                plan[ch] = {'dither': want, 'peak': peak, 'why': why}
        except Exception as e:
            plan = {'error': repr(e)}
        dither = {'auto_plan': plan, 'auto_below': below, 'state': None, 'mode': None, 'init': None}
        loaded = log.get('dither_loaded')
        if soc is not None:
            dither['mode'] = getattr(soc, '_dac_dither_mode', None)
            try:
                dither['state'] = soc.dac_dither_state()
            except Exception:
                dither['state'] = None
            try:
                dither['init'] = soc['dac_dither']
            except Exception:
                pass
        elif loaded is not None:
            dither['mode'] = loaded['mode']
            dither['state'] = loaded['state']
        if dither['state'] is not None:
            dither['state'] = {g: {k: v for k, v in st.items() if k.startswith('dither')} if isinstance(st, dict) else st
                               for g, st in dither['state'].items()}
        out['dither'] = dither
        # word stamps
        gap = self._word_gap()
        stamps = []
        if gap:
            seen = set()
            for m in getattr(self, '_lab_macros', []):
                if isinstance(m, (Pulse, ConfigReadout)) and m.name in self.pulses and (m.ch, m.name) not in seen:
                    n = len(self.pulses[m.name].get_wavenames())
                    if n > 1:
                        seen.add((m.ch, m.name))
                        stamps.append({'what': "%s '%s' on %s %d" % ('pulse' if isinstance(m, Pulse) else 'readout config', m.name,
                                       'gen' if isinstance(m, Pulse) else 'readout', m.ch), 'words': n, 'gap': gap,
                                       'offsets': [k*gap for k in range(n)]})
        out['stamps'] = stamps
        out['align'] = [dict(a) for a in log['align']]
        # dispatch
        leads = [dict(l) for l in self._time_grid.leads]
        for l in leads:
            l['margin'] = l['lead'] - l['needed']
            l['margin_us'] = self.cycles2us(l['margin'])
            # predicted lateness (xsim of the tProc v2 RTL: an entry pushed `lead` t_clk before its time leaves
            # about 6 - lead t_clk late); 0 where the entry is on time, None where it is a risk but not predictable
            l['late_est'] = max(0, 6 - l['lead']) if l['lead'] < 6 else (None if l['margin'] < 0 else 0)
        top = [l for l in leads if l['kind'] == 'loop_top']
        out['dispatch'] = {'final_delay': getattr(self, 'final_delay', None), 'needed': LATE_LEAD, 'leads': leads,
                'min_margin': min([l['margin'] for l in leads]) if leads else None,
                'min_margin_loop_top': min([l['margin'] for l in top]) if top else None,
                'late': list(self._time_grid.late_risks), 'strict': log['strict']}
        # weights
        weights = {}
        f = getattr(self, '_wgt_correction', None)
        if f is not None:
            for ch, ro in self.ro_chs.items():
                try:
                    wc = f(ch, ro)
                except Exception:
                    wc = None
                if wc is not None:
                    weights[ch] = {'default_weights': True, 'gain': wc[0], 'floor': wc[1], 'raw_uncorrected': True}
        out['weights'] = weights
        # what creating the RF-board object did to the board's devices (RFQickSoc216V1(board_reset=...)); None
        # without an RF board
        try:
            out['board_reset'] = (soc if soc is not None else self.soccfg)['board_reset']
        except Exception:
            out['board_reset'] = None
        out['warnings'] = list(log['warnings'])
        return out

    def describe(self, soc=None):
        """Lab: lab_settings() as text: what the library decided for this program (phase references and the resets
        and phase compensation it adds, dither plan, word stamps, grid padding, dispatch margins, weight correction,
        compile-time warnings)."""
        d = self.lab_settings(soc)
        L = []
        pr = d['phase_ref']
        L.append("phase reference: T0 = %s cycles" % (pr['t0']))
        for kind, name in (('gens', 'gen'), ('ros', 'readout')):
            for ch, v in pr[kind].items():
                L.append("\t%s %d: %s (%s)" % (name, ch, v['mode'], v['source']))
        L.append("phase resets:" + ("" if d['phase_resets'] else " none"))
        for r in d['phase_resets']:
            L.append("\t%s at %s cycles%s, added by %s" % (r['what'], r['cycles'],
                     (" (first iteration of %s)" % r['loops']) if r['loops'] else "", r['by']))
        if d['ro_phase_comp']:
            L.append("readout phase compensation:")
            for k, v in d['ro_phase_comp'].items():
                added = v.get('phase_added')
                L.append("\t'%s' (readout %s, slot %d, reset %d cycles after T0): phase + %s" % (k, v['readouts'], v['slot'], v['cycles'],
                         ("%d (%.3f deg)" % (added, v['phase_added_deg'])) if isinstance(added, Integral) else added))
        if d.get('board_reset'):
            L.append("RF board at start: %s" % (d['board_reset'].get('summary'),))
        dt = d['dither']
        if dt['state'] is None:
            L.append("dither: not known (pass soc, or load the program; set by QickSoc(dac_dither=...) at initialization)")
        else:
            L.append("dither (QickSoc mode %s), in the stage registers:" % (dt['mode']))
            for g, st in dt['state'].items():
                L.append("\tgen %s: %s" % (g, st))
        if dt['mode'] == 'auto':
            L.append("dac_dither='auto' plan (below %d):" % (dt['auto_below']))
            for ch, v in dt['auto_plan'].items():
                L.append("\tgen %s: %s" % (ch, v) if ch == 'error' else "\tgen %d: %s (%s)" % (ch, 'dither' if v['dither'] else 'no dither', v['why']))
        for v in d['stamps']:
            L.append("word stamps: %s, %d words at t + %s cycles" % (v['what'], v['words'], v['offsets']))
        for v in d['align']:
            L.append("grid padding: %s lengthened from %d to %d cycles (%s)" % (v['what'], v['from_cycles'], v['cycles'], v['by']))
        dp = d['dispatch']
        L.append("dispatch: final_delay %s, an entry needs a lead of %d cycles; smallest margin %s cycles%s; %s"
                 % (dp['final_delay'], dp['needed'], dp['min_margin'],
                    "" if dp['min_margin_loop_top'] is None else " (top of a loop: %d, %.3f us)" % (dp['min_margin_loop_top'], self.cycles2us(dp['min_margin_loop_top'])),
                    "late entries are an error (STRICT_DISPATCH)" if dp['strict'] else "late entries are a warning"))
        for l in dp['leads']:
            if l['margin'] < 0:
                L.append("\t%s: lead %d cycles, predicted %s" % (l['what'] + (" (top of loop '%s')" % l['loop'] if l.get('loop') else ""), l['lead'],
                         "late by about %d cycles (%.3f us)" % (l['late_est'], self.cycles2us(l['late_est'])) if l['late_est'] else "on time, but within the margin"))
        for ch, v in d['weights'].items():
            L.append("readout %d: default weights, processed data divided by %.6f after adding %.6f; get_raw() and"
                     " get_decimated() of the soc are uncorrected" % (ch, v['gain'], v['floor']))
        L.append("warnings:" + ("" if d['warnings'] else " none"))
        for w in d['warnings']:
            L.append("\t" + w.replace("\n", "\n\t"))
        return "\n".join(L)

    def _config_lab(self, soc):
        # dither 'auto' (lab QickSoc with dac_zc stages) and firmware phase references (sg_b with TZ_FREE)
        try:
            f = soc.program_dac_dither
        except AttributeError:
            f = None
        if f is not None:
            f(self.dac_dither_plan())
        # the dither actually in the stage registers when this program was loaded, for lab_settings()
        try:
            self._lab_log['dither_loaded'] = {'mode': getattr(soc, '_dac_dither_mode', None), 'state': soc.dac_dither_state()}
        except Exception:
            pass
        refs = getattr(self, '_phase_refs', None)
        if refs:
            sgb = {g: m for g, m in refs['gens'].items()
                   if self.soccfg['gens'][g].get('time_zero') and self.soccfg['gens'][g].get('has_tz_free')}
            if sgb:
                soc.set_gen_phase_refs(sgb)

    def _warn_ro_phase(self, macros, refs):
        # lab: a TIME_ZERO generator's phase is fixed relative to the program's time zero; a 'free' readout's
        # DDS runs from power-up unless reset, so their relative phase then changes from start to start
        tz = [ch for ch in self._time_zero_gens()]
        if not tz:
            return
        done = self._reset_ros(macros)
        free = [ch for ch in self.ro_chs if self._ro_mgrs[ch] is not None and ch not in done and refs['ros'].get(ch) != 't0']
        if free:
            logger.warning("generator(s) %s count their phase from the program's time zero (TIME_ZERO), but readout(s) %s are 'free' and never "
                    "phase-reset, so the phase between them will differ from one program start to the next. Declare the readouts with "
                    "phase_ref='t0', or call reset_phases() at a fixed time." % (tz, free))

    def _make_asm(self):
        # lab: every warning the library logs while compiling is also kept for lab_settings()
        handler = _ListHandler()
        qlog = logging.getLogger(__name__.rsplit('.', 1)[0])
        qlog.addHandler(handler)
        try:
            self._make_asm1(handler)
        finally:
            qlog.removeHandler(handler)

    def _make_asm1(self, handler):
        # convert the high-level program definition (macros and pulses) to low-level (ASM and waveform list)

        # reset the low-level program objects
        self._init_instructions()
        handler.records = self._lab_log['warnings']

        # lab: phase references (phase_refs()): resets at T0 for 't0' channels, and the readout phase compensation;
        # the resets don't move the reference time
        if getattr(self, 'RO_PHASE_AT_ZERO', None) and getattr(self, 'PHASE_REF', None) is None:
            # the earlier opt-in (2026-12-06), kept as an alias
            self.PHASE_REF = 't0'
        refs = self.phase_refs()
        # nothing may be sent to a 't0' channel before its reset at T0 (no fallback to 'free')
        early = self._early_entries(refs)
        if early:
            (kind, ch), what = next(iter(early.items()))
            raise RuntimeError("%s %d has phase_ref 't0', but the program sends it %s, before T0 (%d cycles after time zero) when its "
                    "phase is reset. Start it later (e.g. a delay() first), or give the channel phase_ref='free'"
                    % ('gen' if kind == 'gen' else 'readout', ch, what, refs['t0']))
        self._phase_refs = refs
        macro_list = self._phase_ref_macros(refs) + self.macro_list
        self._lab_macros = macro_list
        self._t0_phase_comp(refs)
        self._warn_ro_phase(macro_list, refs)

        for macro in macro_list:
            # get the loop names and counts and fill the loop dict
            # this needs to be done first, to convert sweeps to steps
            if isinstance(macro, OpenLoop):
                if macro.name in self.loop_dict:
                    raise RuntimeError("loop name %s is already used"%(macro.name))
                self.loop_dict[macro.name] = macro.n
            # fill the dict for looking up tagged instructions
            # this could be done at any time
            if isinstance(macro, TimedMacro) and hasattr(macro, "tag") and macro.tag is not None:
                if macro.tag in self.time_dict:
                    raise RuntimeError("two instructions have the same tag %s"%(macro.tag))
                self.time_dict[macro.tag] = macro
        # compute step sizes for sweeps
        # this need to happen before preprocess, because it determines pulse lengths
        for w in self.waves:
            w.fill_steps(self.loop_dict)
        # preprocess macros
        # this means stepping through the timeline (evaluating "auto" times etc.)
        self._time_grid.start_cost(self._n_reg_inits())
        for i, macro in enumerate(macro_list):
            if getattr(macro, '_phase_ref', False) and isinstance(macro, Pulse):
                # lab: the automatic reset at T0 doesn't count for delay_auto()/wait_auto() (the timeline is unchanged)
                ts = self.get_timestamp(gen_ch=macro.ch)
                macro.preprocess(self)
                self.set_timestamp(ts, gen_ch=macro.ch)
            else:
                macro.preprocess(self)
            self._time_grid.observe(macro)
        self._time_grid.finish()
        # lab: entries that the tProc will dispatch late (flagged on firmware with LATE_FLAG)
        risks = self._time_grid.late_risks
        if self._time_grid.auto_late:
            raise RuntimeError("the library's own phase resets (phase_ref 't0') would be dispatched late; this is a library error, "
                    "please report it:\n  " + "\n  ".join(self._time_grid.auto_late))
        strict = getattr(self, 'STRICT_DISPATCH', STRICT_DISPATCH)
        self._lab_log['strict'] = bool(strict)
        if risks:
            more = "" if len(risks) <= 5 else " (and %d more)" % (len(risks) - 5)
            msg = ("%d timed instruction(s) will be dispatched late%s%s:\n  " % (len(risks), more,
                    ", and this firmware's late flag will report it" if self.tproccfg.get('late_flags', False) else "")
                    + "\n  ".join(risks[:5]))
            if strict:
                raise RuntimeError(msg + "\n(an error because STRICT_DISPATCH is set; the library never moves an instruction to avoid this)")
            logger.warning(msg)
        # initialize sweep registers
        for k,v in self.reg_dict.items():
            if v.init is not None:
                WriteReg(dst=k, src=v.init.start).translate(self)
        for i, macro in enumerate(macro_list):
            macro.translate(self)

    def _add_asm(self, inst, addr_inc=1):
        inst = inst.copy()
        inst['P_ADDR'] = self.p_addr
        inst['LINE'] = self.line
        self.p_addr += addr_inc
        self.line += 1
        self.prog_list.append(inst)

    def _add_label(self, label):
        if label in self.labels:
            raise RuntimeError("label %s is already defined"%(label))
        if label in ['PREV', 'HERE', 'NEXT', 'SKIP']:
            raise RuntimeError("label %s is a reserved word"%(label))
        self.line += 1
        self.labels[label] = '&%d' % (self.p_addr)

    def asm(self):
        """Convert the program instructions to printable ASM.

        Returns
        -------
        str
            text ASM
        """
        # make sure the program's been compiled
        if self.binprog is None:
            self.compile()
        asm = Assembler.list2asm(self.prog_list, self.labels)
        return asm

    def __str__(self):
        # make sure the program's been compiled
        if self.binprog is None:
            self.compile()
        lines = []
        lines.append("macros:")
        lines.extend(["\t%s" % (p) for p in self.macro_list])
        # lab: macros the library added (phase_ref 't0' resets at T0); they are in the expanded ASM too
        added = [m for m in getattr(self, '_lab_macros', []) if getattr(m, '_phase_ref', False)]
        if added:
            lines.append("macros added by the library (phase_ref 't0'):")
            lines.extend(["\t%s" % (p) for p in added])
        lines.append("registers:")
        lines.extend(["\t%s: %s" % (k,v) for k,v in self.reg_dict.items()])
        lines.append("pulses:")
        lines.extend(["\t%s: %s" % (k,v) for k,v in self.pulses.items()])
        #lines.append("waveforms:")
        #lines.extend(["\t%s" % (w) for w in self.waves])

        lines.append("expanded ASM:")
        lines.extend(textwrap.indent(self.asm(), "\t").splitlines())
        # lab: what the library decided for the program (lab_settings())
        lines.append("lab settings:")
        lines.extend(textwrap.indent(self.describe(), "\t").splitlines())
        return "\n".join(lines)

    # waves+pulses

    def _register_wave(self, wave, wavename):
        if wavename in self.wave2idx:
            raise RuntimeError("waveform name %s is already used"%(wavename))
        self.waves.append(wave)
        self.wave2idx[wavename] = len(self.waves)-1
        wave.name = wavename

    def _register_pulse(self, pulse, pulsename):
        if pulsename in self.pulses:
            raise RuntimeError("pulse name %s is already used"%(pulsename))
        self.pulses[pulsename] = pulse
        i = 0
        for wave in pulse.waveforms:
            # if this is a waveform name, the waveform itself is already registered and we can skip it
            if not isinstance(wave, Waveform):
                continue
            while True:
                wavename = "%s_w%d" % (pulsename, i)
                if wavename not in self.wave2idx:
                    self._register_wave(wave, wavename)
                    break
                i += 1

    def _get_wave(self, wavename):
        return self.waves[self.wave2idx[wavename]]

    def add_raw_pulse(self, name, waveforms, gen_ch=None, ro_ch=None):
        """Add a pulse defined as a list of waveforms.
        The waveforms can be defined as raw Waveform objects, or names of waveforms that are already defined in the program.

        This is usually only useful for testing and debugging.
        If you need the pulse length to be defined (e.g. if playing this pulse on a generator), you must specify one of gen_ch and ro_ch.

        Parameters
        ----------
        name : str
            name of the pulse
        waveforms : list of Waveform or str
            waveforms that will be concatenated for this pulse
        gen_ch : int or list of int
            generator channel (index in 'gens' list)
        ro_ch : int or list of int
            readout channel (index in 'readouts' list)
        """
        ch_mgr = None
        gen_chs = []
        ro_chs = []
        if gen_ch is not None and ro_ch is not None:
            raise RuntimeError("can't specify both gen_ch and ro_ch!")
        elif gen_ch is not None:
            if isinstance(gen_ch, Number):
                gen_chs = [gen_ch]
            else:
                gen_chs = gen_ch
            ch_mgr = self._gen_mgrs[gen_chs[0]]
        elif ro_ch is not None:
            if isinstance(ro_ch, Number):
                ro_chs = [ro_ch]
            else:
                ro_chs = ro_ch
            ch_mgr = self._ro_mgrs[ro_chs[0]]

        pulse = QickPulse(self, ch_mgr)
        pulse.gen_chs = gen_chs
        pulse.ro_chs = ro_chs
        for w in waveforms:
            pulse.add_wave(w)
        self._register_pulse(pulse, name)

    def add_pulse(self, ch, name, **kwargs):
        """Add a pulse to the program's pulse library.
        See the relevant generator manager for the list of supported pulse styles and parameters.

        Parameters
        ----------
        ch : int or list of int
            Generator channel (index in 'gens' list).
            The use of one pulse definition for multiple generators is experimental.
            The generators must be of the same type and running at the same sampling frequency,
            and if an envelope is used it must be defined on all generators at the same address.
        name : str
            name of the pulse
        ro_ch : int or None, optional
            Readout channel to frequency-match to. For a muxed generator, pass this argument to declare_gen() instead.
        style : str
            Pulse style ("const", "arb", "flat_top")
        freq : int
            Frequency (MHz)
        phase : int
            Phase (degrees)
        gain : int
            Gain (-1.0 to 1.0, relative to the max amplitude for this generator and pulse style)
        phrst : int
            If 1, it resets the phase coherent accumulator
        stdysel : str
            Selects what value is output continuously by the signal generator after the generation of a pulse. If "last", it is the last calculated sample of the pulse. If "zero", it is a zero value.
        mode : str
            Selects whether the output is "oneshot" or "periodic"
        outsel : str
            Selects the output source. The output is complex. Tables define envelopes for I and Q. If "product", the output is the product of table and DDS. If "dds", the output is the DDS only. If "input", the output is from the table for the real part, and zeros for the imaginary part. If "zero", the output is always zero.
        length : float
            The duration (us) of the flat portion of the pulse, used for "const" and "flat_top" styles
        envelope : str
            Name of the envelope waveform loaded with add_envelope(), used for "arb" and "flat_top" styles
        mask : list of int
            for a muxed signal generator, the list of tones to enable for this pulse
        """
        if isinstance(ch, Number):
            ch = [ch]
        else: # list of channels
            distinct_cfgs = len(set([self._gen_mgrs[x].cfg_hash for x in ch]))
            if distinct_cfgs != 1:
                raise RuntimeError("tried to define a pulse for generators %s, but they have different types or sampling freqs"%(ch))
            distinct_pars = len(set([self._gen_mgrs[x].param_hash(kwargs) for x in ch]))
            if distinct_pars != 1:
                raise RuntimeError("tried to define a pulse for generators %s, but they can't all use the same pulse definition: if you're using an envelope, maybe it is not the same length or at the same address in all gens?"%(ch))
        prog_chs = set(self.gen_chs.keys())
        if set(ch) - prog_chs:
            raise RuntimeError("pulse %s is defined for generator(s) %s, but only generators %s are declared"%(name, ch, prog_chs))
        pulse = self._gen_mgrs[ch[0]].make_pulse(kwargs)
        pulse.gen_chs = ch
        self._register_pulse(pulse, name)

    def add_readoutconfig(self, ch, name, **kwargs):
        """Add a readout config to the program's pulse library.
        The "mode" and "length" parameters have no useful effect and should probably never be used.

        Parameters
        ----------
        ch : int or list of int
            Readout channel (index in 'readouts' list).
            The use of one readoutconfig for multiple readouts is experimental.
            The readouts must be of the same type and running at the same sampling frequency.
        name : str
            name of the config
        freq : float or QickParam
            Frequency (MHz)
        phase : float or QickParam
            Phase (degrees)
        phrst : int
            If 1, it resets the DDS phase. The default is 0.
        mode : str
            Selects whether the output is "oneshot" (the default) or "periodic."
        outsel : str
            Selects the output source. The input is real, the output is complex. If "product" (the default), the output is the product of input and DDS. If "dds", the output is the DDS only. If "input", the output is from the input. If "zero", the output is always zero.
        length : float or QickParam
            The duration (us) of the config pulse. The default is the shortest possible length.
        gen_ch : int or None
            generator channel (omit or use None if you don't want the downconversion frequency to be rounded to a valid DAC frequency or be offset by the DAC mixer frequency)
        """
        if isinstance(ch, Number):
            ch = [ch]
        else: # list of channels
            distinct_cfgs = len(set([self._ro_mgrs[x].cfg_hash for x in ch]))
            if distinct_cfgs != 1:
                raise RuntimeError("tried to define a pulse for generators %s, but they have different types or sampling freqs"%(ch))
        prog_chs = set(self.ro_chs.keys())
        if set(ch) - prog_chs:
            raise RuntimeError("readoutconfig %s is defined for readout(s) %s, but only readouts %s are declared"%(name, ch, prog_chs))
        pulse = self._ro_mgrs[ch[0]].make_pulse(kwargs)
        pulse.ro_chs = [ch]
        self._register_pulse(pulse, name)

    def list_pulse_waveforms(self, pulsename, exclude_special=True):
        """Get the names of the waveforms in a given pulse.
        This is normally useful if you need to loop over them in your program, for example to change some parameter.

        Parameters
        ----------
        pulsename : str
            Name of the pulse
        exclude_special : bool
            Exclude the "dummy" and "phrst" waveforms (which have no parameters you'd want to manipulate) from the list

        Returns
        -------
        list of str
            Waveform names
        """
        return self.pulses[pulsename].get_wavenames(exclude_special=exclude_special)

    def list_pulse_params(self, pulsename):
        """Get the list of parameters you can look up for a given pulse with get_pulse_param().

        Parameters
        ----------
        pulsename : str
            Name of the pulse

        Returns
        -------
        list of str
            Parameter names
        """
        pulse = self.pulses[pulsename]
        return pulse.numeric_params

    def get_pulse_param(self, pulsename, parname, as_array=False):
        """Get the fully rounded value of a pulse parameter, in the same units that are used to specify the parameter in add_pulse().
        By default, a swept parameter will be returned as a QickParam.
        If instead you ask for an array, the array will have a dimension for each loop where the parameter is swept.
        The dimensions will be ordered by the loop order.

        The rounded value is only available after the program has been compiled (or run).
        So you can't call this method from inside your program definition.

        Parameters
        ----------
        pulsename : str
            Name of the pulse
        parname : str
            Name of the parameter
        as_array : bool
            If the parameter is swept, return an array instead of a QickParam

        Returns
        -------
        float, QickParam, or numpy.ndarray
            Parameter value
        """
        # if the parameter is swept, it's not fully defined until the loop macros have been processed
        if self.binprog is None:
            raise RuntimeError("get_pulse_param() can only be called on a program after it's been compiled")

        pulse = self.pulses[pulsename]
        if parname not in pulse.numeric_params:
            raise RuntimeError("invalid parameter name; use list_pulse_params() to get the list of valid names for this pulse")
        if parname=='total_length':
            # this should always be a QickParam, and it should already be rounded
            param = pulse.get_length()
        else:
            # this should always be a QickParam
            # steps should already be defined, so we can get the rounded sweep without supplying a loop dict
            param = pulse.params[parname].get_rounded()

        # if the parameter's not really swept, we just return the scalar
        if as_array: return param.to_array(self.loop_dict)
        elif param.is_sweep(): return param
        else: return float(param)

    def list_time_params(self, tag):
        """Get the list of parameters you can look up for a given timed instruction with get_time_param().

        Returns
        -------
        list of str
            Parameter names
        """
        inst = self.time_dict[tag]
        return inst.list_time_params()

    def phase_reset_times(self):
        """List the phase resets in this program and when they are issued, as the compiler sees them.

        Times are absolute (from time zero) and are those of the first iteration of any enclosing loops.
        Works on any firmware; "on_grid" is only filled in if the firmware has a time-sync period
        (on such firmware a program with a reset off the grid does not compile, so it is then always True).

        Returns
        -------
        list of dict
            One per phase reset, in program order, with keys:
            "what" (description), "gen" or "ro" (channel), "t" (cycles, relative to the reference time; start value if swept),
            "swept", "cycles" and "us" (absolute time, None if not known at compile time), "loops" (enclosing loops), "on_grid".
        """
        if self.binprog is None:
            self.compile()
        if self._time_grid.failed is not None:
            raise RuntimeError("the library could not follow the time in this program: %s" % (self._time_grid.failed))
        return [dict(r) for r in self._time_grid.resets]

    def get_time_param(self, tag, parname, as_array=False):
        """Get the fully rounded value of a time parameter of a timed instruction, in microseconds.
        You must have supplied a "tag" for the timed instruction.

        By default, a swept parameter will be returned as a QickParam.
        If instead you ask for an array, the array will have a dimension for each loop where the parameter is swept.
        The dimensions will be ordered by the loop order.

        The rounded value is only available after the program has been compiled (or run).
        So you can't call this method from inside your program definition.

        Parameters
        ----------
        tag : str
            Tag for the timed instruction.
        parname : str
            Name of the parameter
        as_array : bool
            If the parameter is swept, return an array instead of a QickParam

        Returns
        -------
        float, QickParam or numpy.ndarray
            Parameter value
        """
        inst = self.time_dict[tag]
        param = inst.get_time_param(parname)
        # if the parameter's not really swept, we just return the scalar
        if as_array: return param.to_array(self.loop_dict)
        elif param.is_sweep(): return param
        else: return float(param)

    # register management

    def add_reg(self, name: str = None, addr: int = None, init: QickRawParam = None, allow_reuse: bool = False):
        """Declare a new data register.

        Parameters
        ----------
        name : str
            Requested register name, must be unused.
            If None, a name will be chosen for you and returned.
        addr : int
            Requested register address, must be unused.
            If None, an address will be chosen for you.
        init : QickRawParam
            Initial value, to be swept in loops.
            This is used for swept times, and is not recommended for user code.
        allow_reuse : bool
            Allow reusing the same name.
            This is usually used for scratch registers that get used briefly.
            "init" and "addr" params must be None.

        Returns
        -------
        str
            Register name
        """
        if allow_reuse:
            if init is not None or addr is not None:
                raise ValueError("for allow_reuse=True, init and addr parameters must be left as None")
            if name in self.reg_dict:
                if self.reg_dict[name].init is not None:
                    raise RuntimeError("for allow_reuse=True, previously allocated register must not have an init value")
                return name

        assigned_addrs = set([v.addr for v in self.reg_dict.values()])
        n_dreg = self.tproccfg['dreg_qty']
        if addr is None:
            addr = 0
            while addr in assigned_addrs:
                addr += 1
            if addr >= n_dreg:
                raise RuntimeError(f"this program uses more data registers than are available in the tProc ({n_dreg}).")
        else:
            if addr < 0 or addr >= n_dreg:
                raise ValueError(f"register address must be >=0, <{n_dreg}")
            if addr in assigned_addrs:
                raise ValueError(f"register at address {addr} is already occupied.")
        reg = QickRegisterV2(addr=addr, init=init)

        if name is None:
            name = reg.full_addr()
        if name in self.reg_dict:
            raise NameError(f"register name '{name}' already exists")
        if name in self.REG_ALIASES:
            raise NameError(f"register name '{name}' is reserved for use as a register alias")
        elif self._is_addr(name) and name != reg.full_addr():
            # if the requested name is a register address, the name must be the same as the address
            raise NameError(f"requested name {name} is reserved for use as a register address")

        self.reg_dict[name] = reg
        return name

    def _get_reg(self, name):
        """Get the full ASM address of a previously defined register.
        For internal use.

        Parameters
        ----------
        name : str
            Register name, can be a user-defined name or an ASM address.
        """
        if self._is_addr(name):
            return name
        if name in self.REG_ALIASES:
            return self.REG_ALIASES[name]
        return self.reg_dict[name].full_addr()

    def _is_addr(self, name: str):
        """Checks if a string is a valid ASM address.
        """
        try:
            addr = int(name[1:])
            if addr<0: return False
            if name[0]=='s': # special register
                return addr<16
            elif name[0]=='w': # waveform register
                return addr<6
            elif name[0]=='r': # data register
                return addr<self.tproccfg['dreg_qty']
            else:
                return False
        except ValueError:
            return False

    def print_pmem2hex(self):
        """Prints the content of the PMEM in Hexadecimal format to dump it in an RTL simulation using the command $readmemh()
        """
        if self.binprog is None:
            raise RuntimeError("print_pmem2hex() can only be called on a program after it's been compiled")
        # print(prog.binprog['pmem'])
        print("// PMEM content")
        for ls in self.binprog['pmem']:
            # Convert to np.array and uint for %x to work correctly
            l = np.uint32(np.array(ls))
            # Take only 72 bits (18 nibbles)
            s = "%02x%08x%08x" % (l[2], l[1], l[0])
            print(s)

    def print_wmem2hex(self):
        """Prints the content of the WMEM in Hexadecimal format to dump it in an RTL simulation using the command $readmemh()
        NOTE: AXIS Data to WMEM words mapping is done in qproc_mem_ctrl.sv
        """
        if self.binprog is None:
            raise RuntimeError("print_wmem2hex() can only be called on a program after it's been compiled")

        print("// WMEM content")
        print("// %4s_%8s_%8s_%6s_%8s_%8s" % ('CONF','LEN','GAIN','ENV','PHASE','FREQ'))
        for ls in self.binprog['wmem']:
            # print(ls)
            # Convert to np.array and uint for %x to work correctly
            l = np.uint32(np.array(ls))
            # Take only 168 bits (42 nibbles)
            s = "___%04x_%08x_%08x_%06x_%08x_%08x" % (l[5], l[4], l[3], l[2], l[1], l[0])
            print(s)

class AcquireProgramV2(AcquireMixin, QickProgramV2):
    """Base class for tProc v2 programs with shot counting and readout acquisition.
    You will need to define the acquisition structure with setup_acquire().
    If you just want shot counting and run_rounds(), you can use setup_counter().
    """
    pass

class AveragerProgramV2(AcquireProgramV2):
    """Use this as a base class to build looping programs.
    You are responsible for writing _initialize() and _body(); you may optionally write a _cleanup().
    The content of your _body() - a "shot" - will be run inside nested loops, where the outermost loop is run "reps" times, and you can add loop levels with add_loop().
    The returned data will be averaged over the "reps" axis.

    This is similar to the NDAveragerProgram from tProc v1.
    (Note that the order of user loops is reversed: first added is outermost, not innermost)

    Parameters
    ----------
    soccfg : QickConfig
        The QICK firmware configuration dictionary.
    cfg : dict
        Your program configuration dictionary.
        There are no required entries, this is for your use and can be accessed as self.cfg in your _initialize() and _body().
    reps : int
        Number of iterations in the "reps" loop.
    final_delay : float
        Amount of time (in us) to add at the end of the shot timeline, after the end of the last pulse or readout.
        If your experiment requires a gap between shots (e.g. qubit relaxation time), use this parameter.
        The total length of your shot timeline should allow enough time for the tProcessor to execute your commands, and for the CPU to read the accumulated buffers; the default of 1 us usually guarantees this, and 0 will be fine for simple programs with sparse timelines.
        A value of None will disable this behavior (and you should insert appropriate delay/delay_auto statements in your body).
        This parameter is often called "relax_delay."
    final_wait : float
        Amount of time (in us) to pause tProc execution at the end of each shot, after the end of the last readout.
        The default of 0 is usually appropriate.
        A value of None will disable this behavior (and you should insert appropriate wait/wait_auto statements in your body).
    initial_delay : float
        Amount of time (in us) to add to the timeline before starting to run the loops.
        This should allow enough time for the tProcessor to execute your initialization commands.
        The default of 1 us is usually sufficient.
        A value of None will disable this behavior (and you should insert appropriate delay/delay_auto statements in your initialization).
    reps_innermost : bool
        If true, the "reps" loop will be the innermost loop (sweep once and take N shots at each step).
        Time-varying fluctuations will tend to appear as wiggles/jumps.
        If false, reps will be outermost (sweep N times and take 1 shot at each step).
        Time-varying fluctuations will tend to be averaged out.
    before_reps : AsmV2
        Instructions to execute before the contents of the "reps" loop.
    after_reps : AsmV2
        Instructions to execute after the contents of the "reps" loop.
    align : bool or None
        On firmware with a time-sync period (see time_sync_period_us()), round initial_delay up so the loops start on the grid,
        and lengthen final_delay so that every shot ends on the grid (by less than one period); a phase reset in the shot (e.g. reset_phases()) is then on the same tick in every shot.
        If final_delay is swept, its max value is used.
        True: do this. None (the default) or False: never; a shot with a phase reset that does not keep it on the grid
        then does not compile, and the error says so (nothing is lengthened unless asked). No effect on other firmware.
    """

    COUNTER_ADDR = 1
    def __init__(self, soccfg, reps, final_delay, final_wait=0, initial_delay=1.0, reps_innermost=False, before_reps=None, after_reps=None, cfg=None, align=None):
        self.cfg = {} if cfg is None else cfg.copy()
        self.align = align
        self.reps = reps
        self.final_delay = final_delay
        self.final_wait = final_wait
        self.initial_delay = initial_delay
        self.reps_innermost = reps_innermost
        self.before_reps = before_reps
        self.after_reps = after_reps
        super().__init__(soccfg)

        # fill the program
        self.compile()

    def compile(self):
        # we should only need to compile once
        if self.binprog is not None:
            return

        # wipe out macros
        self._init_declarations()

        # prepare the loop list
        self.loops = [("reps", self.reps, self.before_reps, self.after_reps)]

        # prepare the subroutine dict
        self.subroutines = {}

        # make_program() should add all the declarations and macros
        self.make_program()

        # process macros, generate ASM and waveform list, generate binary program
        super().compile()

        # use the loop list to set up the data shape
        avg_level = len(self.loops)-1 if self.reps_innermost else 0
        self.setup_acquire(counter_addr=self.COUNTER_ADDR, loop_dims=[x[1] for x in self.loops], avg_level=avg_level)

    def add_loop(self, name, count, exec_before=None, exec_after=None):
        """Add a loop level to the program.
        The first level added will be the outermost loop (after the reps loop).

        exec_before and exec_after allow you to specify instructions that should execute at this loop level (inside this loop, before or after the contents of the loop).
        This might be useful for configuring readouts or triggering external equipment.

        Parameters
        ----------
        name : str
            Name of this loop level.
            This should match the name used in your sweeps.
        count : int
            Number of iterations for this loop.
        exec_before : AsmV2
            Instructions to execute before the contents of this loop.
        exec_after : AsmV2
            Instructions to execute after the contents of this loop.
        """
        theloop = (name, count, exec_before, exec_after)
        if self.reps_innermost:
            self.loops.insert(len(self.loops)-1, theloop)
        else:
            self.loops.append(theloop)

    def add_subroutine(self, name, asm):
        if name in self.subroutines:
            raise RuntimeError("subroutine %s is already defined"%(name))
        self.subroutines[name] = asm

    @abstractmethod
    def _initialize(self, cfg):
        """Do inital setup of your program and the QICK.
        This is where you should put any ASM commands (register operations, setup pulses) that need to be played before the shot loops begin.
        It's also conventional to put program declarations here (though because these are executed by Python and not the tProc it doesn't really matter, they just need to be executed).

        User code should not call this method; it's called by make_program().
        """
        pass

    @abstractmethod
    def _body(self, cfg):
        """Play a shot.
        This is where you should put pulses and readout triggers.

        User code should not call this method; it's called by make_program().
        """
        pass

    def _cleanup(self, cfg):
        """Do any cleanup for your program.
        Instructions you put here will execute after all loops are complete.
        This might be used to send trigger pulses to external equipment or turn off periodic pulses.
        Overriding this method is optional, and most measurements don't use this.

        User code should not call this method; it's called by make_program().
        """
        pass

    def _has_reset(self, macros):
        # whether any of these macros issues a phase reset
        for m in macros:
            if isinstance(m, ResetPhases):
                return True
            if isinstance(m, Pulse) and m.name in self.pulses and _has_phrst(self, self.pulses[m.name], gen_ch=m.ch):
                return True
            if isinstance(m, ConfigReadout) and m.name in self.pulses and _has_phrst(self, self.pulses[m.name]):
                return True
        return False

    def make_program(self):
        # play the initialization
        self.set_ext_counter(addr=self.COUNTER_ADDR)
        self._initialize(self.cfg)
        # with align=True these delays are padded to the grid (Delay.preprocess)
        if self.initial_delay is not None:
            self.delay_auto(self.initial_delay, align=self.align is True)

        for name, count, before, after in self.loops:
            self.open_loop(count, name=name)
            if before is not None: self.extend_macros(before)

        # play the shot
        self._body(self.cfg)
        if self.final_wait is not None:
            self.wait_auto(self.final_wait, no_warn=True)
        if self.final_delay is not None:
            self.delay_auto(self.final_delay, align=self.align is True)
        self.inc_ext_counter(addr=self.COUNTER_ADDR)

        # close the loops in reverse order
        # close_loop() doesn't care about order, but we need to make sure exec_after goes in the right place
        for name, count, before, after in self.loops[::-1]:
            if after is not None: self.extend_macros(after)
            self.close_loop()


        self._cleanup(self.cfg)

        self.end()

        # subroutines go after the main program
        for name, asm in self.subroutines.items():
            self.label(name)
            self.extend_macros(asm)
            self.ret()
