"""Emulator of a configurator-built QICK II image: the same configuration, tables, readout
templates and conductor program as the board, so a measurement can be compared with a
prediction (slab/notes/qick2-top.md, "Emulator").

    from qick.qick2 import top_emu
    em = top_emu.Q2Emu(desc)                      # the build's <name>.q2.json (dict or path)
    em.tables("q0.drive", tables)                 # player_drv tables, per tone (name or index)
    em.template("ro0", 0, pinc=..., phase=..., nm1=127, thr=0)
    em.measure_with(model)                        # model(window) -> bit or (I, Q, bit)
    r = em.run_conductor(hex_words, mode=..., until=...)
    r.pushes, r.windows, r.tones["q0.drive"].pulses(), r.marks, r.flags

What is exact and what is modelled:
  * Tone players: the reference emulator (qick.qick2.player_emu, replayed record for record
    against the RTL; the fast emulator qick.qick2.emu equals it) on the commands the conductor
    and the PS push. Command
    arrival = push time + CMD_DELAY (measured in the RTL simulation of the generated core), plus
    the description's timing.cmd_slice_clocks (conductor.cmd_slice: a register slice per command
    target, 1 G) for players and readouts alike.
  * The conductor: a functional RV32IM + Zicond interpreter of the same .hex the image loads,
    with the q2_cond register map. Its speed is modelled (cycles per instruction below,
    calibrated against the RTL simulation); programs that take every time from one start time
    (sw/s3_reset.c) give outputs that do not depend on it, and a prediction is aligned to a
    measurement by the first MARK (``Result.shift_to(mark)``).
  * Readout windows: start, late/overlap/drop rules and result latency as the RTL; I, Q and the
    bit come from the measurement model (on a board: the physics; in the bench: the readout's
    bit model on the logged ADC words).
"""
import copy
import dataclasses
import json
import random
import struct

import numpy as np

from . import follow as fo
from . import player_drv as drv
from . import trig
from .player_emu import Inp, Player
from .stream import MemReader, StreamPlayer

# measured in the RTL simulation of the generated core (firmware/qick2/sim/run_core.py)
CMD_DELAY = 6          # conductor push (G cycle of the accepted word) to the player's arrival, G cycles
# conductor on G/2 (conductor.clock = "G/2", q2_cond_cdc): extra G cycles of the command and
# result crossings (measured in the same bench)
CDC_CMD = dict(G=0, **{"G/2": 2})
CDC_RES = dict(G=0, **{"G/2": 4})
RO_DLO = 16            # readout decision lead, R clocks (qick2_ro_tone)
RO_RES_LAT = 12        # last input word to result, R clocks (full band, weights built)
RO_RB_TO_G = 2         # result bus R -> G and the collector, G cycles (q2_ro, q2_core)
FO_BIT_G = 30          # a sample of the trace (its ADC word) to a feedback loop's bits at q2_bits, on the scale of bit_at_g, G cycles; measured in run_core.py
FO_SLOT_G = 54         # the same to the player's slot write (loop 1: one more)
RO_BITS_G = 6          # bit_at_g to the player's bus write, G cycles ([player] bits: q2_bits, direct bits); measured like the others
RO_DER_G = 5           # and a derived bit after the last of its inputs
RO_CMD_LAT = 5         # command word to the readout's record queue, R clocks (q2_ro: toggle into R, word, template, record)
# conductor speed model: conductor clocks per instruction (RISC-Q, no predictors, registered
# bus); a conductor on G/2 takes two G cycles per clock
CPI = dict(alu=1, mul=2, branch_taken=3, branch=1, jump=3, load=3, store=2, io_read=6, io_write=4)

RAM_BASE, IO_BASE = 0x80000000, 0x10000000
PARAMS_OFFSET = 2048   # parameter block: RAM end - 2 KB (sw/qick2.h)


