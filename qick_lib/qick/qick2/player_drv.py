"""Driver for qick2_player_axi (firmware/ip/qick2_player_v1/src/qick2_player_axi.sv): the
QICK II tone player beside the tProc, in front of one generator. Lab-only, experimental.

* ``compile_pulses``: a simple pulse list -> the player's tables, in the emulator's format
  (``player_emu.Tables``), so the same object runs in the emulator and loads the hardware.
* ``load_ops`` / ``Player.load``: the tables -> register writes (table words staged in
  DATA0..7 and committed one at a time).
* ``cmd_*``: the 168-bit command words the tProc sends on its wave port (see the module
  header for the format); ``tproc_wave_regs`` splits one into the tProc's wave registers,
  ``cmd_inputs`` turns a command schedule into emulator inputs.
* ``Player.snapshot``: flags, first fault, player time and counters.

Times are player cycles (generator clock, 599.04 MHz on the ZCU216): the player's time is
the generator's sample counter / 16, restarted at tProc time zero (``T_OFF`` in the RTL).
``startAt`` and ``slotAt`` may instead carry a tProc time (``tproc=True``: cycles of the
tProc's time clock since time zero); the wrapper converts it to player time,
``tproc_to_player(T, num, den) = ceil(num T / den)`` with num / den = generator clock /
tProc time clock (39 / 28 on the ZCU216 standard clocks; ``Player.info()`` reads it). A pulse
at player time T plays its first sample at generator sample count 16 T, so a tProc-time
command places it at the tProc time T rounded up to the generator clock. A tProc-time
command needs about ``min_lead_tproc()`` tProc cycles of notice (it must reach the player
``cnotice`` cycles before its time, and the player's time runs ``T_OFF`` ahead).
"""
from copy import copy
from dataclasses import replace
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .player_emu import RATE, check_frame, Cfg, Tables, Inp, Cmd, Bounds, static_check
from .player_layout import Widths, tables_dict, table_images

# register map (byte offsets)
CTRL, SEL, ADDR, COMMIT, SNAP, STATUS = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x14
DATA0 = 0x20
FLAGS, FFBLK, FFADDR, FFT_LO, FFT_HI, FLT_LO, FLT_HI, TIME_LO, TIME_HI, NPULSE, NCMD = \
    0x40, 0x44, 0x48, 0x4C, 0x50, 0x54, 0x58, 0x5C, 0x60, 0x64, 0x68
STREAM, SULO, SUREC, SUT_LO, SUT_HI = 0x6C, 0x70, 0x74, 0x78, 0x7C        # with STREAM = 1, else 0
FRAMES, FRAMES_LAG = 0x80, 5             # with FRM = 1: eight words, the frames FRAMES_LAG cycles before TIME
TBL = {"pulse": 0, "sched": 1, "block": 2, "target": 3, "step": 4, "depths": 5, "frames": 6}

# command opcodes
OP_START, OP_START_AT, OP_SLOT, OP_SLOT_AT, OP_FRAME, OP_BITS = 1, 2, 3, 4, 5, 6
OP_PREPARE = 7                # with [player] frames
TPROC_FLAG = 1 << 11          # idx bit 11 of startAt / slotAt: T is tProc time
INFO, TPRATIO = 0x18, 0x1C
# ZCU216 standard clocks: generator 599.04 MHz, tProc time clock 430.08 MHz
ZCU216_RATIO = (39, 28)

SPC = 16
# the build of qick2_player_axi (its localparams)
WIDTHS = Widths(spc=16, pw=32, rf=16, gw=16, sw=32)


def default_cfg(pipe: int = 12, ledger: bool = False, nframes: int = 8, channel: str = "") -> Cfg:
    """The emulator configuration of qick2_player_axi's player (``pipe``: the image's
    timing.player_pipe, 12 unless the configuration sets player.pipe; ``ledger``: an image with
    [player] frames = true, with ``nframes`` frames with rates on this channel; Qick2Core.player_cfg(tone)
    gives a channel's own)."""
    return Cfg(spc=16, pw=32, nFrames=nframes if ledger else 2, ledger=ledger, nSlots=4, rf=16, gw=16, sw=32, nLevels=3, pipe=pipe,
               channel=channel)


# ----------------------------------------------------------------------------- tables

