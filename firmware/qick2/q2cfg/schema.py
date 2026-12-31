"""The QICK II build configuration: one file per build, checked here.

A configuration is TOML (written by hand) or JSON (written by a program, e.g. a web form);
both give the same dictionary. `load()` reads it, `normalize()` fills defaults and checks
everything, and returns the normalized dictionary or raises ConfigErrors with every
problem found (not just the first). Each problem names the place in the file, says what
is wrong, and says what to do.

The format is described field by field in SCHEMA below; `python3 q2cfg.py schema` prints it.
"""
import copy
import json
import re

from . import board

SCHEMA_VERSION = 1
BOARDS = ("zcu216-rfbv2",)
CHANNEL_KINDS = ("full-band", "band-limited", "multi-tone")
IMPLEMENTED_CHANNEL_KINDS = ("full-band",)
READOUT_KINDS = ("full-band", "ddc")
START_QUEUES = (8, 16, 32)   # 64: 23k LUT per player and -0.72 ns in synthesis at 599 MHz (a redesign)
WINDOW_QUEUES = tuple(range(2, 17)) + (32, 64, 128)
IMPLEMENTED_READOUT_KINDS = ("full-band",)
CONDUCTOR_CORES = ("riscq",)
CAPTURE_TYPES = ("q2_capture", "q2_rawcap")
RAWCAP_WORDS = (4096, 8192, 16384, 32768, 65536)
AVG_RL = 4              # q2_avg and q2_rawcap memory read latency (R clocks) in the builds
AVG_EVD = 22            # q2_avg EVD: readout ev_dec to the first trace sample (R clocks), confirmed by run_core.py

PLACE_DIRECTIVES = ("EarlyBlockPlacement", "Default", "Explore", "ExtraTimingOpt", "ExtraNetDelay_high",
                    "AltSpreadLogic_high", "AltSpreadLogic_medium", "SSI_SpreadLogic_high", "WLDrivenBlockPlacement")