def _sx(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


class Halt(Exception):
    pass


class RV32:
    """RV32IM + Zicond, functional; io(addr, value or None, size) for the register space."""

    def __init__(self, words, ram_bytes, io):
        self.mem = bytearray(random.Random(ram_bytes).getrandbits(8 * ram_bytes).to_bytes(ram_bytes, 'little'))    # not zeros: on a board an earlier program's words are there
        for i, w in enumerate(words):
            struct.pack_into("<I", self.mem, 4 * i, w & 0xFFFFFFFF)
        self.x = [0] * 32
        self.pc = RAM_BASE
        self.io = io
        self.cycles = 0
        self.ninstr = 0

    def _rd(self, a, n, signed):
        if a >= RAM_BASE:
            off = a - RAM_BASE
            v = int.from_bytes(self.mem[off:off + n], "little")
            self.cycles += CPI["load"]
        else:
            v = self.io(a, None, n)
            self.cycles += CPI["io_read"]
        return _sx(v, 8 * n) & 0xFFFFFFFF if signed else v

    def _wr(self, a, v, n):
        if a >= RAM_BASE:
            off = a - RAM_BASE
            self.mem[off:off + n] = (v & ((1 << (8 * n)) - 1)).to_bytes(n, "little")
            self.cycles += CPI["store"]
        else:
            self.io(a, v & 0xFFFFFFFF, n)
            self.cycles += CPI["io_write"]

    def step(self):
        off = self.pc - RAM_BASE
        ins = struct.unpack_from("<I", self.mem, off)[0]
        x = self.x
        op, rd, f3 = ins & 0x7F, (ins >> 7) & 31, (ins >> 12) & 7
        rs1, rs2, f7 = (ins >> 15) & 31, (ins >> 20) & 31, ins >> 25
        a, b = x[rs1], x[rs2]
        npc = (self.pc + 4) & 0xFFFFFFFF
        res = None
        M = 0xFFFFFFFF
        if op == 0x37:
            res = ins & 0xFFFFF000
            self.cycles += CPI["alu"]
        elif op == 0x17:
            res = (self.pc + (ins & 0xFFFFF000)) & M
            self.cycles += CPI["alu"]
        elif op == 0x6F:
            imm = _sx(((ins >> 31) << 20) | (((ins >> 12) & 0xFF) << 12) | (((ins >> 20) & 1) << 11)
                      | (((ins >> 21) & 0x3FF) << 1), 21)
            res, npc = npc, (self.pc + imm) & M
            if imm == 0:
                raise Halt()                # "j ." : the end of crt0
            self.cycles += CPI["jump"]
        elif op == 0x67:
            res, npc = npc, (a + _sx(ins >> 20, 12)) & ~1 & M
            self.cycles += CPI["jump"]
        elif op == 0x63:
            imm = _sx(((ins >> 31) << 12) | (((ins >> 7) & 1) << 11) | (((ins >> 25) & 0x3F) << 5)
                      | (((ins >> 8) & 0xF) << 1), 13)
            sa, sb = _sx(a, 32), _sx(b, 32)
            take = {0: a == b, 1: a != b, 4: sa < sb, 5: sa >= sb, 6: a < b, 7: a >= b}[f3]
            if take:
                npc = (self.pc + imm) & M
            self.cycles += CPI["branch_taken" if take else "branch"]
        elif op == 0x03:
            addr = (a + _sx(ins >> 20, 12)) & M
            n, signed = {0: (1, True), 1: (2, True), 2: (4, False), 4: (1, False), 5: (2, False)}[f3]
            res = self._rd(addr, n, signed)
        elif op == 0x23:
            addr = (a + _sx(((ins >> 25) << 5) | ((ins >> 7) & 31), 12)) & M
            self._wr(addr, b, {0: 1, 1: 2, 2: 4}[f3])
        elif op in (0x13, 0x33):
            imm = _sx(ins >> 20, 12) & M
            bb = b if op == 0x33 else imm
            sh = bb & 31
            self.cycles += CPI["alu"]
            if op == 0x33 and f7 == 1:
                sa, sbb = _sx(a, 32), _sx(b, 32)
                self.cycles += CPI["mul"] - CPI["alu"]
                if f3 == 0:
                    res = (a * b) & M
                elif f3 == 1:
                    res = ((sa * sbb) >> 32) & M
                elif f3 == 2:
                    res = ((sa * b) >> 32) & M
                elif f3 == 3:
                    res = ((a * b) >> 32) & M
                elif f3 == 4:
                    res = M if sbb == 0 else (-(2 ** 31) & M if (sa == -(2 ** 31) and sbb == -1)
                                              else int(abs(sa) // abs(sbb) * (1 if (sa < 0) == (sbb < 0) else -1)) & M)
                elif f3 == 5:
                    res = M if b == 0 else a // b
                elif f3 == 6:
                    res = a if sbb == 0 else (0 if (sa == -(2 ** 31) and sbb == -1)
                                              else (abs(sa) % abs(sbb)) * (1 if sa >= 0 else -1) & M)
                else:
                    res = a if b == 0 else a % b
            elif op == 0x33 and f7 == 7:              # Zicond
                res = (0 if b == 0 else a) if f3 == 5 else (0 if b != 0 else a)
            else:
                alt = f7 == 0x20
                if f3 == 0:
                    res = (a - bb if (op == 0x33 and alt) else a + bb) & M
                elif f3 == 1:
                    res = (a << sh) & M
                elif f3 == 2:
                    res = int(_sx(a, 32) < _sx(bb, 32))
                elif f3 == 3:
                    res = int(a < (bb & M))
                elif f3 == 4:
                    res = a ^ bb
                elif f3 == 5:
                    res = ((_sx(a, 32) >> sh) & M) if alt else a >> sh
                elif f3 == 6:
                    res = a | bb
                else:
                    res = a & bb
        elif op == 0x0F:
            self.cycles += CPI["alu"]
        else:
            raise Halt(f"instruction 0x{ins:08x} at 0x{self.pc:08x} not modelled")
        if res is not None and rd:
            x[rd] = res & M
        self.pc = npc
        self.ninstr += 1


class Window:
    __slots__ = ("readout", "index", "T", "sub", "n0", "S", "sub_r", "tag", "template", "arrive_r", "A", "late",
                 "ovl", "dropped", "I", "Q", "bit", "last_r", "bit_at_g", "seq", "bit2")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def as_dict(self):
        return {k: getattr(self, k) for k in self.__slots__}


class Result:
    def __init__(self):
        self.pushes = []          # (system time, target, word)
        self.windows = []         # Window, in start order
        self.marks = []
        self.done = None
        self.tones = {}           # name -> player_emu result
        self.trigs = {}           # trigger output -> player_emu result (as tones), [[triggers]]
        self.pins = {}            # pin -> [(system time, level)]: its edges where the pin's register changes, G cycles
        self.players = {}         # name -> the player model after its last cycle (frames, rate, ...)
        self.avg = {}             # readout name -> averager bookkeeping (Q2Emu.averager)
        self.follow = {}          # feedback loop -> per window dict(window, updates, fires) (Q2Emu.follow)
        self.flags = {}
        self.unsupported = {}     # tone name -> the player's sticky 'unsupported' flag (Q2Emu.tone_ramps)
        self.ninstr = 0

    def shift_to(self, mark):
        """Times relative to a measured first MARK (the conductor's speed then drops out)."""
        return mark - self.marks[0] if self.marks else 0


class Q2Emu:
    def __init__(self, desc):
        if isinstance(desc, str):
            with open(desc) as f:
                desc = json.load(f)
        self.desc = desc
        self.toff = desc["timing"]["player_time_offset"]
        self.tone_names = [t["name"] for t in desc["tones"]]
        self.ro_names = [r["name"] for r in desc["readouts"]]
        self.trigs = trig.triggers(desc)
        self.nt, self.nro = len(self.tone_names), len(self.ro_names)
        self._tables = {}
        self._tpl = {r["name"]: {} for r in desc["readouts"]}
        self.model = None
        self.ps_cmds = []          # (system time, target, word)
        self._avg = {}             # readout name -> averager configuration (see averager())
        self._streams = {}         # tone index -> (stream blocks, opens) (see tables())
        self._smem, self._stab = None, {}      # stream_memory()
        self._bits = dict(ctrl=0, der=[0] * (desc.get("bits") or {}).get("derived", 0))    # q2_bits registers
        self._thr2 = {}            # readout name -> second threshold
        self._follow = {}          # loop -> settings (follow())
        self.trace = None          # trace_with()

    def _with_pipe(self, tb):
        """The tables with the model's pipe set to the image's (description timing.player_pipe:
        the player's PIPE, 12 or 13; tables compiled with the default config carry 12)."""
        pp = self.desc["timing"].get("player_pipe", 12)
        if tb.cfg.pipe == pp:
            return tb
        tb2 = copy.copy(tb)
        tb2.cfg = dataclasses.replace(tb.cfg, pipe=pp)
        return tb2

    def tone_ramps(self, t):
        """(player CHIRP, generator ramps) of tone t from the description (missing: 0). A tone plays
        frequency and gain ramps only with both ([player] chirp = true). CHIRP = 0: the player drops
        frate, grate and the ramp end at its table read (pulses flat, frames as without the ramp, no
        flag). CHIRP = 1 before a generator without ramps: frames follow the ramp end, the generator
        plays flat, and the player sets 'unsupported'."""
        d = self.desc["tones"][self._tone(t)]
        return (bool(((d.get("player") or {}).get("params") or {}).get("CHIRP", 0)),
                bool((d.get("generator") or {}).get("ramps", 0)))

    @staticmethod
    def _no_ramps(tb):
        """Tables as a CHIRP = 0 player reads them: frate, grate 0 and the ramp end coherent."""
        tb2 = copy.copy(tb)
        tb2.pulses = [dataclasses.replace(p, frate=0, grate=0, rampEnd="coherent") for p in tb.pulses]
        return tb2

    def _tone(self, t):
        """The command target of a tone or a trigger output, by name or number."""
        tr = trig.find(self.desc, t)
        return tr["target"] if tr else t if isinstance(t, int) else self.tone_names.index(t)

    def result_bits(self, ctrl, der=()):
        """q2_bits' registers ([player] bits; Qick2Core.bits_config returns them): CTRL and the derived entries."""
        if not self.desc.get("bits"):
            raise ValueError("this image has no result bits to the players ([player] bits)")
        self._bits = dict(ctrl=ctrl, der=list(der))

    def threshold2(self, ro, thr):
        """The second threshold of a readout ([player] bits). The measurement model must then give I."""
        self._thr2[ro] = thr

    def follow(self, loop, settings):
        """One loop of q2_follow with the settings Qick2Core.follow_config returned (None: off). It needs trace_with()."""
        n = (self.desc.get("follow") or {}).get("loops", 0)
        if not 0 <= loop < n:
            raise ValueError(f"loop {loop}: this image has {n} ([follow] loops)")
        self._follow.pop(loop, None)
        if settings is not None:
            self._follow[loop] = settings

    def trace_with(self, model):
        """model(window) -> the window's trace, I or (I, Q), integers, one per R clock from the first (n = last_r - A + 1).
        It is asked before the players run, so it cannot depend on what a loop does with them: the emulator shows the times and
        values of a loop's writes for a given trace. For the closed loop see slab/sim/qick2_follow/sim_rabi.py, sim_jump.py."""
        self.trace = model

    def _follow_run(self, windows, R):
        """The loops on their windows: ([(G time, player, slot, value)], [(time as Window.bit_at_g, bit, value)]). The state bit goes the way of a
        window's second bit: q2_bits passes it on only with CTRL[31] (bits_config(second=True))."""
        slots, bits, over = [], [], {}
        for w in windows:
            for k, c in sorted(self._follow.items()):
                if w.readout != c["readout"] or not w.template.get("trace") or w.tag & c["tag_mask"] != c["tag"]:
                    continue
                if self.trace is None:
                    raise ValueError("a feedback loop follows this window: the emulator needs its trace (trace_with)")
                x = self.trace(w)
                x = np.asarray(x[c["useq"]] if isinstance(x, tuple) else x)
                if c["useq"] and x.ndim != 1:
                    raise ValueError("the loop follows Q: trace_with must give (I, Q)")
                if len(x) != w.last_r - w.A + 1:
                    raise ValueError(f"the trace has {len(x)} samples, the window {w.last_r - w.A + 1}")
                ups, fires = fo.run(c, [int(v) for v in x])
                R.follow.setdefault(k, []).append(dict(window=w.seq, updates=ups, fires=fires))
                for i, _, u, f, s in ups:
                    t = 2 * (w.A + i)
                    if c["steer"]:
                        slots.append((t + FO_SLOT_G + k, c["player"], c["slot"], u))
                    bits += [(t + FO_BIT_G, b, v) for b, v in ((c["bit"], f), (c["state_bit"] if self._bits["ctrl"] >> 31 else None, s)) if b is not None]
        return slots, bits

    def _player_bits(self, windows, more=()):
        """q2_bits: [(system time of the players' bus write, bit, value)]; more: the feedback loops' bits."""
        ctrl, der = self._bits["ctrl"], self._bits["der"]
        at = {}
        for w in windows:
            if w.tag & 0xC000:
                g = at.setdefault(w.bit_at_g, {})
                for i, v in [(w.tag & 15, w.bit)] + ([(w.tag >> 9 & 15, w.bit2)] if w.tag & 0x2000 and ctrl >> 31 else []):
                    g[i] = g.get(i, 0) | int(v)
        for t, i, v in more:
            g = at.setdefault(t, {})
            g[i] = g.get(i, 0) | int(v)
        out, dw, got = {}, {}, [{} for _ in der]          # {(time, bit): value}
        for t in sorted(at):
            out.update({(t + RO_BITS_G, i): v for i, v in at[t].items() if ctrl >> i & 1})
            for k, d in enumerate(der):
                if not ctrl >> (16 + k) & 1:
                    continue
                hit = {i: v for i, v in at[t].items() if d >> i & 1}
                got[k].update(hit)
                if hit and len(got[k]) == bin(d & 0xFFFF).count("1"):
                    n = sum(got[k].values())
                    e = (t + RO_BITS_G + RO_DER_G, d >> 28)
                    dw[e] = dw.get(e, 0) | (n & 1 if d >> 24 & 1 else int(n >= (d >> 16 & 31)))
                    got[k] = {}
        out.update(dw)                                    # one bit written both ways in one cycle: the derived value
        return sorted((t, i, v) for (t, i), v in out.items())

    def stream_memory(self, read, table=None):
        """Sequence streaming: read(byte offset, n) -> bytes of the PL memory (stream_drv.FakeMem.read), and
        the stream table the PS has written ({(tone index, stream): (base KB, bytes)}: Streams.table). The
        conductor's own writes ([conductor] stream) are added during the run. The memory answers in time here:
        what a slow memory does is stream.lockstep's subject."""
        self._smem, self._stab = read, dict(table or {})

    def tables(self, tone, tables_and_cfg, stream=(), opens=None):
        """tables_and_cfg: (cfg, (Tables, ...)) as returned by player_drv.compile_pulses, or (cfg, Tables).
        stream, opens: as Qick2Core.load_tables (with stream_memory())."""
        self._streams.pop(self._tone(tone), None)
        if stream or opens:
            self._streams[self._tone(tone)] = (list(stream), dict(opens or {}))
        cfg, tb = tables_and_cfg
        if isinstance(tb, tuple):
            tb = tb[0]
        i = self._tone(tone)
        if i >= self.nt:
            if stream or opens:
                raise ValueError("a trigger output plays no streams")
            self._tables[i] = (cfg, tb)
            return
        if ((self.desc["tones"][i].get("player") or {}).get("params") or {}).get("FRAMES"):
            tb = drv.fit_frames(tb, drv.frame_count(self.desc, i), drv.channel_name(self.desc, i))
            cfg = tb.cfg if tb.cfg.ledger else cfg
        self._tables[self._tone(tone)] = (cfg, tb)

    def template(self, ro, idx, pinc, phase=0, nm1=127, wen=0, waddr=0, thr=0, trace=0):
        self._tpl[ro][idx] = dict(pinc=pinc & 0xFFFFFFFF, phase=phase & 0xFFFFFFFF, nm1=nm1, wen=wen, waddr=waddr,
                                  thr=thr, trace=trace)

    def averager(self, ro, nbins, nrows, presum=1, shift=0):
        """Configure the averager on readout ro (as Qick2Core.avg_configure; enabled and cleared).
        The emulator keeps its bookkeeping: which windows it accepts, per row the count of
        complete windows, and its counters (Result.avg[ro]); the sums need the trace, which only
        the board (or the RTL bench) has."""
        if not any(a["readout_name"] == ro for a in self.desc.get("averagers", [])):
            raise ValueError(f"readout {ro} has no averager in this build")
        self._avg[ro] = dict(nbins=nbins, nrows=nrows, presum=presum, shift=shift)

    def _avg_window(self, name, w, R):
        """q2_avg's window rules (slab/notes/qick2-avgcap.md 12.3) on one window of readout name."""
        cfg = self._avg.get(name)
        if cfg is None or not w.template.get("trace"):
            return                          # no trace: the averager sees nothing
        st = R.avg.setdefault(name, dict(accepted=0, late=0, row=0, off=0, ignored=0, length=False,
                                         count=[0] * cfg["nrows"], bad=[0] * cfg["nrows"]))
        n = ((w.sub_r + w.template["nm1"]) >> 3) + 1          # trace samples: one per R clock covered
        p = w.tag & 0x7FFF
        if w.tag & 0x8000:
            st["ignored"] += 1
        elif w.late or w.ovl:
            st["late"] += 1
        elif p >= cfg["nrows"]:
            st["row"] += 1
        else:
            st["accepted"] += 1
            full = cfg["nbins"] * cfg["presum"]
            if n != full:
                st["length"] = True
            if n >= full:
                st["count"][p] += 1
            elif n >= cfg["presum"]:
                st["bad"][p] += 1

    def measure_with(self, model):
        self.model = model

    def run_aligned(self, words, mode, mark, **kw):
        """run_conductor with the start chosen so that the first MARK equals ``mark`` (a value read
        from the board or the RTL): every time the program derives from it is then exact."""
        r0 = self.run_conductor(words, mode=mode, t_run=0, **kw)
        if not r0.marks:
            raise ValueError("the program writes no MARK to align on")
        return self.run_conductor(words, mode=mode, t_run=mark - r0.marks[0], **kw)

    def ps_push(self, t, target, word):
        self.ps_cmds.append((t, target, word))

    # ------------------------------------------------------------------ the run
    def run_conductor(self, words, mode=0, t_run=0, until=None, max_instr=2_000_000, params=None):
        """Run a conductor program (the .hex words) from system time t_run; params: the words
        the PS writes to the parameter block (sw/qick2.h Q2_PARAMS) before the run. Returns a Result."""
        cd = self.desc["conductor"]
        if cd is None:
            raise ValueError("this build has no conductor")
        R = Result()
        ck = cd.get("clock", "G")
        div = 2 if ck == "G/2" else 1
        # conductor.cmd_slice: a register slice per target, +1 G to every command (players: exactly 1 G,
        # measured). A readout takes its word at an R edge: a conductor on G/2 hands words to the merge at
        # a fixed R phase, so the extra G always misses an R edge there (+1 R, measured in run_core.py's
        # loop case); a PS word (and a conductor on G) arrives at either phase, +0 or +1 R.
        sl = self.desc.get("timing", {}).get("cmd_slice_clocks", 0)
        sl_ro = 2 * sl if ck == "G/2" else sl
        st = dict(t=t_run, staged=[0] * 6, res_v=False, res_b=0, mode=mode, nres=[], tlat=0)
        ro_state = {n: dict(queue=[], busy_until=-1, e_prev=None, seq=0) for n in self.ro_names}
        pending = []               # windows whose bit is not yet at the conductor: (t_bit, bits)
        nt = len(self.tone_names)

        def now():
            return t_run + div * cpu.cycles

        def deliver(upto):
            # result words reach the conductor in time order
            pending.sort(key=lambda p: p[0])
            while pending and pending[0][0] <= upto:
                tb, word = pending.pop(0)
                st["res_v"], st["res_b"] = True, word

        # [conductor] stream: the table's history (system time, client, stream, KB, bytes), the own stream's words
        cst = dict(reg={}, hist=[(-1, k, i, kb, n) for (k, i), (kb, n) in self._stab.items()], words=[], hi=0)

        def entry(client, idx, t):
            e = [h for h in cst["hist"] if h[1:3] == (client, idx) and h[0] <= t]
            if not e or self._smem is None:
                raise ValueError(f"stream {idx} of client {client} was opened but never written")
            kb, n = e[-1][3:]
            return self._smem(kb * 1024, n + -n % 64)[:n]

        def stream_io(o, value):
            if value is None:
                if o == 0x10:                    # DATA: the next word (its upper half is then in DATA_HI)
                    if not cst["words"]:
                        raise Halt("read past the conductor's own stream: the program would wait forever")
                    w = cst["words"].pop(0)
                    cst["hi"] = w >> 32
                    return w & 0xFFFFFFFF
                if o == 0x14:
                    return cst["hi"]
                if o == 0x18:
                    return int(bool(cst["words"])) << 31 | 1 << 30 | min(len(cst["words"]), 2048)
                if o == 0x1C:
                    return (1 << nt) - 1
            elif o == 0x08:
                if value >> 4 <= nt:             # the answer comes when the entry is in the table
                    cst["hist"].append((now(), value >> 4, value & 15, cst["reg"][0], 8 * cst["reg"][4]))
            elif o == 0x0C:
                cst["words"] = [int(x) for x in np.frombuffer(entry(nt, value & 15, now()), dtype="<u8")]
            else:
                cst["reg"][o] = value
            return 0

        acc = [0]
        rw = self.desc.get("result_bits", 16)     # q2_cond RW: 16, or 32 with more than 16 readouts

        def window(target, word, t_push, extra=0):
            k = target - nt
            name = self.ro_names[k]
            T = (word >> 32) & ((1 << 48) - 1)
            idx = (word >> 152) & 0xFFF
            data = word & 0xFFFFFFFF
            sub, tag = data & 3, data >> 16
            tpl = self._tpl[name].get(idx)
            if tpl is None:
                raise ValueError(f"readout {name}: template {idx} was not written")
            S, sub_r = T >> 1, ((T & 1) << 2) | sub
            arrive = ((t_push + extra) >> 1) + RO_CMD_LAT
            rs = ro_state[name]
            # the readout's rules (qick2_ro_tone): start at S if free and on time, else late/overlap
            q = (sub_r + tpl["nm1"]) >> 3
            earliest = max(arrive + RO_DLO + 1, rs["busy_until"] + 1)
            late = ovl = 0
            if S >= earliest:
                A = S
            else:
                A = earliest
                if rs["e_prev"] is not None and S <= rs["e_prev"]:
                    ovl = 1
                else:
                    late = 1
            rs["busy_until"], rs["e_prev"] = A + q, A + q
            w = Window(readout=name, index=k, T=T, sub=sub, n0=4 * T + sub, S=S, sub_r=sub_r, tag=tag,
                       template=dict(tpl), arrive_r=arrive, A=A, late=late, ovl=ovl, dropped=0,
                       last_r=A + q, seq=rs["seq"])
            rs["seq"] += 1
            out = self.model(w) if self.model is not None else 0
            if isinstance(out, tuple):
                w.I, w.Q, w.bit = out[:3]
                w.bit2 = out[3] if len(out) > 3 else int(w.I >= self._thr2.get(name, 0))
            else:
                w.I, w.Q, w.bit = None, None, int(out)
            w.bit_at_g = 2 * (w.last_r + RO_RES_LAT) + RO_RB_TO_G
            R.windows.append(w)
            if tag & 0xC000:
                # q2_core's collector: only windows with tag[15] or tag[14] write their bit
                bi = tag & (rw - 1)             # bit index: tag[3:0], tag[4:0] with a 32-bit word
                if tag & 0x2000 and self._bits["ctrl"] >> 31:
                    b2 = tag >> 9 & 15          # [player] bits: the second threshold's bit
                    if w.bit2 is None:
                        raise ValueError("a window asks for its second bit: the measurement model must give (I, Q, bit)")
                    acc[0] = (acc[0] & ~(1 << b2)) | (int(w.bit2) << b2)
                acc[0] = (acc[0] & ~(1 << bi)) | (int(w.bit) << bi)
            self._avg_window(name, w, R)
            if tag & 0x8000:
                pending.append((w.bit_at_g + CDC_RES[ck], acc[0]))
                acc[0] = 0

        def io(addr, value, n):
            o = addr - IO_BASE
            t = now()
            deliver(t)
            if 0x200 <= o < 0x220 and cd.get("stream"):
                return stream_io(o - 0x200, value)
            if value is None:
                if o == 0x00:
                    return (int(st["res_v"]) << 31) | (st["res_b"] & 0xFFFF)
                if o == 0x04:
                    if not st["res_v"]:
                        if not pending:
                            raise Halt("RES_WAIT with no window outstanding: the program would wait forever")
                        tb = min(p[0] for p in pending)
                        cpu.cycles += max(0, -(-(tb - t) // div))
                        deliver(now())
                    return st["res_b"] & 0xFFFF
                if o == 0x10:                    # RES_HI
                    return st["res_b"] >> 16
                if o == 0x08:
                    st["tlat"] = t
                    return t & 0xFFFFFFFF
                if o == 0x0C:
                    return (st["tlat"] >> 32) & 0xFFFF
                if o == 0x18:
                    return st["mode"]
                if o == 0x3C:
                    return len(R.pushes)
                raise Halt(f"read of conductor register 0x{o:x} not modelled")
            if o == 0x14:
                st["res_v"] = False
            elif o == 0x18:
                R.marks.append(value)
            elif o == 0x1C:
                R.done = t
            elif 0x20 <= o <= 0x34:
                st["staged"][(o - 0x20) // 4] = value
            elif o == 0x38:
                word = sum(v << (32 * i) for i, v in enumerate(st["staged"]))
                R.pushes.append((t, value, word))
                if nt <= value < nt + self.nro:
                    window(value, word, t, CDC_CMD[ck] + sl_ro)
            else:
                raise Halt(f"write of conductor register 0x{o:x} not modelled")
            return 0

        cpu = RV32(words, cd["memory_kb"] * 1024, io)
        for k, wv in enumerate(params or []):
            struct.pack_into("<I", cpu.mem, cd["memory_kb"] * 1024 - PARAMS_OFFSET + 4 * k, wv & 0xFFFFFFFF)
        for (t, tg, w) in self.ps_cmds:
            if nt <= tg < nt + self.nro:
                window(tg, w, t, sl)
        try:
            while cpu.ninstr < max_instr:
                cpu.step()
        except Halt as e:
            if str(e):
                raise RuntimeError(str(e))
        R.ninstr = cpu.ninstr
        R.ram = bytes(cpu.mem)      # what the program left in the conductor's RAM
        # tone players on every command (PS and conductor), from their arrival times
        until = until or (now() + 2000)
        allcmd = [(t + CMD_DELAY + sl, tg, w) for (t, tg, w) in self.ps_cmds] + \
                 [(t + CMD_DELAY + CDC_CMD[ck] + sl, tg, w) for (t, tg, w) in R.pushes]
        fslots, fbits = self._follow_run(R.windows, R) if self._follow else ([], [])
        rbits = self._player_bits(R.windows, fbits) if self.desc.get("bits") else []
        outs = list(enumerate(self.tone_names)) + [(x["target"], x["name"]) for x in self.trigs]
        for i, name in outs:
            if i not in self._tables:
                continue
            tr = trig.find(self.desc, i) if i >= nt else None
            cfg, tb = self._tables[i]
            # a multi-tone block's player runs `lead` cycles ahead (its T_OFF): a command reaches it
            # that much later in its own time; its pulse times keep the others' meaning at the DAC
            lead = 0 if tr else self.desc["tones"][i].get("player", {}).get("lead", 0)
            sched = sorted((t + self.toff + lead, w) for (t, tg, w) in allcmd if tg == i)
            if not sched:
                continue
            t0 = sched[0][0] - 10
            chirp, gramps = (False, False) if tr else self.tone_ramps(i)
            tbr = self._with_pipe(tb) if chirp else self._no_ramps(self._with_pipe(tb))
            if i in self._streams:
                sb, op = self._streams[i]
                pl = StreamPlayer(tbr, [], stream=sb, opens=op)
                pl.reader = lambda i=i, pl=pl, t0=t0 - self.toff - lead: MemReader(lambda k: entry(i, k, t0 + pl.t))
            else:
                pl = Player(tbr)
            R.players[name] = pl
            # a loop's slot write waits for the first cycle without a command; the newest value counts
            busy, mine = {t for t, _ in sched}, sorted((t + self.toff + lead, s, u) for t, p, s, u in fslots if p == i)
            for j, (t, s, u) in enumerate(mine):
                while t in busy:
                    t += 1
                if t >= t0 and (j + 1 == len(mine) or t < mine[j + 1][0]):
                    sched.append((t, drv.cmd_slot(s, u)))
            inp = drv.cmd_inputs(sorted(sched), cfg, t0)
            for t, b, v in rbits:
                if t + self.toff + lead >= t0:
                    inp.setdefault(t + self.toff + lead - t0, Inp()).bus.append((b, v))
            res = pl.run(until + self.toff + lead - t0, inp)
            # 'unsupported': a sub-clock start (the generators play whole clocks), or a ramp the
            # generator cannot play (then the records it plays are flat)
            unsup = any(e.sub for e in res.pulses)
            if chirp and not gramps and any(e.frate or e.grate for e in res.pulses):
                unsup = True
                res.log = [(r[0], dataclasses.replace(r[1], frate=0, grate=0)) + tuple(r[2:]) if r[0] == "pulse" else r
                           for r in res.log]
            res.t0 = t0
            if tr:
                R.trigs[name] = res
                inv = [x in tr["invert"] for x in tr["pins"]]
                ed = trig.edges(trig.records(res), len(tr["pins"]), sum(1 << k for k, x in enumerate(inv) if x))
                dt = self.desc["timing"]["dac_latency"] - self.toff
                for k, pin in enumerate(tr["pins"]):
                    out, cur = [], int(inv[k])
                    for t, lv in ed:
                        if lv >> k & 1 != cur:
                            cur = lv >> k & 1
                            out.append((t + dt, cur))
                    R.pins[pin] = out
            else:
                R.tones[name] = res
            R.unsupported[name] = unsup
        R.flags = {n: dict(late=r.flags.late, overlap=r.flags.overlap, stale=r.flags.stale, underrun=r.flags.underrun)
                   for n, r in {**R.tones, **R.trigs}.items()}
        return R
