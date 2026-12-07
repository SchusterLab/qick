"""RFQickSoc216V1(board_reset=...) and reset_board() (slab/notes/board-state.md, "Start-up"), with the fake QICK
box of test_board_state.py: first start after power-up, start after a bitstream reload, reconnect without a
download, and the explicit reset against the write sequence the library made before this change.

data/board_reset_golden.json: the bus write frames (and card selects, and the bias switch) of _rfb_config with
the library of the read-only commit (before board_reset existed), on a box in its power-on state. Regenerate only
from that commit's library.
"""
import json
import logging
import os

import pytest

from test_board_state import qq, World, make_soc, FakeBlock  # noqa: F401  (qq is a fixture)

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, 'data', 'board_reset_golden.json')


def is_write(entry):
    bus, slot, ch, data = entry
    if bus in ('brd_sel', 'bias_gpio', 'attn'):
        return True
    if bus == 'filter':
        if len(data) == 2:                        # LMH6401
            return not data[0] & 0x80
        if data[0] in (0x40, 0x41):               # MCP23S08 (device address 0)
            return data[0] == 0x40
        return not data[0] & 0x80                 # ADMV8818
    if bus == 'bias':
        return not (data[3] & 0x80 or data == bytes(4))
    return False


def write_frames(sent):
    return [[b, s, c, d.hex()] for b, s, c, d in sent if is_write((b, s, c, d))]


def construct(soc, world):
    type(soc)._rfb_config(soc)
    soc._finish_board_state()


def chip_writes(frames):
    return [f for f in frames if f[0] in ('filter', 'attn', 'bias')]


def configured_world(qq):
    """A box after a library start with board_reset=True and some user settings: bias 2 at 1.5 V, DAC port 0
    on (amplifier power, attenuators 5 and 6 dB), ADC port 2 (DC In) gain 10 dB. Returns (world, soc)."""
    world = World()
    soc = make_soc(qq, world, board_reset=True)
    construct(soc, world)
    soc.rfb_set_bias(2, 1.5)
    soc.rfb_set_dac_rf(0, 5.0, 6.0)
    soc.rfb_set_adc_dc(2, 10)
    return world, soc


def golden():
    with open(GOLDEN) as f:
        return json.load(f)


def test_reset_true_is_the_old_sequence(qq):
    world = World()
    soc = make_soc(qq, world, board_reset=True)
    construct(soc, world)
    assert write_frames(world.sent) == golden()
    assert soc['board_reset']['board_reset'] is True and 'upstream' in soc['board_reset']['summary']


def test_first_start_after_power_up_leave(qq, caplog):
    """Chips in their power-on state: DAC11001 CONFIG1 0x004C80 at code 0 (-10 V if connected), expanders with
    every pin an input, LMH6401 at its power-on gain, attenuators unknown."""
    world = World()
    soc = make_soc(qq, world, board_reset=False)
    with caplog.at_level(logging.INFO):
        construct(soc, world)
    frames = write_frames(world.sent)
    st = soc['board_reset']
    # bias DACs not configured since power-on: configured and set to 0 V (an unconfigured DAC sits at -10 V)
    assert st['biases_configured'] == list(range(8)) and st['biases_held'] == []
    assert all(world.biases[i].regs[2] == 0x4E00 and world.biases[i].regs[1] == 0x80000 << 4 for i in range(8))
    # the bias switch is not written: after the bitstream load it is open
    assert not [f for f in frames if f[0] == 'bias_gpio'] and st['bias_switch'] == 0
    # cards in their power-on state get directions and default outputs: amplifiers off
    assert st['cards_configured'] == [0, 1, 4, 5]
    assert world.cards[0][4].regs[0] == 0xF0 and world.cards[0][4].regs[0x0A] == 0x00
    # nothing written to empty slots, attenuators or gain amplifiers
    assert not [f for f in frames if f[0] == 'attn']
    assert not [f for f in frames if f[0] == 'filter' and len(bytes.fromhex(f[3])) == 2]
    assert not [f for f in frames if f[0] == 'filter' and f[1] in (2, 3, 6, 7)]
    w = soc.init_writes()
    assert not [x for x in w if x['register'] in ('ATT', 'GAIN_REG')]
    assert [x['device'] for x in w if x['register'] == 'IODIR_REG'] == ['rfb.card0', 'rfb.card1', 'rfb.card4', 'rfb.card5']
    # warnings for each configured device, one summary line
    msgs = [r.getMessage() for r in caplog.records]
    assert sum('power-on state' in m and 'configuring it' in m for m in msgs) == 8
    assert sum('expander pin directions' in m for m in msgs) == 4
    summary = [m for m in msgs if m.startswith('board state: construction wrote')]
    assert len(summary) == 1 and 'board_reset=False' in summary[0] and 'bias switch, open' in summary[0]
    # attenuators unknown since start
    FakeBlock.FROZEN = True
    world.allow_writes = False
    try:
        d = soc.state_dump(['rfb.'])['devices']
    finally:
        FakeBlock.FROZEN = False
    assert d['rfb.dac0.attn1']['registers']['ATT']['provenance'] == 'unknown'
    assert 'since start' in d['rfb.dac0.attn1']['registers']['ATT']['reason']
    assert d['rfb.adc2.vga']['registers']['decoded:gain_db']['value'] == -6      # LMH6401 power-on value
    # the choice is in the config and its description
    assert 'board_reset=False' in ''.join(soc['extra_description'])