# Field-by-field description (also what a web form would show). Types: str, int, bool,
# list, table; "default" is used when the field is absent.
SCHEMA = {
    "name": dict(type="str", required=True, doc="build name: lower-case letters, digits and '-' (it names the output files)"),
    "description": dict(type="str", default="", doc="one line for people"),
    "floorplan": dict(type="str", default="tone-rows", choices=("tone-rows", "none", "pairs"), doc="placement: tone-rows puts each tone's player and generator in one clock-region row by its UltraRAM (up to 5 tones); pairs gives each tone's player and generator two clock-region rows X0..X3 near its DAC tile, readouts and captures and the summing stages the columns beside the converters (up to 4 tones, 3 with UltraRAM envelopes; nothing else constrained); none leaves placement to Vivado"),
    "player.pipe": dict(type="int", default=12, doc="12 or 13: the tone player's PIPE (lab/qick2-player-build c657644e). 13 adds an emitter stage after the pulse RAM (a record emitted at t reaches the dispatcher's FIFO at t + 13): the same pulses at the same times; which programs raise late / underrun flags follows the model's Cfg.pipe, carried in the description (timing.player_pipe) for the emulator. Left out of the normalized configuration at 12"),
    "player.chirp": dict(type="bool", default=False, doc="frequency and gain ramps (chirps) on every single tone: its player built with CHIRP = 1 and a 240-bit wave word carrying frate and grate (qick2_player_axi RAMP_WORD = 1), its generator with RAMPS = 1 (axis_sg_b_v1, gain order 1). The ramped core is 2 G later (RAMP_CLOCKS): Q2_DAC_LATENCY grows by 2 for the whole image and a multi-tone block's player leads 2 G less, so every tone still meets at the DAC. Multi-tone blocks have no ramps (their players stay CHIRP = 0, which drops ramps silently). The description says per tone (player.params.CHIRP, generator.ramps). Cost per tone: see `q2.py estimate`. Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "player.slim": dict(type="bool", default=False, doc="players and single-tone generators with about half the LUTs (SLIM = 1, slab/notes/qick2-slim-player.md): same pulses and flags; old tProc wave words are dropped and set 'unsupported', the player's DATA registers read 0. The player's pipeline is 9 G shorter (SLIM_CLOCKS): T_OFF 11, Q2_PLAYER_OFFSET 6 and Q2_DAC_LATENCY 9 less. Not together with chirp or pipe = 13 (not simulated). Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "player.stream": dict(type="bool", default=False, doc="blocks whose pulses come from the PL DDR4 memory (sequence streaming, slab/notes/qick2-stream-rtl.md): players with STREAM = 1, a 16 KB ring and an unpacker per tone, one shared reader (q2_stream, region 3), and the PL DDR4 controller in the shell, which the PS writes through its second port at 0x5_0000_0000. Needs slim = true. Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "player.frame_count": dict(type="int", default=3, doc="with player.frames: phase frames of every channel that does not set its own (channels[].frame_count), 1 to 8. A pulse, table or command that names a frame at or above the count is refused by the library, naming the channel; the player itself reads 0, changes no frame and sets the 'unsupported' flag"),
    "player.frames": dict(type="bool", default=False, doc="player.frame_count phase frames per tone instead of two, each with a rate, set as well as add, and a value prepared for the next load (qick2_player_axi FRAMES = 1, slab/notes/qick2-frames.md). Needs slim = true. Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "follow.loops": dict(type="int", default=0, doc="feedback during a measurement (q2_follow, region 5, slab/notes/qick2-follow.md): 1 or 2 loops that filter a readout's trace and steer a player's slot or write result bits; needs player.bits"),
    "player.bits": dict(type="bool", default=False, doc="the readouts' result bits go straight to every tone player (q2_bits, region 4, slab/notes/qick2-bits.md), with derived bits (parity, at least n of m) and a second threshold per readout, so a branch needs no conductor. Off after a load until its CTRL is written. Needs a readout, at most 16. Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "player.start_queue": dict(type="int", default=8, doc="startAt commands each tone player holds before their times (8, 16, 32; power of two; 64 needs a redesign of the queue). One more is dropped and sets the player's cmd_lost flag. Each slot has its own time comparators: see the cost in slab/notes/qick2-top.md, \"Queue depths\". Left out of the normalized configuration at 8"),
    "dac_power": dict(type="str", default="20mA", doc="RF-DAC output current mode: \"20mA\" (default, as the stock and lab tProc designs: DAC_AVTT stays 2.5 V) or \"VOP\" (variable output power; the library raises DAC_AVTT to 3.0 V on load). The normalized configuration names 20mA and leaves VOP out, so the images built before 12-27, when VOP was the default, keep their hash"),
    "place_directive": dict(type="str", default="EarlyBlockPlacement", doc="Vivado place_design directive of the build: " + ", ".join(PLACE_DIRECTIVES) + " (left out of the normalized configuration when it is the default, so existing configurations keep their hash)"),
    "board": dict(type="str", default="zcu216-rfbv2", choices=BOARDS, doc="the hardware: ZCU216 with the QICK-box RF board v2"),
    "clocks.plan": dict(type="str", default="integer", choices=("integer",), doc="clock plan (slab/notes/clock-plan.md); only the integer plan"),
    "clocks.N": dict(type="int", default=39, doc="tile PLL feedback divider: B = 7.68 N MHz, DAC 32 B, ADC 8 B, generator clock G = 2 B, readout clock R = B. 39: DAC 9584.64 MS/s, G 599.04 MHz (the measured blocks' clock)"),
    "clocks.tile_sync": dict(type="bool", default=False, doc="RF converter multi-tile sync (slab/notes/qick2-phase.md, section 5.1): the fabric clocks come from the clock chip (PL_CLK / 4 on a SYSREF edge, one MMCM) instead of a DAC tile, and the library aligns every tile in use to SYSREF after each load, so the path delay is meant to be the same after every load. Needs N = 36 or 40 (with another N the MMCM locks in one of several phases). Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "rf_board.present": dict(type="bool", default=True, doc="the RF board (QICK box) is fitted; its control (SPI, GPIO) and output gate are built in"),
    "rf_board.dac_slots": dict(type="list", default=["rf_out", "dc_out", "rf_out", "none"], doc="card per DAC slot 0-3: rf_out, dc_out, balun_out, none (DAC tile t feeds slot t)"),
    "rf_board.adc_slots": dict(type="list", default=["rf_in", "none", "rf_in", "rf_in"], doc="card per ADC slot 0-3: rf_in, dc_in, balun_in, none (ADC tiles 1, 2 feed slots 0-3)"),
    "channels": dict(type="list", default=[], doc="DAC channels (array of tables [[channels]])"),
    "channels[].name": dict(type="str", doc="channel name (default ch<i>)"),
    "channels[].dac": dict(type="str", required=True, doc="converter: tile and block, e.g. \"00\" (DAC tile 0 = 228, block 0)"),
    "channels[].frame_count": dict(type="int", default=None, doc="with player.frames: phase frames of each of this channel's tones, 1 to 8 (a multimode channel needs one per mode); absent: player.frame_count"),
    "channels[].kind": dict(type="str", default="full-band", choices=CHANNEL_KINDS, doc="full-band: every tone computed at the DAC rate (16 samples per G clock). band-limited, multi-tone: not built yet"),
    "channels[].tones": dict(type="list", default=[{}], doc="tones summed on this DAC (array of tables [[channels.tones]]); each has its own player and generator"),
    "channels[].tones[].name": dict(type="str", doc="tone name (default <channel>.t<k>)"),
    "channels[].tones[].kind": dict(type="str", default="single", choices=("single", "multi"), doc="single: one tone (player and generator). multi: one player plays `count` tones summed on this DAC (q2_mtone, slab/notes/qick2-top.md), each its own frequency, phase and gain from a table of `sets`; they share start, length, envelope and output mode. Left out of the normalized configuration when single"),
    "channels[].tones[].count": dict(type="int", default=6, doc="multi: tones of the block, 2..16"),
    "channels[].tones[].sets": dict(type="int", default=16, doc="multi: tone sets (frequency, phase, gain of every tone), a power of two 1..256; a pulse picks one with the low bits of its frequency word"),
    "channels[].tones[].band": dict(type="str", default="full", choices=("full", "limited"), doc="multi: full (q2_mtone: every tone its own generator core at the DAC rate) or limited (q2_mtbl: the tones made and summed at complex baseband, 1075.2 MS/s at N = 35, interpolated by 8 and mixed by one core at the set's centre frequency; tones within +-0.4 x 1075.2 MHz = +-430 MHz of the centre, image rejection 78.7 dB; slab/notes/qick2-top.md). Left out when full"),
    "channels[].tones[].envelope_words": dict(type="int", default=4096, doc="envelope memory, words of 16 samples: 32-64 LUT RAM, 128-512 block RAM (8 RAMB36), 1024-4096 UltraRAM (8 URAM; 4096 = 6.8 us at 9.58 GS/s); below 1024 needs the generator's memory-type option (not yet: estimate only); 8192 and 16384 designed, not built. A band-limited block (band = limited) keeps only two of the 16 lanes of each word, in block RAM at any depth: 4096 words = 8 RAMB36 and no UltraRAM (7.6 us at N = 35)"),
    "captures": dict(type="list", default=[], doc="raw ADC captures (array of tables [[captures]])"),
    "captures[].name": dict(type="str", doc="capture name (default cap<i>)"),
    "captures[].adc": dict(type="str", required=True, doc="converter: tile and block, e.g. \"20\""),
    "captures[].words": dict(type="int", default=4096, doc="words of 8 samples. type q2_capture: 512..4096 (4096 = 32768 samples = 13.7 us at 2.396 GS/s); type q2_rawcap: 4096..65536, a power of 2 (32768 = 109 us at 2.396 GS/s, 16 UltraRAM)"),
    "captures[].type": dict(type="str", default="q2_capture", choices=CAPTURE_TYPES, doc="q2_capture: block RAM read directly by the PS (up to 4096 words); q2_rawcap: UltraRAM (2 URAM per 4096 words), read page by page through the same 64 KB data region (PAGE register), slab/notes/qick2-avgcap.md section 12.7. Left out of the normalized configuration when q2_capture"),
    "readouts": dict(type="list", default=[], doc="QICK II readouts (array of tables [[readouts]]): window integration with weights, a result per window, its bit on the result bus to the conductor"),
    "readouts[].name": dict(type="str", doc="readout name (default ro<i>)"),
    "readouts[].adc": dict(type="str", required=True, doc="converter: tile and block, e.g. \"20\" (may also be captured)"),
    "readouts[].window_queue": dict(type="int", default=4, doc="windows the readout holds before they start (2..16, 32, 64, 128). One more is dropped (flag dropped, first fault kind 3). Up to 16 costs nothing (the queue is a 16-deep LUT RAM); 64 about 150 LUT more per readout (a 64-deep LUT RAM of 215-bit records). Left out of the normalized configuration at 4"),
    "readouts[].kind": dict(type="str", default="full-band", choices=READOUT_KINDS, doc="full-band: mix and integrate all 8 samples per R clock in the fabric (23 DSP). ddc: the converter's mixer (designed, not built)"),
    "readouts[].weight_clocks": dict(type="int", default=1024, doc="integration-weight memory, R clocks (8 samples each): 256, 512, 1024, 2048 or 4096 (1024 = 3.4 us)"),
    "readouts[].templates": dict(type="int", default=16, doc="window templates (frequency, phase, length, weights, threshold) a window command picks from: 4, 8, 16, 32 or 64"),
    "readouts[].averager": dict(type="table", default=None, doc="optional on-chip averager q2_avg on this readout's trace (slab/notes/qick2-avgcap.md section 12): sums I, Q, I^2+Q^2 by (row p = window tag[14:0], time bin); table with aw, rb, mem"),
    "readouts[].averager.aw": dict(type="int", default=15, doc="table entries 2^aw (rows x bins), 10..16, 144 bit each: 15 = 16 UltraRAM, 16 = 32"),
    "readouts[].averager.rb": dict(type="int", default=12, doc="rows (parameter values) up to 2^rb, 4..12 (66-bit headers in block RAM)"),
    "readouts[].averager.mem": dict(type="str", default="ultra", choices=("ultra", "block"), doc="table memory: ultra, or block (aw <= 12)"),
    "readouts[].results": dict(type="int", default=1024, doc="result FIFO depth for the PS: 512, 1024, 2048 or 4096 results"),
    "triggers": dict(type="list", default=[], doc="digital (trigger) outputs (array of tables [[triggers]], slab/notes/qick2-triggers.md): each is a tone player whose pulses set pins instead of playing on a DAC, so triggers have blocks, loops, slots and feedback; at most 8 (left out of the normalized configuration when empty, so existing configurations keep their hash)"),
    "triggers[].name": dict(type="str", doc="name (default trig<i>)"),
    "triggers[].pins": dict(type="list", required=True, doc="its pins, 1 to 8, bit 0 of the pattern first, e.g. [\"PMOD0_0\", \"PMOD0_1\"]: PMOD0_0..7, PMOD1_0..7 (1.8 V; PMOD0_k is where the stock and lab images put tProc trigger k). Pins of one output share its timing; give pins that need overlapping pulses of their own to different outputs"),
    "triggers[].invert": dict(type="list", default=None, doc="those of its pins that idle high and go low for a pulse (active low), from configuration on; can be changed at run time"),
    "conductor": dict(type="table", default=None, doc="the conductor processor (step 2): table with core, memory_kb"),
    "conductor.core": dict(type="str", default="riscq", choices=CONDUCTOR_CORES, doc="RISC-Q without predictors, multiplier operands registered, Zicond (slab/notes/qick2-conductor-cores.md)"),
    "conductor.memory_kb": dict(type="int", default=16, doc="program and data memory, KB (power of 2, 4..64)"),
    "conductor.helper": dict(type="bool", default=True, doc="helper registers (q2_helper: masked extract, popcount, lookup table, stalling waits)"),
    "channels[].output_options": dict(type="bool", default=False, doc="DAC output options in the channel's sum stage (q2_dacopt, slab/notes/qick2-dac-floor.md): DC offset, dither (white, high- or low-pass, +-2^K codes), raw codes (constant, square wave, slow ramp), rounding to the RF-DAC's 14 bits; host registers, off by default (then bit for bit the plain sum, same latency). About 3.8k LUT and 2.0k FF per channel (out-of-context, 537.6 MHz, met by 6 ps). Left out of the normalized configuration when false"),
    "channels[].band_MHz": dict(type="list", default=None, doc="optional [low, high] output band of the channel (MHz): checked against the DAC's Nyquist-zone edges"),
    "readouts[].band_MHz": dict(type="list", default=None, doc="optional [low, high] band the readout must see (MHz), e.g. the resonators: checked against the ADC's Nyquist-zone edges (an edge inside folds the two sides onto each other)"),
    "zone_guard_MHz": dict(type="float", default=50.0, doc="a declared band closer than this to a Nyquist-zone edge (n fs / 2) gets a warning"),
    "generator": dict(type="table", default={}, doc="generator (axis_sg_b_v1) build options, the same for every tone: table with pipe_in, pipe_ph, pipe_dsp, pipe_out"),
    "generator.pipe_in": dict(type="int", default=0, doc="0 or 1. 1: a per-lane register of the lane inputs (+1 G of DAC latency; F's zc_f -> f1 paths)"),
    "generator.pipe_ph": dict(type="int", default=0, doc="0 or 1. 1: the phase add split in two with its carry registered (+1 G; F's ph2 -> th paths)"),
    "generator.pipe_dsp": dict(type="int", default=0, doc="0..3. bit 0: second input register of the y multiply, bit 1: of the carrier x envelope multiply (+1 G per bit)"),
    "generator.pipe_out": dict(type="int", default=0, doc="0 or 1. 1: register the saturated sample before the output mux (+1 G; F's y -> dout paths)"),
    "conductor.cmd_slice": dict(type="bool", default=False, doc="a register slice (q2_axis_skid: two-entry skid buffer, every output a register, full throughput) per command target between the command merge (conductor and PS) and the player or readout, so the conductor's commands no longer cross the device combinationally to every target (x16-ref, 12-20: -0.064 ns on u_ccdc -> player cw). Commands then reach players and readouts 1 G later (the emulator and the description's timing follow). Left out of the normalized configuration when false, so existing configurations keep their hash"),
    "conductor.stream": dict(type="bool", default=False, doc="with [player] stream: the conductor writes stream addresses and reads a stream of its own (registers 0x1000_0200, sw/qick2.h q2_stream_*)"),
    "conductor.clock": dict(type="str", default="G/2", choices=("G", "G/2"), doc="the conductor's clock: G/2 (the R clock, 299.52 MHz at N = 39; registered crossings to the players and from the readouts) or G (599.04 MHz: the RISC-Q core met it alone by 12 ps and fails inside the core in a full design)"),
}


class ConfigErrors(Exception):
    """Every problem found in a configuration; str() lists them one per line."""

    def __init__(self, problems):
        self.problems = problems
        super().__init__("\n".join(problems))


def load(path):
    """Read a configuration file (.toml or .json) into a dictionary."""
    text = open(path, "rb").read()
    if str(path).endswith(".json"):
        return json.loads(text)
    import tomllib
    try:
        return tomllib.loads(text.decode())
    except tomllib.TOMLDecodeError as e:
        raise ConfigErrors([f"{path}: not valid TOML: {e}. Check quotes and brackets on that line."])


MT_MAX = 16            # tones in one multi-tone block
MT_CHANNEL_MAX = 8     # tones summed on one DAC (q2_sum in one G clock; 7 measured, see the notes)
MT_LAT = 4             # clocks a multi-tone block adds before its generator cores (table read, gain product)


def result_bits(c):
    """Bits of the conductor's result word: 16, or 32 when the build has more than 16 readouts
    (q2_cond RW; the upper half is read at RES_HI)."""
    return 32 if len(c.get("readouts") or []) > 16 else 16


def subtones(tn):
    """Output words a tone entry puts on its DAC's sum: 1, or count for a full-rate multi-tone block
    (a band-limited block sums its tones itself)."""
    n = tn.get("count", 6)
    if tn.get("kind") != "multi" or tn.get("band", "full") == "limited":
        return 1
    return n if isinstance(n, int) else 1


def has_multi(c, band=None):
    return any(tn.get("kind") == "multi" and (band is None or tn.get("band", "full") == band)
               for ch in c.get("channels", []) for tn in ch.get("tones", []))


def mtbl_lat(count, c):
    """Clocks the band-limited block (q2_mtbl_top DMAX) adds before its generator core: carrier and
    offsets (6 + LK), the baseband (13 + LK), the three half-band stages (17 + 11 + 9), the ring
    write (2) and one clock, less the core's envelope read-ahead (EC = 16 + PIPE_IN + PIPE_PH);
    LK = ceil(log2 count). The bench (slab/sim/qick2_mtbl) prints DMAX for each configuration."""
    g = c.get("generator") or {}
    lk = (count - 1).bit_length() if count > 1 else 0
    return 2 * lk + 43 - g.get("pipe_in", 0) - g.get("pipe_ph", 0)


def block_lat(tn, c):
    """Clocks a tone entry's block adds before its generator core(s): 0 single, MT_LAT full-rate
    multi-tone, mtbl_lat band-limited."""
    if tn.get("kind") != "multi":
        return 0
    if tn.get("band", "full") == "limited":
        return mtbl_lat(tn.get("count", 6), c)
    return MT_LAT


def player_start_queue(c):
    """startAt commands a tone player holds (qick2_player CMDQ)."""
    return (c.get("player") or {}).get("start_queue", 8)


def cmd_slice_clocks(c):
    """G cycles the command register slices (conductor.cmd_slice) add between the command merge
    and every player and readout: 1 with the option, else 0. A command from the conductor or the
    PS reaches its target this much later; command times (startAt T, window S) keep their meaning."""
    return 1 if (c.get("conductor") or {}).get("cmd_slice") else 0


RAMP_CLOCKS = 2   # G cycles the ramped generator core (RAMPS = 1) adds: measured, firmware/qick2/sim/run_core.py


def player_chirp(c):
    """[player] chirp: frequency and gain ramps on every single tone (players CHIRP = 1 with the
    240-bit wave word, generators RAMPS = 1)."""
    return bool((c.get("player") or {}).get("chirp", False))


SLIM_CLOCKS = 9   # G cycles a CHIRP = 0 player is shorter with SLIM = 1 (P_OUT 6, not 15): qick2_player.sv


def player_slim(c):
    """[player] slim: players and single-tone generators with SLIM = 1."""
    return bool((c.get("player") or {}).get("slim", False))


def player_stream(c):
    """[player] stream: stream blocks from the PL DDR4 memory (q2_stream)."""
    return bool((c.get("player") or {}).get("stream", False))


def player_frames(c):
    """[player] frames: phase frames with rates (frame_count of them per tone)."""
    return bool((c.get("player") or {}).get("frames", False))


TRIG_MAX = 8          # trigger outputs of one image (regions 240..255: player and pins of each)


def triggers(c):
    """The trigger outputs of a normalized configuration ([[triggers]]; absent: none)."""
    return c.get("triggers") or []


FRAME_COUNT = 3       # default of player.frame_count


def frame_count(c, ch):
    """Phase frames of the tones of channel ch (its index), 1..8, with [player] frames."""
    return c["channels"][ch].get("frame_count", c["player"].get("frame_count", FRAME_COUNT))


def _frame_count(v, where, on, p):
    if not on:
        p.append(f"{where}: needs [player] frames = true.")
    elif isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 8:
        p.append(f"{where} = {v!r}: an integer from 1 to 8.")


BITS_DERIVED = 4      # derived entries of q2_bits


def follow_loops(c):
    """[follow] loops: feedback loops from a readout's trace to a player (q2_follow); 0: none."""
    return int((c.get("follow") or {}).get("loops", 0))


def player_bits(c):
    """[player] bits: readout result bits wired to every player (q2_bits)."""
    return bool((c.get("player") or {}).get("bits", False))


def cond_stream(c):
    """[conductor] stream: the conductor writes stream addresses and reads a stream of its own."""
    return bool((c.get("conductor") or {}).get("stream", False))


def tone_ramps(tn, c):
    """Does this tone entry play ramps? Single tones with [player] chirp; never a multi-tone block."""
    return player_chirp(c) and tn.get("kind") != "multi"


def gen_ramp_clocks(c):
    """G cycles the ramps add between player and DAC (RAMP_CLOCKS with [player] chirp, else 0): a
    single tone's generator core is that much later; Q2_DAC_LATENCY follows, like the pipeline options."""
    return RAMP_CLOCKS if player_chirp(c) else 0


def player_lead(tn, c):
    """G cycles a tone entry's player runs ahead of the others (its T_OFF grows by this, its
    generator's TZ_LOAD by 16 x this): the block's added clocks (block_lat), so that its output
    for player time T still leaves q2_core at T + Q2_DAC_LATENCY, like every other tone, and no
    other generator is delayed. Its commands need this many more cycles of notice. With [player]
    chirp the single tones' cores are RAMP_CLOCKS later (the DAC latency grows by that) and a block,
    whose cores have no ramps, leads that much less."""
    lat = block_lat(tn, c)
    return lat - gen_ramp_clocks(c) if lat else 0


def max_player_lead(c):
    return max([player_lead(tn, c) for ch in c.get("channels", []) for tn in ch.get("tones", [])] or [0])


def _cv(s):
    return isinstance(s, str) and re.fullmatch(r"[0-3][0-3]", s) is not None


GEN_PIPE = {"pipe_in": (0, 1), "pipe_ph": (0, 1), "pipe_dsp": (0, 1, 2, 3), "pipe_out": (0, 1)}


def gen_pipe_clocks(c):
    """Extra generator latency (G cycles) of the configured pipeline options (lab/qick2-generator
    6e41b8d7: latency = base + PIPE_IN + PIPE_PH + PIPE_OUT + popcount(PIPE_DSP))."""
    g = c.get("generator") or {}
    return g.get("pipe_in", 0) + g.get("pipe_ph", 0) + g.get("pipe_out", 0) + bin(g.get("pipe_dsp", 0)).count("1")


def player_pipe(c):
    """The tone player's PIPE (12 unless the configuration sets player.pipe)."""
    return (c.get("player") or {}).get("pipe", 12)


TILE_SYNC_N = (36, 40)       # multiples of 4: G and R then make whole cycles in one of the MMCM's 30.72 MHz input


def tile_sync(c):
    """[clocks] tile_sync: fabric clocks from the clock chip, converter tiles aligned to SYSREF."""
    return c["clocks"].get("tile_sync") is True


def normalize(raw):
    """Defaults filled in, every field checked. Returns (config, warnings); raises ConfigErrors."""
    p, w = [], []          # problems, warnings
    if not isinstance(raw, dict):
        raise ConfigErrors(["the configuration must be a table of fields (see `q2cfg.py schema`)"])
    c = copy.deepcopy(raw)
    known_top = {"name", "description", "board", "clocks", "rf_board", "channels", "captures", "readouts",
                 "conductor", "schema", "floorplan", "place_directive", "dac_power", "zone_guard_MHz", "generator", "player", "follow", "triggers"}
    for k in c:
        if k not in known_top:
            p.append(f"'{k}': not a field of the configuration. Known fields: {', '.join(sorted(known_top))}.")
    if c.get("schema", SCHEMA_VERSION) != SCHEMA_VERSION:
        p.append(f"schema = {c.get('schema')}: this configurator reads schema {SCHEMA_VERSION}.")
    c["schema"] = SCHEMA_VERSION
    name = c.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name or ""):
        p.append(f"name = {name!r}: give the build a name of lower-case letters, digits and '-' "
                 "(at most 40 characters), e.g. name = \"bf1-step1\".")
    c.setdefault("description", "")
    c.setdefault("board", "zcu216-rfbv2")
    c.setdefault("floorplan", "tone-rows")
    if c["floorplan"] not in ("tone-rows", "none", "pairs"):
        p.append(f"floorplan = {c['floorplan']!r}: one of tone-rows (each tone's player and generator in one "
                 "clock-region row by its UltraRAM), pairs (each tone's player and generator in two rows near its "
                 "DAC tile; readouts, captures and summing stages beside the converters) or none (Vivado places freely).")
    if "follow" in c:
        fo = c["follow"]
        if not isinstance(fo, dict):
            p.append("follow: a table, e.g. [follow] loops = 1.")
        else:
            _unknown(fo, {"loops"}, "follow", p)
            if fo.get("loops", 0) not in (0, 1, 2) or isinstance(fo.get("loops"), bool):
                p.append(f"follow.loops = {fo.get('loops')!r}: 0, 1 or 2.")
            elif not fo.get("loops"):
                c.pop("follow")
            elif not isinstance(c.get("player"), dict) or c["player"].get("bits") is not True:
                p.append("follow: needs [player] bits = true (the loops' bits go the same way).")
            elif len(c.get("readouts") or []) + fo["loops"] > 16:
                p.append("follow: at most 16 readouts and loops together.")
    if "player" in c:
        pl = c["player"]
        if not isinstance(pl, dict):
            p.append("player: a table, e.g. [player] pipe = 13.")
        else:
            _unknown(pl, {"pipe", "start_queue", "chirp", "slim", "stream", "frames", "frame_count", "bits"}, "player", p)
            if pl.get("chirp", False) not in (True, False):
                p.append(f"player.chirp = {pl.get('chirp')!r}: true or false.")
            elif not pl.get("chirp", False):
                pl.pop("chirp", None)
            if pl.get("slim", False) not in (True, False):
                p.append(f"player.slim = {pl.get('slim')!r}: true or false.")
            elif not pl.get("slim", False):
                pl.pop("slim", None)
            elif pl.get("chirp") or pl.get("pipe", 12) != 12:
                p.append("player.slim: not together with chirp = true or pipe = 13 (never simulated); leave one out.")
            if pl.get("stream", False) not in (True, False):
                p.append(f"player.stream = {pl.get('stream')!r}: true or false.")
            elif not pl.get("stream", False):
                pl.pop("stream", None)
            elif not pl.get("slim"):
                p.append("player.stream: needs slim = true.")
            if pl.get("frames", False) not in (True, False):
                p.append(f"player.frames = {pl.get('frames')!r}: true or false.")
            elif not pl.get("frames", False):
                pl.pop("frames", None)
            elif not pl.get("slim"):
                p.append("player.frames: needs slim = true.")
            if pl.get("frames") is True:
                pl.setdefault("frame_count", FRAME_COUNT)
            if "frame_count" in pl:
                _frame_count(pl["frame_count"], "player.frame_count", pl.get("frames") is True, p)
            if pl.get("bits", False) not in (True, False):
                p.append(f"player.bits = {pl.get('bits')!r}: true or false.")
            elif not pl.get("bits", False):
                pl.pop("bits", None)
            elif not 1 <= len(c.get("readouts") or []) <= 16:
                p.append("player.bits: needs 1 to 16 [[readouts]].")
            if pl.get("pipe", 12) not in (12, 13):
                p.append(f"player.pipe = {pl.get('pipe')!r}: 12 or 13.")
            elif pl.get("pipe", 12) == 12:
                pl.pop("pipe", None)
            if pl.get("start_queue", 8) not in START_QUEUES:
                p.append(f"player.start_queue = {pl.get('start_queue')!r}: startAt commands a player holds before "
                         f"their times, one of {', '.join(map(str, START_QUEUES))} (default 8; each slot is a full "
                         "set of time comparators: see slab/notes/qick2-top.md, \"Queue depths\").")
            elif pl.get("start_queue", 8) == 8:
                pl.pop("start_queue", None)
            else:
                w.append(f"player.start_queue = {pl['start_queue']}: prepared, synthesised out of context only (cost in "
                         "slab/notes/qick2-top.md, \"Queue depths\"); replay the player bench with this CMDQ before a build "
                         "relies on it.")
            if not pl:
                del c["player"]
    # 20 mA is the default since 12-27 (VOP before). A normalized configuration without the field (it carries "schema")
    # is a VOP one, from build.json or a description, and stays one: it must build the same image again.
    if "dac_power" not in c and "schema" in raw:
        w.append("dac_power: a normalized configuration without this field is a VOP image (DAC_AVTT 3.0 V); kept as VOP.")
    elif c.setdefault("dac_power", "20mA") == "VOP":
        del c["dac_power"]
    elif c["dac_power"] != "20mA":
        p.append(f"dac_power = {c['dac_power']!r}: \"20mA\" or \"VOP\".")
    if c.get("place_directive") == "EarlyBlockPlacement":
        del c["place_directive"]
    elif "place_directive" in c and c["place_directive"] not in PLACE_DIRECTIVES:
        p.append(f"place_directive = {c['place_directive']!r}: one of {', '.join(PLACE_DIRECTIVES)}.")
    if c["board"] not in BOARDS:
        p.append(f"board = {c['board']!r}: only {', '.join(BOARDS)} is known.")

    # clocks
    ck = c.setdefault("clocks", {})
    _unknown(ck, {"plan", "N", "tile_sync"}, "clocks", p)
    ck.setdefault("plan", "integer")
    ck.setdefault("N", 39)
    if ck["plan"] != "integer":
        p.append(f"clocks.plan = {ck['plan']!r}: only \"integer\" (slab/notes/clock-plan.md).")
    N = ck["N"]
    if not isinstance(N, int) or not 35 <= N <= 40:
        p.append(f"clocks.N = {N!r}: use 35..40. The converters limit it from above (N = 40: ADC 2457.6 MS/s, "
                 "DAC 9830.4 MS/s; N = 41 exceeds the ADC's 2.5 GS/s), the clock wizard range from below.")
    else:
        plan = board.clock_plan("integer", N)
        if plan["G_MHz"] > 599.04 + 1e-6:
            w.append(f"clocks.N = {N}: generator clock {plan['G_MHz']:.2f} MHz is above 599.04 MHz, where the "
                     "generator, player and conductor were measured; timing will probably not close.")
    if not isinstance(ck.get("tile_sync", False), bool):
        p.append(f"clocks.tile_sync = {ck['tile_sync']!r}: true or false.")
    elif not ck.get("tile_sync"):
        ck.pop("tile_sync", None)                    # the default stays out of the hash
    elif N not in TILE_SYNC_N:
        p.append(f"clocks.tile_sync: needs clocks.N = {' or '.join(map(str, TILE_SYNC_N))}, not {N!r}. G = N/2 and R = N/4 "
                 "times the 30.72 MHz that the MMCM locks to: when these are not whole numbers it locks in one of 2 or 4 "
                 "phases, a new one each time (slab/notes/qick2-phase.md, section 5.1).")

    # RF board
    rb = c.setdefault("rf_board", {})
    _unknown(rb, {"present", "dac_slots", "adc_slots"}, "rf_board", p)
    rb.setdefault("present", True)
    rb.setdefault("dac_slots", ["rf_out", "dc_out", "rf_out", "none"])
    rb.setdefault("adc_slots", ["rf_in", "none", "rf_in", "rf_in"])
    for key, kinds in (("dac_slots", board.CARD_KINDS_DAC), ("adc_slots", board.CARD_KINDS_ADC)):
        v = rb[key]
        if not (isinstance(v, list) and len(v) == 4 and all(x in kinds for x in v)):
            p.append(f"rf_board.{key} = {v!r}: four entries (slots 0-3), each one of {', '.join(kinds)}.")
            rb[key] = ["none"] * 4

    # channels and tones
    chans = c.setdefault("channels", [])
    used_dac = {}
    ntone = 0
    for i, ch in enumerate(chans):
        where = f"channels[{i}]"
        if not isinstance(ch, dict):
            p.append(f"{where}: each channel is a table ([[channels]]).")
            continue
        _unknown(ch, {"name", "dac", "kind", "tones", "band_MHz", "output_options", "frame_count"}, where, p)
        if "frame_count" in ch:
            _frame_count(ch["frame_count"], f"{where} ({ch.get('name', 'ch%d' % i)}).frame_count",
                         isinstance(c.get("player"), dict) and c["player"].get("frames") is True, p)
        if "output_options" in ch:
            if not isinstance(ch["output_options"], bool):
                p.append(f"{where}.output_options = {ch['output_options']!r}: true or false.")
            elif not ch["output_options"]:
                del ch["output_options"]             # the default stays out of the hash
        ch.setdefault("name", f"ch{i}")
        ch.setdefault("kind", "full-band")
        if not _cv(ch.get("dac")):
            p.append(f"{where}.dac = {ch.get('dac')!r}: give the converter as two digits, DAC tile then block, "
                     "e.g. dac = \"00\" (tiles 0-3 = 228-231, blocks 0-3).")
        else:
            if ch["dac"] in used_dac:
                p.append(f"{where}.dac = {ch['dac']!r}: already used by channels[{used_dac[ch['dac']]}]. Several "
                         "tones on one DAC go in one channel's tones list.")
            used_dac[ch["dac"]] = i
            t, b = int(ch["dac"][0]), int(ch["dac"][1])
            if rb["present"]:
                card = rb["dac_slots"][t]
                if card == "none":
                    p.append(f"{where}.dac = {ch['dac']!r}: DAC tile {t} goes to DAC slot {t}, which has no card "
                             f"(rf_board.dac_slots). Use a DAC of a slot with a card, or correct dac_slots.")
                elif card != "rf_out" and ch["kind"] == "full-band":
                    w.append(f"{where}.dac = {ch['dac']!r}: slot {t} has a {card} card: fine for a bias or flux line "
                             "(tones at frequency 0 give levels and pulses; the output is 0 between pulses), "
                             "otherwise a full-band channel goes to an RF Out card.")
        if ch["kind"] not in CHANNEL_KINDS:
            p.append(f"{where}.kind = {ch['kind']!r}: one of {', '.join(CHANNEL_KINDS)}.")
        elif ch["kind"] not in IMPLEMENTED_CHANNEL_KINDS:
            p.append(f"{where}.kind = {ch['kind']!r}: designed (slab/notes/qick2-proposal.md) but not built by this "
                     "configurator yet. Use kind = \"full-band\" with one tone per carrier for now.")
        tones = ch.setdefault("tones", [{}])
        if not isinstance(tones, list) or not 1 <= len(tones) <= 8:
            p.append(f"{where}.tones: 1 to 8 tones per channel (each tone is a player and a full-band generator).")
            ch["tones"] = tones = [{}]
        for k, tn in enumerate(tones):
            tw = f"{where}.tones[{k}]"
            if not isinstance(tn, dict):
                p.append(f"{tw}: each tone is a table ([[channels.tones]]).")
                continue
            _unknown(tn, {"name", "envelope_words", "kind", "count", "sets", "band"}, tw, p)
            tn.setdefault("name", f"{ch['name']}.t{k}")
            tn.setdefault("envelope_words", 4096)
            kind = tn.get("kind", "single")
            if kind == "multi":
                tn.setdefault("count", 6)
                tn.setdefault("sets", 16)
                if not (isinstance(tn["count"], int) and 2 <= tn["count"] <= MT_MAX):
                    p.append(f"{tw}.count = {tn['count']!r}: 2..{MT_MAX} tones in a multi-tone block.")
                if not (isinstance(tn["sets"], int) and 1 <= tn["sets"] <= 256 and tn["sets"] & (tn["sets"] - 1) == 0):
                    p.append(f"{tw}.sets = {tn['sets']!r}: a power of two, 1..256 (tone sets a pulse picks from).")
                band = tn.setdefault("band", "full")
                if band not in ("full", "limited"):
                    p.append(f"{tw}.band = {band!r}: full (q2_mtone, every tone at the DAC rate) or limited "
                             "(q2_mtbl, tones summed at baseband: within +-430 MHz of the set's centre).")
                elif band == "full":
                    tn.pop("band")
            elif kind == "single":
                tn.pop("kind", None)
                for f in ("count", "sets", "band"):
                    if f in tn:
                        p.append(f"{tw}.{f}: only for kind = \"multi\".")
            else:
                p.append(f"{tw}.kind = {kind!r}: single (a player and a generator) or multi (a player and `count` tones, q2_mtone).")
            ew = tn["envelope_words"]
            if ew not in board.ENV_SIZES:
                p.append(f"{tw}.envelope_words = {ew!r}: one of {', '.join(map(str, board.ENV_SIZES))} (words of 16 "
                         "samples; 4096 = 6.8 us at 9.58 GS/s). Up to 64 words go to LUT RAM, up to 512 to block "
                         "RAM, more to UltraRAM (8 per 4096 words).")
            elif ew > 4096:
                p.append(f"{tw}.envelope_words = {ew}: only up to 4096 is built and measured so far (generator N = 12); "
                         "longer envelopes need a generator build that has not been timed.")
            elif board.tone_env_memory(tn, ew) != "ultra" and not board.band_limited(tn):
                w.append(f"{tw}.envelope_words = {ew}: the envelope would go to {board.env_memory(ew).replace('lutram', 'LUT RAM').replace('block', 'block RAM')} "
                         "(no UltraRAM, so the tone is not tied to the UltraRAM column); the generator picks it by depth "
                         "(ENV_MEM auto, lab/qick2-generator 494ba58f); not yet timed in a full build. A flat-top readout pulse needs only its edges in the envelope (the flat part "
                         "plays from the generator's constant mode).")
            ntone += 1
        nsub = sum(subtones(tn) for tn in tones if isinstance(tn, dict))
        if nsub > MT_CHANNEL_MAX:
            p.append(f"{where}: {nsub} tones summed on one DAC (multi-tone blocks count each tone); at most "
                     f"{MT_CHANNEL_MAX} (the channel's sum stage adds them in one G clock).")
    if c.get("floorplan") != "none" and any(isinstance(tn, dict) and tn.get("kind") == "multi"
                                            for ch in chans if isinstance(ch, dict)
                                            for tn in (ch.get("tones") if isinstance(ch.get("tones"), list) else [])):
        w.append(f"floorplan = {c.get('floorplan')!r}: the plan places a multi-tone block like one generator (its "
                 "region is not sized for several cores); floorplan = \"none\" leaves it to Vivado.")
    if player_chirp(c):
        mts = [tn.get("name", "?") for ch in chans if isinstance(ch, dict)
               for tn in (ch.get("tones") if isinstance(ch.get("tones"), list) else [])
               if isinstance(tn, dict) and tn.get("kind") == "multi"]
        if mts:
            # the rule: multi-tone blocks have no ramps (their cores are q2_mtone / q2_mtbl, no ramp inputs)
            w.append(f"player.chirp: multi-tone blocks ({', '.join(mts)}) have no ramps (their players stay CHIRP = 0 "
                     "and drop frate, grate and the ramp end; the description says ramps = 0 for them); only the "
                     "single tones play chirps.")
    nuram = sum(board.tone_env_cost(tn, tn["envelope_words"])[2] for ch in chans if isinstance(ch, dict)
                for tn in ch.get("tones", []) if isinstance(tn, dict) and tn.get("envelope_words") in board.ENV_SIZES)
    if nuram > board.DEVICE["uram"]:
        p.append(f"channels: {ntone} full-band tones need {nuram} UltraRAMs for their envelopes; the device has "
                 f"{board.DEVICE['uram']} (at most {board.DEVICE['uram'] // 8} full-band tones of 4096 words). "
                 "Many tones on one DAC: a multi-tone tone (kind = \"multi\", count = tones) shares one envelope "
                 "and one player.")
    if ntone == 0 and not c.get("captures") and not c.get("readouts"):
        p.append("channels: the build has no DAC channel and no capture; add at least one [[channels]] table.")

    caps = c.setdefault("captures", [])
    used_adc = {}
    for i, cp in enumerate(caps):
        where = f"captures[{i}]"
        if not isinstance(cp, dict):
            p.append(f"{where}: each capture is a table ([[captures]]).")
            continue
        _unknown(cp, {"name", "adc", "words", "type"}, where, p)
        cp.setdefault("name", f"cap{i}")
        cp.setdefault("words", 4096)
        ctype = cp.get("type", "q2_capture")
        if ctype not in CAPTURE_TYPES:
            p.append(f"{where}.type = {ctype!r}: q2_capture (block RAM, up to 4096 words) or q2_rawcap (UltraRAM, "
                     "4096..65536 words, read page by page).")
        elif ctype == "q2_capture":
            cp.pop("type", None)
        if not _cv(cp.get("adc")):
            p.append(f"{where}.adc = {cp.get('adc')!r}: give the converter as two digits, ADC tile then block, e.g. adc = \"20\".")
        else:
            if cp["adc"] in used_adc:
                p.append(f"{where}.adc = {cp['adc']!r}: already captured by captures[{used_adc[cp['adc']]}]; one capture "
                         "per ADC (a longer one: words = 4096).")
            used_adc[cp["adc"]] = i
            _adc_slot_check(cp["adc"], where, rb, p)
        if ctype == "q2_rawcap":
            if cp["words"] not in RAWCAP_WORDS:
                p.append(f"{where}.words = {cp['words']!r}: with type q2_rawcap one of "
                         f"{', '.join(map(str, RAWCAP_WORDS))} (words of 8 samples; 2 UltraRAM per 4096 words).")
        elif cp["words"] not in (512, 1024, 2048, 4096):
            p.append(f"{where}.words = {cp['words']!r}: 512, 1024, 2048 or 4096 (words of 8 samples; the readback "
                     "window is 64 KB). Longer captures: type = \"q2_rawcap\" (UltraRAM, up to 65536 words).")
    names = [ch.get("name") for ch in chans if isinstance(ch, dict)] + \
            [cp.get("name") for cp in caps if isinstance(cp, dict)] + \
            [tn.get("name") for ch in chans if isinstance(ch, dict) for tn in ch.get("tones", []) if isinstance(tn, dict)]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        p.append(f"names used twice: {', '.join(map(str, dup))}. Give every channel, tone and capture its own name.")

    ros = c.setdefault("readouts", [])
    used_ro = {}
    for i, ro in enumerate(ros):
        where = f"readouts[{i}]"
        if not isinstance(ro, dict):
            p.append(f"{where}: each readout is a table ([[readouts]]).")
            continue
        _unknown(ro, {"name", "adc", "kind", "weight_clocks", "templates", "results", "band_MHz", "averager",
                      "window_queue"}, where, p)
        if "window_queue" in ro:
            if ro["window_queue"] not in WINDOW_QUEUES:
                p.append(f"{where}.window_queue = {ro['window_queue']!r}: windows the readout holds before they start, "
                         f"one of {', '.join(map(str, WINDOW_QUEUES))} (default 4; up to 16 costs nothing, the queue's "
                         "LUT RAM is 16 deep; 64 about 150 LUT more per readout).")
            elif ro["window_queue"] == 4:
                del ro["window_queue"]               # the default stays out of the hash
        if "averager" in ro:
            av = ro["averager"]
            if not isinstance(av, dict):
                p.append(f"{where}.averager: a table, e.g. [readouts.averager] with aw = 15.")
                del ro["averager"]
            else:
                _unknown(av, {"aw", "rb", "mem"}, f"{where}.averager", p)
                av.setdefault("aw", 15)
                av.setdefault("rb", 12)
                av.setdefault("mem", "ultra")
                if av["aw"] not in range(10, 17):
                    p.append(f"{where}.averager.aw = {av['aw']!r}: 10..16 (2^aw table entries of 144 bit; 15 = 16 "
                             "UltraRAM, 16 = 32).")
                if av["rb"] not in range(4, 13):
                    p.append(f"{where}.averager.rb = {av['rb']!r}: 4..12 (up to 2^rb rows).")
                if av["mem"] not in ("ultra", "block"):
                    p.append(f"{where}.averager.mem = {av['mem']!r}: ultra or block.")
                elif av["mem"] == "block" and isinstance(av["aw"], int) and av["aw"] > 12:
                    p.append(f"{where}.averager.mem = \"block\" with aw = {av['aw']}: block RAM only up to aw = 12 "
                             f"({(1 << av['aw']) * 144 // 36864} RAMB36 otherwise); use mem = \"ultra\".")
        ro.setdefault("name", f"ro{i}")
        ro.setdefault("kind", "full-band")
        ro.setdefault("weight_clocks", 1024)
        ro.setdefault("templates", 16)
        ro.setdefault("results", 1024)
        if ro["kind"] not in READOUT_KINDS:
            p.append(f"{where}.kind = {ro['kind']!r}: one of {', '.join(READOUT_KINDS)}.")
        elif ro["kind"] not in IMPLEMENTED_READOUT_KINDS:
            p.append(f"{where}.kind = {ro['kind']!r}: designed (slab/notes/qick2-readout.md, candidate B) but not built "
                     "by this configurator yet; use kind = \"full-band\".")
        if not _cv(ro.get("adc")):
            p.append(f"{where}.adc = {ro.get('adc')!r}: give the converter as two digits, ADC tile then block, e.g. adc = \"20\".")
        else:
            if ro["adc"] in used_ro:
                # several full-band readouts on one ADC: each its own q2_ro (own mixer, 23 DSP and ~5 k LUT),
                # all fed the same ADC words (frequency-multiplexed readout of one feedline)
                w.append(f"{where}.adc = {ro['adc']!r}: also read out by readouts[{used_ro[ro['adc']]}]; each full-band "
                         "readout is its own q2_ro on the same ADC words (23 DSP, about 5 k LUT each).")
            used_ro.setdefault(ro["adc"], i)
            _adc_slot_check(ro["adc"], where, rb, p)
        if ro["weight_clocks"] not in (256, 512, 1024, 2048, 4096):
            p.append(f"{where}.weight_clocks = {ro['weight_clocks']!r}: 256, 512, 1024, 2048 or 4096 (R clocks of "
                     "weights; 1024 covers a 3.4 us window).")
        if ro["templates"] not in (4, 8, 16, 32, 64):
            p.append(f"{where}.templates = {ro['templates']!r}: 4, 8, 16, 32 or 64.")
        if ro["results"] not in (512, 1024, 2048, 4096):
            p.append(f"{where}.results = {ro['results']!r}: 512, 1024, 2048 or 4096.")
    names_ro = [ro.get("name") for ro in ros if isinstance(ro, dict)]
    clash = sorted({n for n in names_ro if n in names or names_ro.count(n) > 1})
    if clash:
        p.append(f"readout names used twice or by another block: {', '.join(map(str, clash))}.")
    trs = c.get("triggers", [])
    if not isinstance(trs, list):
        p.append("triggers: an array of tables, e.g. [[triggers]] with pins = [\"PMOD0_0\"].")
        trs = []
    pin_of = {}
    for i, tr in enumerate(trs):
        where = f"triggers[{i}]"
        if not isinstance(tr, dict):
            p.append(f"{where}: each trigger output is a table ([[triggers]]).")
            continue
        _unknown(tr, {"name", "pins", "invert"}, where, p)
        tr.setdefault("name", f"trig{i}")
        if not isinstance(tr["name"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", tr["name"]):
            p.append(f"{where}.name = {tr['name']!r}: a name such as \"trig0\".")
        pins = tr.get("pins")
        if not isinstance(pins, list) or not 1 <= len(pins) <= 8:
            p.append(f"{where}.pins = {pins!r}: a list of 1 to 8 pins, e.g. pins = [\"PMOD0_0\"].")
            pins = []
        for x in pins:
            if not isinstance(x, str) or x not in board.PMOD_PINS:
                p.append(f"{where}.pins: {x!r} is not a pin for triggers; one of PMOD0_0..PMOD0_7, PMOD1_0..PMOD1_7.")
            elif x in pin_of:
                p.append(f"{where}.pins: {x} is used twice (also in triggers[{pin_of[x]}]); a pin belongs to one output.")
            else:
                pin_of[x] = i
        inv = tr.get("invert", [])
        if not isinstance(inv, list) or any(x not in pins for x in inv):
            p.append(f"{where}.invert = {inv!r}: a list of pins of this output (its pins: {', '.join(map(str, pins))}).")
        elif not inv:
            tr.pop("invert", None)
        else:
            tr["invert"] = [x for x in pins if x in inv]
    if len(trs) > TRIG_MAX:
        p.append(f"triggers: {len(trs)} outputs, at most {TRIG_MAX} (pins that share their timing can share an output).")
    names_tr = [tr.get("name") for tr in trs if isinstance(tr, dict)]
    clash = sorted({str(n) for n in names_tr if n in names or n in names_ro or names_tr.count(n) > 1})
    if clash:
        p.append(f"trigger names used twice or by another block: {', '.join(clash)}.")
    if not trs:
        c.pop("triggers", None)                      # none: stays out of the hash
    if len(ros) > 32:
        p.append(f"readouts: {len(ros)} readouts; the conductor's result word has 32 bits (16 up to 16 "
                 "readouts), so at most 32.")

    nu_cap = sum(board.rawcap_uram(cp["words"]) for cp in caps if isinstance(cp, dict) and cp.get("type") == "q2_rawcap"
                 and cp.get("words") in RAWCAP_WORDS)
    nu_avg = sum(board.avg_uram(ro["averager"]["aw"], ro["averager"]["mem"]) for ro in ros if isinstance(ro, dict)
                 and isinstance(ro.get("averager"), dict) and ro["averager"].get("aw") in range(10, 17))
    if nuram <= board.DEVICE["uram"] < nuram + nu_cap + nu_avg:
        p.append(f"UltraRAM: envelopes {nuram} + raw captures {nu_cap} + averagers {nu_avg} = {nuram + nu_cap + nu_avg}; "
                 f"the device has {board.DEVICE['uram']}. Shorten a q2_rawcap (words), lower an averager's aw, or put a "
                 "small averager table in block RAM (mem = \"block\", aw <= 12).")
    cd = c.get("conductor")
    if isinstance(cd, list):
        if len(cd) > 1:
            p.append("conductor: one conductor per build for now (lab head, 11-30). Nothing in the interfaces "
                     "assumes one; more need a configurator change.")
        cd = cd[0] if cd else None
    if cd is not None:
        if not isinstance(cd, dict):
            p.append("conductor: a table, e.g. [conductor] with core = \"riscq\".")
            cd = None
        else:
            _unknown(cd, {"core", "memory_kb", "helper", "clock", "cmd_slice", "stream"}, "conductor", p)
            cd.setdefault("core", "riscq")
            cd.setdefault("memory_kb", 16)
            cd.setdefault("helper", True)
            cd.setdefault("clock", "G/2")
            if cd["clock"] not in ("G", "G/2"):
                p.append(f"conductor.clock = {cd['clock']!r}: \"G/2\" (the R clock, the default) or \"G\".")
            if cd["core"] not in CONDUCTOR_CORES:
                p.append(f"conductor.core = {cd['core']!r}: only \"riscq\" is built.")
            if cd.get("cmd_slice") is False:
                del cd["cmd_slice"]                  # the default stays out of the hash
            elif "cmd_slice" in cd and cd["cmd_slice"] is not True:
                p.append(f"conductor.cmd_slice = {cd['cmd_slice']!r}: true or false.")
            if cd.get("stream") is False:
                del cd["stream"]
            elif "stream" in cd and cd["stream"] is not True:
                p.append(f"conductor.stream = {cd['stream']!r}: true or false.")
            elif "stream" in cd and not player_stream(c):
                p.append("conductor.stream = true needs [player] stream = true (the memory and its reader).")
            if cd["memory_kb"] not in (4, 8, 16, 32, 64):
                p.append(f"conductor.memory_kb = {cd['memory_kb']!r}: 4, 8, 16, 32 or 64.")
            if ntone == 0:
                p.append("conductor: a conductor needs at least one tone to command.")
    c["conductor"] = cd
    gp = c.get("generator", {})
    if not isinstance(gp, dict):
        p.append("generator: a table, e.g. [generator] with pipe_out = 1.")
        gp = {}
    _unknown(gp, set(GEN_PIPE), "generator", p)
    for k, ch in GEN_PIPE.items():
        gp.setdefault(k, 0)
        if gp[k] not in ch:
            p.append(f"generator.{k} = {gp[k]!r}: one of {', '.join(map(str, ch))}.")
    c["generator"] = gp
    zone_check(c, p, w)
    if p:
        raise ConfigErrors(p)
    return c, w


def zone_edges_in(lo, hi, fs, guard):
    """Nyquist-zone edges n fs / 2 inside [lo - guard, hi + guard] (MHz)."""
    h = fs / 2
    return [n * h for n in range(1, int((hi + guard) // h) + 2) if lo - guard <= n * h <= hi + guard]


def zone_check(c, p, w):
    """Declared bands (channels[].band_MHz, readouts[].band_MHz) against the converters' Nyquist
    zones at this clock plan: a band across a zone edge folds its two sides onto each other."""
    g = c.setdefault("zone_guard_MHz", 50.0)
    N = c["clocks"]["N"]
    if not isinstance(N, int) or not 35 <= N <= 40 or not isinstance(g, (int, float)) or g < 0:
        if not isinstance(g, (int, float)) or g < 0:
            p.append(f"zone_guard_MHz = {g!r}: a distance in MHz, 0 or more.")
        return
    plan = board.clock_plan("integer", N)
    items = [(f"channels[{i}] ({ch.get('name')})", ch, plan["dac_fs_MSps"], "DAC") for i, ch in enumerate(c["channels"])
             if isinstance(ch, dict)]
    items += [(f"readouts[{i}] ({ro.get('name')})", ro, plan["adc_fs_MSps"], "ADC") for i, ro in enumerate(c["readouts"])
              if isinstance(ro, dict)]
    for where, d, fs, conv in items:
        b = d.get("band_MHz")
        if b is None:
            continue
        if not (isinstance(b, list) and len(b) == 2 and all(isinstance(x, (int, float)) for x in b) and 0 <= b[0] < b[1]):
            p.append(f"{where}.band_MHz = {b!r}: give [low, high] in MHz, low < high.")
            continue
        edges = zone_edges_in(b[0], b[1], fs, g)
        if edges:
            alt = [n for n in range(35, 41) if not zone_edges_in(b[0], b[1], board.clock_plan("integer", n)[
                "dac_fs_MSps" if conv == "DAC" else "adc_fs_MSps"], g)]
            w.append(f"{where}.band_MHz = {b}: the {conv} at {fs:.2f} MS/s (clocks.N = {N}) has a Nyquist-zone edge at "
                     f"{', '.join(f'{e:.2f}' for e in edges)} MHz inside the band or within {g:g} MHz of it, so signals "
                     f"on either side fold onto each other. clocks.N values that keep the band in one zone: "
                     f"{', '.join(map(str, alt)) if alt else 'none'}.")


def _adc_slot_check(adc, where, rb, p):
    t, b = int(adc[0]), int(adc[1])
    slot, port = board.adc_slot(t, b)
    if rb["present"]:
        if slot is None:
            p.append(f"{where}.adc = {adc!r}: on the RF board only ADC tiles 1 and 2 reach the ADC slots.")
        elif rb["adc_slots"][slot] == "none":
            p.append(f"{where}.adc = {adc!r}: ADC tile {t} block {b} goes to ADC slot {slot}, which has no "
                     "card (rf_board.adc_slots).")


def _unknown(d, known, where, p):
    for k in d:
        if k not in known:
            p.append(f"{where}.{k}: not a field here. Known: {', '.join(sorted(known))}.")


def canonical(c):
    return json.dumps(c, sort_keys=True, separators=(",", ":"))


def schema_text():
    lines = [f"QICK II build configuration, schema {SCHEMA_VERSION} (TOML or JSON)", ""]
    for k, v in SCHEMA.items():
        d = v.get("default", None)
        extra = []
        if v.get("required"):
            extra.append("required")
        elif "default" in v:
            extra.append(f"default {json.dumps(d)}")
        if "choices" in v:
            extra.append("one of " + ", ".join(v["choices"]))
        lines.append(f"{k}  ({v['type']}{'; ' + '; '.join(extra) if extra else ''})")
        lines.append(f"    {v['doc']}")
    return "\n".join(lines)