def compile_pulses(pulses: Sequence[dict], cfg: Optional[Cfg] = None, reps: int = 1,
                   length: Optional[int] = None, tables: Optional[Tables] = None,
                   bounds: Optional[Bounds] = None, check: bool = True) -> Tuple[Tables, int]:
    """One block from a pulse list; returns (tables, block index).

    Units (confirmed against the generator's bit model, slab/sim/qick2_generator/numerics.py
    cand_rtl_output, and the RTL bench that matches it word for word). DAC sample n of a pulse is

        y[n] = sat16( Re[ (envI + j envQ)[n] * exp(j 2 pi theta[n] / 2^32) ] * gain / 32768 )
        theta[n] = freq * n_abs + frame + phase   (mod 2^32)

    with n_abs the sample count since time zero (so phase is coherent across pulses and blocks):

    - ``t``: start, G clock cycles (16 DAC samples) from the block's start; ``sub``: extra DAC
      samples 0..15;
    - ``freq``: unsigned 32-bit word per DAC sample: f = freq * fs_DAC / 2^32 (Qick2Core.freq_word;
      a word above 2^31 is a negative frequency, the same samples as f + fs: zone 2);
    - ``phase``: unsigned 32-bit fraction of a turn: 2^32 = 360 degrees, phase_deg = phase * 360
      / 2^32 (int(round(deg / 360 * 2^32)) & 0xFFFFFFFF), added to the carrier; a larger phase
      advances the output (a Ramsey second pulse at +phi: phase = phi / 360 * 2^32);
    - ``gain``: signed 16-bit, 32767 = the envelope at full scale (gain * envelope / 32768);
    - ``env``: envelope address in 16-sample words (Qick2Core.load_envelope's addr / 16); the
      envelope samples are signed 16-bit I, Q;
    - ``dur``: DAC samples. The generators of the QICK II images (axis_sg_b_v1 built with SR = 0)
      play whole G clocks: a pulse starts on a clock (``sub`` is not used) and a dur that is not
      a multiple of 16 plays rounded up to one (seen in the core bench: dur 40 plays 48 samples);
      the player's records (and this module's emulators) keep the dur given;
    - ``frame``: frame register (0..NF-1; an image with [player] frames: NF is the channel's frame_count) whose value is added to theta; ``inc``: added to that
      frame (32-bit turn fraction, like phase) before or after the pulse (``when``);
    - ``frate`` / ``grate``: per-sample frequency and gain ramps with 16 fractional bits;
    - ``toff``: index of a slot whose value (G clock cycles, >= 0) is added to the pulse's start
      (a delay swept at run time; give its range in ``bounds`` so the overlap check holds).

    Each pulse is a dict: ``t`` (start, cycles from the block's start), ``freq``, ``phase``,
    ``gain``, ``env`` (envelope address, in 16-sample words), ``dur`` (samples), and
    optionally ``sub`` (sample offset, 0..15; the v6 wave word cannot place it), ``frame``,
    ``inc`` and ``when`` (frame increment), ``frate`` / ``grate`` (ramps; the v6 wave word
    cannot carry them) and ``rampEnd``, and any field given as ``player_emu.Slot(i)``.
    ``rampEnd`` defaults to "coherent", the lab head's rule: after a chirp every pulse has
    the phase f x t_abs + frame + phase, as if the chirp had not happened (a later pulse at
    the starting frequency continues it as an uninterrupted tone). "toFrame" / "toFrameStart"
    move the frame so that a later pulse continues the chirp's phase at its final / starting
    frequency instead.
    The block's length is ``length`` or the end of the last pulse (whole clocks); it plays
    ``reps`` times. Pulses must not overlap (the lab head's rule: an overlap is an error).
    With ``check`` the block is put through ``player_emu.static_check`` (slot values within
    ``bounds``; without bounds a duration or time offset from a slot can take any value)
    and a ValueError lists what could overlap."""
    cfg = cfg or default_cfg()
    tb = tables if tables is not None else Tables(cfg)
    ents = []
    end = 2
    for p in sorted(pulses, key=lambda p: (p["t"], p.get("sub", 0))):
        kw = {k: p[k] for k in ("freq", "phase", "gain", "env", "dur", "frame", "inc", "when",
                                         "frate", "grate", "rampEnd", "toff") if k in p}
        i = tb.pulse(**kw)
        dur = p["dur"] if isinstance(p["dur"], int) else 16
        ents.append((i, p["t"], p.get("sub", 0)))
        end = max(end, p["t"] + (p.get("sub", 0) + dur + SPC - 1) // SPC)
    b = tb.block(ents, length=length or end, reps=reps)
    if check:
        probs = static_check(tb, bounds, blocks=[b])
        if probs:
            raise ValueError("pulses may overlap: " + "; ".join(probs))
    return tb, b


def frame_count(desc: dict, tone: int) -> int:
    """Phase frames of a tone, from an image's description: its channel's frame_count (1..8) with [player] frames
    (8 in descriptions written before frame_count existed), else 2."""
    prm = (desc["tones"][tone].get("player") or {}).get("params") or {}
    return int(prm.get("NFRAMES", 8)) if prm.get("FRAMES") else 2


def channel_name(desc: dict, tone: int) -> str:
    return desc["channels"][desc["tones"][tone]["channel"]]["name"]


def fit_frames(tb: Tables, nframes: int, channel: str = "") -> Tables:
    """The tables as a channel with ``nframes`` phase frames (frame ledger) takes them. ValueError, naming the
    channel, if a pulse or a prepared value is for a frame it does not have."""
    for i, p in enumerate(tb.pulses):
        if tb.cfg.frame_check:
            check_frame(nframes, p.frame, channel, f"pulse table entry {i} in frame")
    if not tb.cfg.ledger:
        return tb
    for what, vals in (("prepared frame", tb.fpre), ("prepared rate of frame", tb.frate)):
        for k, v in enumerate(vals):
            if v:
                check_frame(nframes, k, channel, what)
    out = copy(tb)
    out.fpre, out.frate = [([*x] + [0] * nframes)[:nframes] for x in (tb.fpre, tb.frate)]
    out.cfg = replace(tb.cfg, nFrames=nframes, channel=channel)
    return out


def load_ops(tb: Tables, W: Widths = WIDTHS, stream=(), opens=None, ledger=None, nframes=None, channel="") -> List[Tuple[str, int, int]]:
    """Register operations that load the tables: ("w", offset, value) writes and
    ("wait", STATUS, 1) (wait until STATUS bit 0, commit pending, is clear). Commits are not
    gated by the hold: run them with the player held (Player.load does), or a block-table
    commit can meet a start command of the same block (undefined entry in player 75acd21b).
    ``stream``: indices of stream blocks, ``opens``: {block: stream it opens} (a player built with
    STREAM = 1; stream.py). ``ledger``: the player has the frame ledger (default: as the tables' Cfg);
    its pulse words are wider, and the prepared frames and rates are loaded too. ``nframes``: the frames the
    channel has (default: as the tables' Cfg, 8 without a ledger there); ``channel``: its name, for errors."""
    if ledger is None:
        ledger = tb.cfg.ledger
    if tb.cfg.ledger and not ledger:
        raise ValueError("these tables need phase frames with rates ([player] frames = true); this image has none")
    if ledger:
        W = replace(W, FIW=4)
        nframes = nframes or (tb.cfg.nFrames if tb.cfg.ledger else 8)
        tb = fit_frames(tb, nframes, channel)
    d = tables_dict(tb)
    for b in stream:
        d["blocks"][b]["stream"] = True
    for b, k in (opens or {}).items():
        d["blocks"][b]["open"] = k
    img = table_images(d, W)
    ops: List[Tuple[str, int, int]] = []

    def put(sel, addr, word):
        ops.append(("w", SEL, sel))
        ops.append(("w", ADDR, addr))
        for k in range(8):
            ops.append(("w", DATA0 + 4 * k, (word >> (32 * k)) & 0xFFFFFFFF))
        ops.append(("w", COMMIT, 1))
        ops.append(("wait", STATUS, 1))

    for name in ("pulse", "sched", "block", "target"):
        for a, w in enumerate(img[name]):
            put(TBL[name], a, w)
    for i, j, v in img["steps"]:
        put(TBL["step"], i * 4 + j, v)
    if ledger:
        for r, vals in ((0, tb.fpre), (RATE, tb.frate)):
            for k in range(nframes):
                put(TBL["frames"], r + k, vals[k] if tb.cfg.ledger else 0)
    nP, nS, nB = img["depths"]
    put(TBL["depths"], 0, nP | (nS << 32) | (nB << 64))
    return ops


# ----------------------------------------------------------------------------- commands

def tproc_to_player(T: int, num: int, den: int) -> int:
    """Player time of tProc time T: ceil(num T / den) (the wrapper's qick2_tconv)."""
    return -((-num * T) // den)


def min_lead_tproc(num: int, den: int, t_off: int = 20, cnotice: int = 24, cmd_lat: int = 10,
                   xing: int = 4) -> int:
    """tProc cycles a tProc-time startAt must leave the tProc ahead of its time (estimate:
    T_OFF + cnotice + the wrapper's CMD_LAT + the crossing, in tProc cycles, rounded up)."""
    return -((-(t_off + cnotice + cmd_lat + xing) * den) // num)


def _word(op: int, idx: int = 0, data: int = 0, T: int = 0) -> int:
    if not 0 <= idx < 1 << 12:
        raise ValueError("index too wide")
    T &= (1 << 48) - 1
    return ((data & 0xFFFFFFFF) | ((T & 0xFFFFFFFF) << 32) | ((T >> 32) << 64)
            | (idx << 152) | (op << 164) | (1 << 167))


def cmd_start(block: int) -> int:
    """Start ``block`` at arrival + cnotice."""
    return _word(OP_START, block)


def cmd_start_at(block: int, T: int, tproc: bool = False) -> int:
    """Start ``block`` at player time T (at least cnotice after arrival, else late); with
    ``tproc``, T is tProc time (converted by the wrapper)."""
    return _word(OP_START_AT, block | (TPROC_FLAG if tproc else 0), 0, T)


def cmd_slot(slot: int, value: int) -> int:
    """Write a slot's base now (seen by iterations entered from now on; no deadline)."""
    return _word(OP_SLOT, slot, value)


def cmd_slot_at(slot: int, value: int, T: int, tproc: bool = False) -> int:
    """Write a slot's base for the iterations starting at or after player time T (rule 20):
    late (flagged) if it arrives after T - kE or while an earlier one of the slot is held.
    With ``tproc``, T is tProc time (converted by the wrapper)."""
    return _word(OP_SLOT_AT, slot | (TPROC_FLAG if tproc else 0), value, T)


def cmd_frame(frame: int, value: int, cfg: Optional[Cfg] = None) -> int:
    """Frame ``frame`` = value at once. With ``cfg`` (Qick2Core.player_cfg(tone)) a frame the channel does not have is an
    error here; the player ignores such a command and sets 'unsupported'."""
    if cfg is not None:
        check_frame(cfg.nFrames, frame, cfg.channel, "command for frame")
    return _word(OP_FRAME, frame, value)


def cmd_prepare(k: int, value: int, cfg: Optional[Cfg] = None) -> int:
    """(image with [player] frames) The value the next load gives frame k (0..7), or the rate of frame k - 8,
    for every number of frames. ``cfg``: as for :func:`cmd_frame`."""
    if cfg is not None:
        check_frame(cfg.nFrames, k - RATE * (k >= RATE), cfg.channel, "command for prepared frame or rate of frame")
    return _word(OP_PREPARE, k, value)


def cmd_bits(mask: int, values: int) -> int:
    """Write result bits (bit i of ``mask``: write bit i of ``values``)."""
    return _word(OP_BITS, 0, (mask & 0xFFFF) | ((values & 0xFFFF) << 16))


def tproc_wave_regs(word: int) -> Dict[str, int]:
    """A command word as the tProc's wave registers (freq, phase, env, gain, length, conf)."""
    return {"freq": word & 0xFFFFFFFF, "phase": (word >> 32) & 0xFFFFFFFF,
            "env": (word >> 64) & 0xFFFFFF, "gain": (word >> 88) & 0xFFFFFFFF,
            "length": (word >> 120) & 0xFFFFFFFF, "conf": (word >> 152) & 0xFFFF}


def decode(word: int, cfg: Cfg, ratio: Tuple[int, int] = (1, 1)) -> Tuple[List[Cmd], List[Tuple[int, bool]]]:
    """A command word as the emulator's commands and result-bus writes (``ratio``: the
    wrapper's num / den, for tProc-time commands)."""
    if not (word >> 167) & 1:
        return [], []                      # today's wave word, passed to the generator
    op, idx = (word >> 164) & 0x7, (word >> 152) & 0xFFF
    data = word & 0xFFFFFFFF
    T = ((word >> 32) & 0xFFFFFFFF) | (((word >> 64) & 0xFFFF) << 32)
    if op in (OP_START_AT, OP_SLOT_AT):
        if idx & TPROC_FLAG:
            T = tproc_to_player(T, *ratio) & ((1 << 48) - 1)
        idx &= TPROC_FLAG - 1
    if op == OP_START:
        return [Cmd.start(idx)], []
    if op == OP_START_AT:
        return [Cmd.start_at(idx, T)], []
    if op == OP_SLOT:
        return [Cmd.slot(idx, data)], []
    if op == OP_SLOT_AT:
        return [Cmd.slot_at(idx, data, T)], []
    if op == OP_FRAME:
        return [Cmd.frame(idx, data)], []
    if op == OP_PREPARE and cfg.ledger:
        return [Cmd.prepare(idx, data)], []
    if op == OP_BITS:
        return [], [(b, bool((data >> (16 + b)) & 1)) for b in range(16) if (data >> b) & 1]
    return [], []


def cmd_inputs(sched: Iterable[Tuple[int, int]], cfg: Optional[Cfg] = None, t0: int = 0,
               ratio: Tuple[int, int] = (1, 1)) -> Dict[int, Inp]:
    """Emulator inputs for a command schedule [(player time of arrival at the player, word)]
    (one word per cycle); model time = player time - t0 (times in the words are shifted)."""
    cfg = cfg or default_cfg()
    out: Dict[int, Inp] = {}
    for t, w in sched:
        cmds, bus = decode(w, cfg, ratio)
        cmds = [Cmd(c.kind, c.a, c.b - t0, c.c) if c.kind == "startAt" else
                Cmd(c.kind, c.a, c.b, c.c - t0) if c.kind == "slotAt" else c for c in cmds]
        if t - t0 in out:
            raise ValueError("one command word per cycle")
        out[t - t0] = Inp(cmds=cmds, bus=bus)
    return out


# ----------------------------------------------------------------------------- hardware

class Player:
    """Register access through ``mmio`` (an object with ``read(offset)`` and
    ``write(offset, value)``, e.g. pynq.MMIO over the player's address range)."""

    def __init__(self, mmio, ledger: bool = False, nframes: int = 8, channel: str = ""):
        self.mmio, self.ledger, self.nframes, self.channel = mmio, ledger, nframes, channel

    def _wait(self, bit: int, tries: int = 100000):
        for _ in range(tries):
            if not (self.mmio.read(STATUS) >> bit) & 1:
                return
        raise TimeoutError("qick2_player_axi does not acknowledge")

    def hold(self, on: bool = True):
        self.mmio.write(CTRL, 1 if on else 0)

    def load(self, tb: Tables, stream=(), opens=None):
        """Hold the player in reset and load the tables (it stays held: call release).
        ``stream``, ``opens``: as for :func:`load_ops`."""
        self.hold(True)
        for kind, off, v in load_ops(tb, stream=stream, opens=opens, ledger=self.ledger, nframes=self.nframes if self.ledger else None, channel=self.channel):
            if kind == "w":
                self.mmio.write(off, v)
            else:
                self._wait(0)

    def release(self):
        self.hold(False)

    def info(self) -> dict:
        """The build's constants: T_OFF, cnotice, kE, CMD_LAT (cycles from the command port
        to the player) and the tProc-time ratio num / den."""
        i, r = self.mmio.read(INFO), self.mmio.read(TPRATIO)
        return {"t_off": i & 0xFF, "cnotice": (i >> 8) & 0xFF, "kE": (i >> 16) & 0xFF,
                "cmd_lat": (i >> 24) & 0xFF, "num": r & 0xFFFF, "den": (r >> 16) & 0xFFFF}

    def snapshot(self) -> dict:
        self.mmio.write(SNAP, 1)
        self._wait(1)
        r = self.mmio.read
        f = r(FLAGS)
        names = ("late", "overlap", "stale", "underrun", "cmd_lost", "slot_late", "wave_lost",
                 "unsupported", "flags_valid")
        out = {n: bool((f >> i) & 1) for i, n in enumerate(names)}
        fb = r(FFBLK)
        if (f >> 9) & 1:
            out["first"] = {"kind": ("late", "overlap", "stale", "underrun")[(f >> 11) & 3],
                            "slot_write": bool((f >> 10) & 1), "blk": fb & 0xFF,
                            "addr": r(FFADDR) if (f >> 13) & 1 else None,
                            "t": r(FFT_LO) | (r(FFT_HI) << 32)}
        else:
            out["first"] = None
        st = r(STREAM)                                # 0 without STREAM = 1
        lo, n = r(SULO), r(SUREC)
        out["stream"] = {"late": bool(st & 1), "late_header": bool(st >> 1 & 1), "bad_header": bool(st >> 2 & 1),
                         "ready": bool(st >> 3 & 1), "words": st >> 4 & 0x1FFF,
                         "record": n - (n - lo) % 8192 if st & 1 else None,
                         "t": r(SUT_LO) | (r(SUT_HI) << 32) if st & 1 else None}
        out["running"] = bool((f >> 14) & 1)
        out["block"], out["queued"] = (fb >> 8) & 0xFF, (fb >> 16) & 0xF
        out["flags_t"] = r(FLT_LO) | (r(FLT_HI) << 32)
        out["time"] = r(TIME_LO) | (r(TIME_HI) << 32)
        if self.ledger:
            # the channel's frames as they were at player time ``frames_t``
            out["frames"], out["frames_t"] = [r(FRAMES + 4 * k) for k in range(self.nframes)], out["time"] - FRAMES_LAG
        out["pulses"], out["cmds"] = r(NPULSE), r(NCMD)
        return out