def test_start_after_bitstream_reload_leave(qq, caplog):
    world, old = configured_world(qq)
    world.sent.clear()
    soc = make_soc(qq, world, board_reset=False)          # new FPGA blocks: the bias switch register reads 0
    with caplog.at_level(logging.INFO):
        construct(soc, world)
    frames = write_frames(world.sent)
    # only the filters' SPI set-up goes to the chips (and card selects); every bias, attenuator, gain and
    # power output is left as it was
    chips = chip_writes(frames)
    assert chips and all(f[0] == 'filter' and f[3].startswith('00003c') for f in chips), chips
    assert world.biases[2].regs[1] == old.biases[2]._volt2reg(1.5)
    assert world.cards[0][4].regs[0x0A] & 0x2          # DAC port 0's amplifier power (RFOUT5V0_EN1) still on
    assert world.cards[5][0].regs[2] == 16             # DC In gain 10 dB kept
    st = soc['board_reset']
    assert st['biases_held'] == list(range(8)) and st['cards_configured'] == [] and st['bias_switch'] == 0
    msgs = [r.getMessage() for r in caplog.records]
    assert any('bias switch is open' in m and '(2: 1.49999' in m for m in msgs)     # only the nonzero one
    assert abs(soc.rfb_get_bias(2) - 1.5) < 1e-5
    w = soc.init_writes()
    assert {x['register'] for x in w if x['device'].startswith('rfb.') and x['device'] != 'rfb.bus.attn'
            and not x['device'].startswith('rfb.bus')} == {'ADI_SPI_CONFIG_A'}
    # attenuators: unknown since start (the old process's shadow is gone with it)
    assert soc.reg_get('rfb.dac0.attn1', 'ATT')['provenance'] == 'unknown'


def test_reconnect_without_download_leave(qq, caplog):
    world, old = configured_world(qq)
    world.sent.clear()
    soc = make_soc(qq, world, board_reset=False, fpga=old.fake.fpga)    # FPGA registers kept
    with caplog.at_level(logging.INFO):
        construct(soc, world)
    assert soc['board_reset']['bias_switch'] == 1 and 'closed' in soc['board_reset']['summary']
    assert not any('bias switch is open' in r.getMessage() for r in caplog.records)
    assert all(f[0] == 'filter' for f in chip_writes(write_frames(world.sent)))
    assert old.fake.bias_gpio.data[0] == 1


def test_reset_board_repeats_the_old_sequence(qq):
    # start without a reset on a box in its power-on state, then reset explicitly
    world = World()
    soc = make_soc(qq, world, board_reset=False)
    construct(soc, world)
    world.sent.clear()
    tiles = soc.rf.adc_tiles[2].started
    rec = soc.reset_board()
    assert write_frames(world.sent) == golden()
    assert soc.rf.adc_tiles[2].started == tiles + 1
    # the list it returns is what a board_reset=True construction records, in the same order
    world2 = World()
    soc2 = make_soc(qq, world2, board_reset=True)
    construct(soc2, world2)
    key = lambda x: (x['device'], x['register'], x['value'])        # noqa: E731
    ref = [key(x) for x in soc2.init_writes() if not x['device'].startswith(('rfb.bus', 'fpga'))]
    assert [key(x) for x in rec] == ref
    # shadows carry who wrote them; init_writes() is unchanged by a later reset
    assert soc.reg_get('rfb.dac0.attn1', 'ATT')['last_write']['by'] == 'reset_board'
    assert not [x for x in soc.init_writes() if x['register'] == 'ATT']


def test_reset_board_holds_the_locks(qq):
    world = World()
    soc = make_soc(qq, world, board_reset=False)
    construct(soc, world)
    locks = soc._bstate.locks
    world.lock_check = lambda name: locks[name].held()
    soc.reset_board()                     # every transfer asserts its lock


def test_board_reset_argument_is_checked(qq):
    from qick import rfboard
    with pytest.raises(ValueError):
        rfboard.RFQickSoc216V1Mixin.__init__(object.__new__(rfboard.RFQickSoc216V1), 'x.bit', board_reset='yes')


def test_lab_settings_carries_the_choice():
    from test_lab_settings import soccfg, Shot

    cfg = soccfg()
    cfg._cfg['board_reset'] = {'board_reset': False, 'summary': 'board_reset=False: left as they were: ...'}
    prog = Shot(cfg, reps=1, final_delay=1.0, cfg={})
    assert prog.lab_settings()['board_reset']['board_reset'] is False
    assert 'RF board at start: board_reset=False' in prog.describe()
    assert Shot(soccfg(), reps=1, final_delay=1.0, cfg={}).lab_settings()['board_reset'] is None
