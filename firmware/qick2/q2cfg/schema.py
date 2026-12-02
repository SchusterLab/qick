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
IMPLEMENTED_READOUT_KINDS = ("full-band",)
CONDUCTOR_CORES = ("riscq",)

# Field-by-field description (also what a web form would show). Types: str, int, bool,
# list, table; "default" is used when the field is absent.
SCHEMA = {
    "name": dict(type="str", required=True, doc="build name: lower-case letters, digits and '-' (it names the output files)"),
    "description": dict(type="str", default="", doc="one line for people"),
    "floorplan": dict(type="str", default="tone-rows", choices=("tone-rows", "none"), doc="placement: tone-rows puts each tone's player and generator in one clock-region row by its UltraRAM (up to 5 tones); none leaves placement to Vivado"),
    "board": dict(type="str", default="zcu216-rfbv2", choices=BOARDS, doc="the hardware: ZCU216 with the QICK-box RF board v2"),
    "clocks.plan": dict(type="str", default="integer", choices=("integer",), doc="clock plan (slab/notes/clock-plan.md); only the integer plan"),
    "clocks.N": dict(type="int", default=39, doc="tile PLL feedback divider: B = 7.68 N MHz, DAC 32 B, ADC 8 B, generator clock G = 2 B, readout clock R = B. 39: DAC 9584.64 MS/s, G 599.04 MHz (the measured blocks' clock)"),
    "rf_board.present": dict(type="bool", default=True, doc="the RF board (QICK box) is fitted; its control (SPI, GPIO) and output gate are built in"),
    "rf_board.dac_slots": dict(type="list", default=["rf_out", "dc_out", "rf_out", "none"], doc="card per DAC slot 0-3: rf_out, dc_out, balun_out, none (DAC tile t feeds slot t)"),
    "rf_board.adc_slots": dict(type="list", default=["rf_in", "none", "rf_in", "rf_in"], doc="card per ADC slot 0-3: rf_in, dc_in, balun_in, none (ADC tiles 1, 2 feed slots 0-3)"),
    "channels": dict(type="list", default=[], doc="DAC channels (array of tables [[channels]])"),
    "channels[].name": dict(type="str", doc="channel name (default ch<i>)"),
    "channels[].dac": dict(type="str", required=True, doc="converter: tile and block, e.g. \"00\" (DAC tile 0 = 228, block 0)"),
    "channels[].kind": dict(type="str", default="full-band", choices=CHANNEL_KINDS, doc="full-band: every tone computed at the DAC rate (16 samples per G clock). band-limited, multi-tone: not built yet"),
    "channels[].tones": dict(type="list", default=[{}], doc="tones summed on this DAC (array of tables [[channels.tones]]); each has its own player and generator"),
    "channels[].tones[].name": dict(type="str", doc="tone name (default <channel>.t<k>)"),
    "channels[].tones[].envelope_words": dict(type="int", default=4096, doc="envelope memory, words of 16 samples: 32-64 LUT RAM, 128-512 block RAM (8 RAMB36), 1024-4096 UltraRAM (8 URAM; 4096 = 6.8 us at 9.58 GS/s); below 1024 needs the generator's memory-type option (not yet: estimate only); 8192 and 16384 designed, not built"),
    "captures": dict(type="list", default=[], doc="raw ADC captures (array of tables [[captures]])"),
    "captures[].name": dict(type="str", doc="capture name (default cap<i>)"),
    "captures[].adc": dict(type="str", required=True, doc="converter: tile and block, e.g. \"20\""),
    "captures[].words": dict(type="int", default=4096, doc="words of 8 samples: 512..4096 (4096 = 32768 samples = 13.7 us at 2.396 GS/s)"),
    "readouts": dict(type="list", default=[], doc="QICK II readouts (array of tables [[readouts]]): window integration with weights, a result per window, its bit on the result bus to the conductor"),
    "readouts[].name": dict(type="str", doc="readout name (default ro<i>)"),
    "readouts[].adc": dict(type="str", required=True, doc="converter: tile and block, e.g. \"20\" (may also be captured)"),
    "readouts[].kind": dict(type="str", default="full-band", choices=READOUT_KINDS, doc="full-band: mix and integrate all 8 samples per R clock in the fabric (23 DSP). ddc: the converter's mixer (designed, not built)"),
    "readouts[].weight_clocks": dict(type="int", default=1024, doc="integration-weight memory, R clocks (8 samples each): 256, 512, 1024, 2048 or 4096 (1024 = 3.4 us)"),
    "readouts[].templates": dict(type="int", default=16, doc="window templates (frequency, phase, length, weights, threshold) a window command picks from: 4, 8, 16, 32 or 64"),
    "readouts[].results": dict(type="int", default=1024, doc="result FIFO depth for the PS: 512, 1024, 2048 or 4096 results"),
    "conductor": dict(type="table", default=None, doc="the conductor processor (step 2): table with core, memory_kb"),
    "conductor.core": dict(type="str", default="riscq", choices=CONDUCTOR_CORES, doc="RISC-Q without predictors, multiplier operands registered, Zicond (slab/notes/qick2-conductor-cores.md)"),
    "conductor.memory_kb": dict(type="int", default=16, doc="program and data memory, KB (power of 2, 4..64)"),
    "conductor.helper": dict(type="bool", default=True, doc="helper registers (q2_helper: masked extract, popcount, lookup table, stalling waits)"),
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


def _cv(s):
    return isinstance(s, str) and re.fullmatch(r"[0-3][0-3]", s) is not None


def normalize(raw):
    """Defaults filled in, every field checked. Returns (config, warnings); raises ConfigErrors."""
    p, w = [], []          # problems, warnings
    if not isinstance(raw, dict):
        raise ConfigErrors(["the configuration must be a table of fields (see `q2cfg.py schema`)"])
    c = copy.deepcopy(raw)
    known_top = {"name", "description", "board", "clocks", "rf_board", "channels", "captures", "readouts",
                 "conductor", "schema", "floorplan"}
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
    if c["floorplan"] not in ("tone-rows", "none"):
        p.append(f"floorplan = {c['floorplan']!r}: one of tone-rows (each tone's player and generator in one "
                 "clock-region row by its UltraRAM) or none (Vivado places freely).")
    if c["board"] not in BOARDS:
        p.append(f"board = {c['board']!r}: only {', '.join(BOARDS)} is known.")

    # clocks
    ck = c.setdefault("clocks", {})
    _unknown(ck, {"plan", "N"}, "clocks", p)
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
        _unknown(ch, {"name", "dac", "kind", "tones"}, where, p)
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
            _unknown(tn, {"name", "envelope_words"}, tw, p)
            tn.setdefault("name", f"{ch['name']}.t{k}")
            tn.setdefault("envelope_words", 4096)
            ew = tn["envelope_words"]
            if ew not in board.ENV_SIZES:
                p.append(f"{tw}.envelope_words = {ew!r}: one of {', '.join(map(str, board.ENV_SIZES))} (words of 16 "
                         "samples; 4096 = 6.8 us at 9.58 GS/s). Up to 64 words go to LUT RAM, up to 512 to block "
                         "RAM, more to UltraRAM (8 per 4096 words).")
            elif ew > 4096:
                p.append(f"{tw}.envelope_words = {ew}: only up to 4096 is built and measured so far (generator N = 12); "
                         "longer envelopes need a generator build that has not been timed.")
            elif board.env_memory(ew) != "ultra":
                w.append(f"{tw}.envelope_words = {ew}: the envelope would go to {board.env_memory(ew).replace('lutram', 'LUT RAM').replace('block', 'block RAM')} "
                         "(no UltraRAM, so the tone is not tied to the UltraRAM column). The generator builds UltraRAM "
                         "only so far: estimate only, `generate` refuses it until the generator has a memory-type "
                         "option. A flat-top readout pulse needs only its edges in the envelope (the flat part "
                         "plays from the generator's constant mode).")
            ntone += 1
    nuram = sum(board.env_cost(tn["envelope_words"])[2] for ch in chans if isinstance(ch, dict)
                for tn in ch.get("tones", []) if isinstance(tn, dict) and tn.get("envelope_words") in board.ENV_SIZES)
    if nuram > board.DEVICE["uram"]:
        p.append(f"channels: {ntone} full-band tones need {nuram} UltraRAMs for their envelopes; the device has "
                 f"{board.DEVICE['uram']} (at most {board.DEVICE['uram'] // 8} full-band tones of 4096 words). "
                 "Many tones per DAC need the multi-tone channel kind (designed, not built yet).")
    if ntone == 0 and not c.get("captures") and not c.get("readouts"):
        p.append("channels: the build has no DAC channel and no capture; add at least one [[channels]] table.")

    caps = c.setdefault("captures", [])
    used_adc = {}
    for i, cp in enumerate(caps):
        where = f"captures[{i}]"
        if not isinstance(cp, dict):
            p.append(f"{where}: each capture is a table ([[captures]]).")
            continue
        _unknown(cp, {"name", "adc", "words"}, where, p)
        cp.setdefault("name", f"cap{i}")
        cp.setdefault("words", 4096)
        if not _cv(cp.get("adc")):
            p.append(f"{where}.adc = {cp.get('adc')!r}: give the converter as two digits, ADC tile then block, e.g. adc = \"20\".")
        else:
            if cp["adc"] in used_adc:
                p.append(f"{where}.adc = {cp['adc']!r}: already captured by captures[{used_adc[cp['adc']]}]; one capture "
                         "per ADC (a longer one: words = 4096).")
            used_adc[cp["adc"]] = i
            _adc_slot_check(cp["adc"], where, rb, p)
        if cp["words"] not in (512, 1024, 2048, 4096):
            p.append(f"{where}.words = {cp['words']!r}: 512, 1024, 2048 or 4096 (words of 8 samples; the readback "
                     "window is 64 KB).")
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
        _unknown(ro, {"name", "adc", "kind", "weight_clocks", "templates", "results"}, where, p)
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
                p.append(f"{where}.adc = {ro['adc']!r}: already read out by readouts[{used_ro[ro['adc']]}]; one full-band "
                         "readout per ADC (several tones on one ADC need the ddc kind).")
            used_ro[ro["adc"]] = i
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
    if len(ros) > 16:
        p.append(f"readouts: {len(ros)} readouts; the conductor's result word has 16 bits, so at most 16.")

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
            _unknown(cd, {"core", "memory_kb", "helper"}, "conductor", p)
            cd.setdefault("core", "riscq")
            cd.setdefault("memory_kb", 16)
            cd.setdefault("helper", True)
            if cd["core"] not in CONDUCTOR_CORES:
                p.append(f"conductor.core = {cd['core']!r}: only \"riscq\" is built.")
            if cd["memory_kb"] not in (4, 8, 16, 32, 64):
                p.append(f"conductor.memory_kb = {cd['memory_kb']!r}: 4, 8, 16, 32 or 64.")
            if ntone == 0:
                p.append("conductor: a conductor needs at least one tone to command.")
    c["conductor"] = cd
    if p:
        raise ConfigErrors(p)
    return c, w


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
