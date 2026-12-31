"""Harness for the QICK II configurator images (firmware/qick2; slab/notes/qick2-top.md).

Same frame as ../bt_harness.py (result files, exit codes, --dry-run), for images that have no
tProc: the image is a delivered build directory (``--image DIR`` holding ``q2_<name>.bit``,
``.hwh``, ``<name>.q2.json`` and ``build.json``). Before anything is loaded the sha256 of the
.bit and .hwh are checked against ``build.json``; after loading, the UID (USR_ACCESS, read
through fw_uid_gpio and through the QICK II system registers) and the configuration hash
must match the description, else the test stops (ABORT) before any output is touched.

Loading (--load, default auto): when PYNQ records a loaded bitstream whose .bit and .hwh have this
build's sha256 (the board server loaded this image, or an earlier test did), the test attaches to it
without downloading (load_plan). On PYNQ 2.7 a process sees only its own downloads, so a test started
by the board server also accepts the server's word (QICK_SERVE_LOADED_*: sha256 of what it loaded,
load id) when the sha256 match, records the build in its own PYNQ state and attaches (set_pl_record).
The identity check after loading (UID, configuration hash) holds either way. A download reconfigures the fabric and restarts every RF-DAC and
RF-ADC tile; without multi-tile sync each restart gives the converters a new latency, which turns the
readout phase by hundreds of degrees (slab/notes/qick2-phase.md). Attaching keeps the phase of the
load across runs. --load download forces the old behaviour; --load attach refuses to download.

RF settings: every script that drives an output sets the RF Out card's two
attenuators and its filter, and the RF In card's attenuator and filter, explicitly, and
records them. There are no amplitude limits; --max-amp sets one. (The RF In chain of the BF1 box
is overdriven, and its data wrong, at low card attenuation.) Outputs are switched off (amplitude 0, cards back to maximum
attenuation) in a ``finally``.
"""
import argparse
import json
import os
import signal
import sys
import time
import traceback

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import bt_harness as H  # noqa: E402

Abort, Skip, Result, EXIT_CODES = H.Abort, H.Skip, H.Result, H.EXIT_CODES

# No amplitude limits (decided by the lab head, 2026-12-29: no amplitude can damage a sample or the electronics).
# --max-amp sets one for a run that wants it.
SAFE = dict(max_gain=1.0,           # generator amplitude, fraction of full scale
            min_dac_att_db=0.0,     # att1 + att2 of the RF Out card
            min_adc_att_db=0.0,     # RF In card attenuator
            max_cap_words=4096)
SCAN_AMP = 0.05                     # top of an amplitude scan whose range the arguments leave open (or --max-amp)
DSA_DEFAULT_DB = 20.0               # RFSoC ADC step attenuator (0 .. 27 dB) unless --dsa-db
DSA_SAFE_DB = 27.0                  # ... and on exit
DETECT_SIGMA = 6.0                  # a tone is "there" when its coherent amplitude is >= this many
                                    # standard errors of the noise (see tone_in_capture)
# Test tone defaults. On BF1 (image U2, through the chip line) amplitude 0.02 with 12 pulses gave
# about 2 standard errors and 128 pulses about 5: the pulse-train tests now integrate as long as
# the capture allows (default_pulses) at DEFAULT_AMP.
DEFAULT_AMP = 0.04
MAX_PULSES = 96                     # 1024-sample pulses: 11.4 us at 8601.6 MS/s, inside 4096 capture words


def default_pulses(board, cap, pre_ns, lo=4):
    """The most 1024-sample pulses (at most MAX_PULSES) whose train, with pre_ns before it and 2 us
    after, fits the capture (its words, at most SAFE max_cap_words)."""
    d = board.desc
    words = min(cap['words'], SAFE['max_cap_words'])
    t_us = words * cap['samples_per_word'] / d['clocks']['adc_fs_MSps'] - pre_ns / 1000.0 - 2.0
    n = int(t_us * d['clocks']['dac_fs_MSps'] // 1024)
    return max(lo, min(MAX_PULSES, n))


def detect_hint(res, r, amp, pulses, max_gain, what='the tone'):
    """When a tone was not detected but something is there (1.5 .. DETECT_SIGMA standard errors),
    note what would reach 1.5 x DETECT_SIGMA: n_sigma grows with the amplitude and with the
    square root of the pulses integrated."""
    ns = r.get('n_sigma', 0.0)
    if r.get('detected') or not 1.5 <= ns:
        return
    f = 1.5 * DETECT_SIGMA / ns
    res.note('%s at %.1f standard errors: for %.0f, raise --amp to %.3g%s or --pulses to %d (capture permitting), '
             'or lower the attenuation' % (what, ns, 1.5 * DETECT_SIGMA, amp * f,
                                          ' (above the limit %.3g)' % max_gain if amp * f > max_gain else '',
                                          int(np.ceil(pulses * f * f))))


def find_build(image_dir, need_files=True):
    """Files of a delivered QICK II build directory."""
    bj = os.path.join(image_dir, 'build.json')
    if not os.path.exists(bj):
        raise Abort('%s has no build.json: not a delivered QICK II build directory' % image_dir)
    with open(bj) as f:
        info = json.load(f)
    if info.get('kind') != 'qick2':
        raise Abort('%s: build.json is not a QICK II build (kind %r)' % (image_dir, info.get('kind')))
    files = {}
    for key in ('bit', 'hwh'):
        fn = info.get('files', {}).get(key)
        if fn is None and not need_files:
            continue
        if fn is None:
            raise Abort('build.json has no files.%s entry (the build was not finished)' % key)
        files[key] = os.path.join(image_dir, fn)
    files['desc'] = os.path.join(image_dir, info['description'])
    return info, files


def pl_bitfile():
    """The path PYNQ recorded for the bitstream it last downloaded (any process), or None."""
    try:
        from pynq import PL
        return PL.bitfile_name or None
    except Exception:
        return None


def server_load(environ=None):
    """What the board server that started this process (qick.boardserver run entry) says it loaded
    onto the FPGA: dict(bit, hwh (its store paths), bit_sha256, hwh_sha256, load_id), or None when
    this process was not started by a server that loaded the image itself."""
    env = os.environ if environ is None else environ
    got = dict(bit=env.get('QICK_SERVE_LOADED_BIT'), hwh=env.get('QICK_SERVE_LOADED_HWH'),
               bit_sha256=env.get('QICK_SERVE_LOADED_BIT_SHA256'), hwh_sha256=env.get('QICK_SERVE_LOADED_HWH_SHA256'),
               load_id=env.get('QICK_SERVE_LOAD_ID'))
    if not (got['bit_sha256'] and got['hwh_sha256'] and got['load_id']):
        return None
    return got


def set_pl_record(bit, timestamp, device=None):
    """Record in this process's PYNQ state that bit (absolute path, its .hwh beside it) is on the FPGA,
    as a download would (ip, gpio, interrupt and memory dictionaries from its .hwh, the timestamp and the
    path), without touching the FPGA. Returns 'already' (PYNQ records this path) or 'set'.

    Needed on PYNQ 2.7: Overlay/QickSoc(download=False) works only when PYNQ records this path as loaded
    (Overlay.is_loaded), and with no global PL server for the embedded device each process has its own,
    empty, record (pynq/pl_server/device.py Device.__init__, server_type 'fallback'). Device.reset is the
    call PYNQ itself makes after a download (Device.post_download); it exists with the same signature on
    PYNQ 2.6 to 3.x. On PYNQ 3.x, Overlay(download=False) sets the path itself, so this changes nothing
    there. Call it only when the image on the FPGA is known to be this file (the caller compares sha256)."""
    if device is None:
        from pynq import Device
        device = Device.active_device
    if getattr(device, 'bitfile_name', None) == bit:
        return 'already'
    parser = device.get_bitfile_metadata(bit)
    device.reset(parser, timestamp, bit)
    got = getattr(device, 'bitfile_name', None)
    if got != bit:
        raise RuntimeError('PYNQ still records %r after Device.reset' % (got,))
    return 'set'


def load_plan(mode, info, pl_bit, sha=None, server=None, own_bit=None):
    """Download the build, or attach to the bitstream on the FPGA? Returns dict(action 'attach' or
    'download', bit: the .bit path to construct from (attach: a path PYNQ records, or will record,
    as loaded, which PYNQ 2.7 needs for download=False), why, and for an attach through the board
    server pl_record: the PYNQ timestamp to record before constructing (set_pl_record)).

    mode 'download': always download. 'auto': attach when pl_bit (pl_bitfile()) and its .hwh have
    the sha256 build.json gives for this build; else, when PYNQ records nothing (PYNQ 2.7: the record
    of the server's load lives in the server's process only) and server (server_load()) says it
    loaded a .bit and .hwh with this build's sha256, attach on own_bit (this build's .bit, checked
    by the caller) after recording it; else download. 'attach': as auto, but Abort instead of
    downloading. A download restarts every converter tile (new latencies, new readout phase without
    multi-tile sync); attaching leaves the converters as the load left them."""
    sha = sha or H.sha256
    if mode not in ('auto', 'download', 'attach'):
        raise Abort('--load %r: auto, download or attach' % mode)
    if mode == 'download':
        return dict(action='download', bit=None, why='--load download')
    want = info.get('sha256', {})
    why = None
    if not pl_bit:
        why = 'PYNQ records no loaded bitstream'
        if server is not None:
            same = bool(want.get('bit') and want.get('hwh') and server['bit_sha256'] == want['bit']
                        and server['hwh_sha256'] == want['hwh'])
            if same and own_bit:
                return dict(action='attach', bit=os.path.abspath(own_bit), pl_record='qick-serve load %s'
                            % server['load_id'], why='the board server loaded this build (load %s, .bit and .hwh '
                            'sha256 match); PYNQ records no bitstream in this process' % server['load_id'])
            why += (' and the board server\'s load %s is not this build (sha256 differ)' % server['load_id']
                    if not same else ' and no .bit of this build is given')
    else:
        hwh = os.path.splitext(pl_bit)[0] + '.hwh'
        try:
            same = sha(pl_bit) == want.get('bit') and sha(hwh) == want.get('hwh')
        except OSError as e:
            same, why = False, 'the recorded bitstream %s cannot be read (%s)' % (pl_bit, e)
        if same:
            return dict(action='attach', bit=pl_bit,
                        why='PYNQ records %s as loaded and its .bit and .hwh have this build\'s sha256' % pl_bit)
        why = why or 'the loaded bitstream %s (or its .hwh) is not this build' % pl_bit
        if server is not None:
            # PYNQ records something else here: do not override it with the server's word
            why += ' (the board server says load %s; PYNQ\'s record wins)' % server['load_id']
    if mode == 'attach':
        raise Abort('--load attach: %s; nothing loaded' % why)
    return dict(action='download', bit=None, why=why)


def avtt_needed(hwh):
    """DAC_AVTT (V) the image's RF-DAC output mode needs, from its .hwh (as QickSoc decides it):
    3.0 for VOP or 32 mA, 2.5 for 20 mA."""
    import re
    t = open(hwh, errors='replace').read()
    vop = re.search(r'NAME="C_DAC_VOP_Mode" VALUE="(\d)"', t)
    cur = re.search(r'NAME="C_DAC_Output_Current" VALUE="(\d)"', t)
    if (vop and vop.group(1) == '1') or (cur and cur.group(1) == '1'):
        return 3.0
    return 2.5


def read_avtt():
    """DAC_AVTT (V) from the board's sensor, or None where it cannot be read."""
    try:
        from qick.board_utils import read_dac_avtt
        return round(float(read_dac_avtt()), 3)
    except Exception:
        return None


# ---- which tones a test plays
def is_readout_tone(d, t):
    """A tone for the readout by its name or its channel's ('readout', 'readout.tone', 'q0.ro')."""
    return bool({'readout', 'ro'} & set(t['name'].split('.'))) or d['channels'][t['channel']]['name'] == 'readout'


def drive_channels(d):
    """The channels that play something other than a readout tone or a bias level."""
    return [c for c in d['channels'] if any(not is_readout_tone(d, d['tones'][i]) and d['tones'][i]['name'].split('.')[-1] != 'bias' for i in c['tones'])]


def several_drives(d):
    """More than one drive channel: a test must then be told what to play, so that no DAC is driven by a default."""
    return len(drive_channels(d)) > 1


def channel_list(d):
    return '; '.join('channel %d = DAC %s: %s' % (c['index'], c['dac'], ', '.join(d['tones'][i]['name'] for i in c['tones'])) for c in d['channels'])


def find_tone(d, x):
    """A tone's description by name or index."""
    for t in d['tones']:
        if t['name'] == x or str(t['index']) == str(x):
            return t
    raise Abort('tone %r is not in this image (tones: %s)' % (x, ', '.join(sorted(t['name'] for t in d['tones']))))


def pick_tones(d, drive, read):
    """(drive tone, readout tone) descriptions, from the names given or None. Defaults only where the image leaves no choice:
    drive: the tone 'drive', else the first one of the only drive channel; readout: the only readout tone, else (one channel) its last
    tone. With several drive channels the drive must be given, and the readout too if the image has no tone named for it."""
    if several_drives(d) and drive is None:
        raise Abort('this image has several drive channels: give --drive-tone (and --read-tone if it has no tone of its own for the readout). %s' % channel_list(d))
    ros = [t for t in d['tones'] if is_readout_tone(d, t)]
    if drive is not None:
        a = find_tone(d, drive)
    else:
        ts = [d['tones'][i] for i in (drive_channels(d) or d['channels'])[0]['tones']]
        a = next((t for t in ts if t['name'] == 'drive'), ts[0])
    if read is not None:
        b = find_tone(d, read)
    elif len(ros) == 1:
        b = ros[0]
    elif any(t['name'] == 'readout' for t in ros):
        b = next(t for t in ros if t['name'] == 'readout')
    elif not several_drives(d):
        b = d['tones'][d['channels'][-1]['tones'][-1]]
    else:
        raise Abort('this image has no tone of its own for the readout: give --read-tone. %s' % channel_list(d))
    if a['index'] == b['index']:
        raise Abort('drive and readout are the same tone (%s): this test needs two players. Give --drive-tone and --read-tone; where one player '
                    'plays the gates and the readout, two tones of one DAC will do' % a['name'])
    return a, b


def pick_channel(d, channel, tone, default=0, which=-1):
    """(channel, tone) descriptions of a test that plays one tone, from --channel (index or None) and --tone (name, index or None).
    Without both: channel ``default``, unless the image has several drive channels. ``which``: the channel's first (0) or last (-1) tone."""
    if tone is not None:
        t = find_tone(d, tone)
        if channel is not None and t['channel'] != channel:
            raise Abort('tone %s is on channel %d, not %d' % (t['name'], t['channel'], channel))
        return d['channels'][t['channel']], t
    if channel is None:
        if several_drives(d):
            raise Abort('this image has several drive channels: say which one to play with --channel or --tone. %s' % channel_list(d))
        channel = default
    if not -len(d['channels']) <= channel < len(d['channels']):
        raise Abort('no channel %d. %s' % (channel, channel_list(d)))
    c = d['channels'][channel]
    return c, d['tones'][c['tones'][which]]


def fixed_channel(board, args):
    """The program is built for channel 0: with several drive channels the user has to say so."""
    d = board.desc
    if len(d['channels'][0]['tones']) < 2:
        raise Skip('this program plays two tones of channel 0, and channel 0 (DAC %s) has only one' % d['channels'][0]['dac'])
    ch, _ = pick_channel(d, args.channel, None)
    if ch['index'] != 0:
        raise Abort('this program is built for channel 0 (DAC %s): --channel 0 is the only choice' % d['channels'][0]['dac'])
    return ch


def read_lanes(arg):
    """The lanes of --lanes: a file, or its content as text (a run through the board server or labdev has no file to give)."""
    arg = str(arg)
    if arg.lstrip().startswith('{'):
        return json.loads(arg)['lanes']
    with open(arg) as f:
        return json.load(f)['lanes']


def pick_many(d, names):
    """The tones that play in a test of all players: --tones all, none, or names. Returns (playing, silent): the silent ones' players
    run too, at amplitude 0. Default: all, unless the image has several drive channels."""
    if names is None:
        if several_drives(d):
            raise Abort('this test runs every player, and this image has several drive channels: give --tones all, or the names of those that may play '
                        '(the others run at amplitude 0), or --tones none. %s' % channel_list(d))
        names = ['all']
    on = list(d['tones']) if names == ['all'] else [] if names == ['none'] else [find_tone(d, x) for x in names]
    ks = {t['index'] for t in on}
    return on, [t for t in d['tones'] if t['index'] not in ks]


TONES_HELP = 'the tones that play: all, none or names (default all; required with several drive channels). The other players run at amplitude 0'


def pick_readout(d, x, near=None):
    """The readout ``x`` (name or index). Default: the only one, or the one whose name belongs to the tone ``near`` (chip1.q0: chip1.r0), or
    one with the first part of its name (chip1), or readout 0."""
    ros = d['readouts']
    if x is not None:
        for r in ros:
            if r['name'] == x or str(r['index']) == str(x):
                return r
        raise Abort('readout %r is not in this image (readouts: %s)' % (x, ', '.join(r['name'] for r in ros)))
    if near is not None and '.' in near:
        a, b = near.split('.', 1)
        for ok in (lambda n: n == '%s.r%s' % (a, b.lstrip('q')), lambda n: n.split('.')[0] == a):
            for r in ros:
                if '.' in r['name'] and ok(r['name']):
                    return r
    return ros[0]


def need_image(board, avg=True):
    """Skip on an image without a conductor, a readout or (avg) an on-chip averager."""
    d = board.desc
    if d.get('conductor') is None or not d.get('readouts'):
        raise Skip('this image has no conductor or no readout')
    if avg and not d.get('averagers'):
        raise Skip('this image has no on-chip averager (readouts[].averager), and this test needs one')


class Q2Board:
    """The loaded QICK II image and the guard rails."""

    def __init__(self, args, res):
        self.args, self.res = args, res
        self.info, self.files = find_build(args.image_dir, need_files=not args.dry_run)
        from qick.qick2 import top
        self.top = top
        self.desc = top.load_description(self.files['desc'])
        res.firmware = {'image': self.info['name'], 'build_uid': self.info['uid'], 'cfg_hash': self.info['cfg_hash'],
                        'source_commit': self.info.get('source_commit')}
        res.versions = H.versions()
        self.fake = bool(args.dry_run)
        if self.fake:
            from qick.qick2 import top_fake
            self.window = top_fake.FakeWindow(self.desc)
            self.soc = None
            self.q2 = top.Qick2Core(self.window, self.desc)
            self._fake_sync(1)
            res.note('DRY RUN: QICK II window simulated by qick.qick2.top_fake (numbers are not measurements)')
        else:
            for key in ('bit', 'hwh'):
                got = H.sha256(self.files[key])
                if got != self.info['sha256'][key]:
                    raise Abort('sha256 of %s is %s, build.json says %s' % (self.files[key], got[:16],
                                                                             self.info['sha256'][key][:16]))
                res.firmware[key + '_sha256'] = got
            need = avtt_needed(self.files['hwh'])
            now = read_avtt()
            res.measure('DAC_AVTT before load', now, 'V')
            res.measure('DAC_AVTT the image needs', need, 'V')
            if args.keep_avtt and now is not None and abs(now - need) > 0.1:
                raise Abort('--keep-avtt: DAC_AVTT is %.3f V and this image needs %.1f V (its DAC output mode); '
                            'nothing loaded' % (now, need))
            plan = load_plan(args.load, self.info, pl_bitfile(), server=server_load(), own_bit=self.files['bit'])
            if plan.get('pl_record'):
                try:
                    plan['pl_record_result'] = set_pl_record(plan['bit'], plan['pl_record'])
                except Exception as e:
                    why = 'could not record the server\'s load in PYNQ (%s: %s)' % (type(e).__name__, e)
                    if args.load == 'attach':
                        raise Abort('--load attach: %s; nothing loaded' % why)
                    plan = dict(action='download', bit=None, why=why)
            res.firmware['load'] = dict(plan)
            self._construct(plan)
            res.measure('DAC_AVTT after load', read_avtt(), 'V')
        # said by the user which tone or channel? (asked now: a test may fill in a default later)
        self.given = any(getattr(args, x, None) is not None for x in ('tone', 'channel', 'tones', 'drive_tone', 'read_tone'))
        self._guard()
        self.verify()
        # what one register access costs from this host (on the board about 90 us): leads follow it
        self.io = self.q2.io_cost()
        res.measure('register access cost (write, read)', [round(self.io['write'] * 1e6, 1),
                                                           round(self.io['read'] * 1e6, 1)], 'us')

    def again(self, args, res):
        """The same board for the next run of a process that stays (main_again): what a new Q2Board does after attaching. The files are the
        ones checked when the process started; that the image is still on the FPGA is asked again."""
        last, self.args, self.res = self.res, args, res
        res.firmware, res.versions = dict(last.firmware), last.versions
        res.measure('bitstream', 'still attached (this process did the run before)')
        self.driven, self.playing, self.named = {}, set(), False
        self.given = any(getattr(args, x, None) is not None for x in ('tone', 'channel', 'tones', 'drive_tone', 'read_tone'))
        self.verify()
        res.measure('register access cost (write, read)', [round(self.io['write'] * 1e6, 1), round(self.io['read'] * 1e6, 1)], 'us')

    def _construct(self, plan):
        """Qick2Soc for this build: downloaded, or attached to the bitstream already on the FPGA
        (no download: the converter tiles are not restarted, nor the RF-board ADC tiles)."""
        from qick.qick2 import top
        attach = plan['action'] == 'attach'
        print('%s %s ... (%s)' % ('attaching to the loaded' if attach else 'loading', self.info['name'], plan['why']))
        t0 = time.time()
        kw = dict(download=False, rfbox={'restart_adc': False}) if attach else {}
        self.soc = top.Qick2Soc(plan['bit'] if attach else self.files['bit'], description=self.files['desc'], **kw)
        self.q2 = self.soc.q2
        self.sync = self.soc.tile_sync
        self._note_sync()
        self.res.measure('bitstream', 'attached (no download; converter tiles not restarted)' if attach else
                         'downloaded (fabric reconfigured, every converter tile restarted)')
        self.res.measure('%s seconds' % ('attach' if attach else 'download'), round(time.time() - t0, 2), 's')

    def reload(self):
        """Download the build again (fabric reconfigured, every converter tile restarted) and check
        its identity: q2t10_phase measures what a load does to the readout phase. Dry run: a new
        simulated window (its tones get new random phases, as a load gives without multi-tile sync)."""
        if self.fake:
            from qick.qick2 import top_fake
            self._fake_loads = getattr(self, '_fake_loads', 0) + 1
            self.window = top_fake.FakeWindow(self.desc, seed=1 + self._fake_loads)
            self.q2 = self.top.Qick2Core(self.window, self.desc)
            self._fake_sync(1 + self._fake_loads)
        else:
            self.soc = None
            self._construct(dict(action='download', bit=None, why='reload'))
        self._guard()
        self.verify()
        self.io = self.q2.io_cost()

    # ---- what this test may drive
    def need_capture(self, what='it looks at the tone in the raw samples'):
        """Skip on an image without a raw ADC capture."""
        if not self.desc.get('captures'):
            raise Skip('this image has no raw ADC capture, and this test needs one (%s)' % what)

    def will_drive(self, tones, silent=(), named=True):
        """Print and record the DACs this test drives, before it does. Every other player is held: a held player plays nothing,
        whatever its tables hold and whatever is sent to it. ``silent``: players that run at amplitude 0."""
        d = self.desc
        old, self.driven = getattr(self, 'driven', None), dict(getattr(self, 'driven', None) or {})
        for t in tones:
            x = self.driven.setdefault(d['channels'][t['channel']]['dac'], [])
            if t['name'] not in x:
                self.driven[d['channels'][t['channel']]['dac']] = x + [t['name']]
        self.named = named
        self.playing = getattr(self, 'playing', set()) | {t['index'] for t in list(tones) + list(silent)}
        for t in d['tones']:
            if t['index'] not in self.playing:
                self.q2.player(t['index']).hold(True)
        if self.driven != old:
            txt = '; '.join('DAC %s (%s)' % (k, ', '.join(v)) for k, v in self.driven.items()) or 'no DAC'
            print('  will drive %s%s' % (txt, '; %d other players run at amplitude 0' % len(silent) if silent else ''), flush=True)
            self.res.measure('DACs driven', txt)

    def _guard(self):
        """Tables (which release a player) go only to tones that will_drive() has named. A test that names none may play what its arguments
        name, or anything where there is one drive channel."""
        q2 = self.q2
        load = q2.load_tables

        def load_tables(tone, *a, **k):
            if any(tone in (x['name'], x['target']) for x in self.desc.get('triggers', [])):
                return load(tone, *a, **k)                              # pins, no DAC
            t = q2.tone(tone)
            if t['index'] not in getattr(self, 'playing', ()):          # the test named others, or none
                if getattr(self, 'named', False) or (several_drives(self.desc) and not self.given):
                    raise Abort('tone %s (DAC %s) was not named for this test: nothing is played there. %s' % (
                        t['name'], self.desc['channels'][t['channel']]['dac'], channel_list(self.desc)))
                self.will_drive([t], named=False)
            return load(tone, *a, **k)
        q2.load_tables = load_tables

    def _fake_sync(self, seed):
        """Dry run of an image with [clocks] tile_sync: simulated converters, the library's own sync."""
        self.sync = None
        if self.desc['rfdc'].get('mts'):
            from qick.qick2 import tilesync, top_fake
            self.sync = tilesync.TileSync(self.q2, top_fake.FakeConverters(seed))
            self.sync.run(reset=True, why='load')
            self._note_sync()

    def _note_sync(self):
        """The last tile sync into the result (nothing for an image without it)."""
        if self.sync is None:
            return
        r = self.sync.record
        self._syncs = getattr(self, '_syncs', []) + [r]
        self.res.firmware['tile_sync'] = self._syncs
        for k in ('dac', 'adc'):
            if k in r:
                self.res.measure('tile sync %d (%s), %s latency by tile, offset, target' % (len(self._syncs), r['why'], k.upper()),
                                 [r[k]['latency'], r[k]['offset'], r[k]['target']], 'samples')
        if len(self._syncs) == 1 and any(r[k]['target'] < 0 for k in ('dac', 'adc') if k in r):
            self.res.note('tile sync without fixed target latencies (rfdc.mts.target_latency in the description is -1): the '
                          'driver takes the largest latency it finds, which can differ from one load to the next')

    def restart_tiles(self, dac_tiles=(), adc_tiles=()):
        """StartUp of these RF-DAC and RF-ADC tiles (no fabric reload): re-locks their PLLs and
        restarts their clock dividers and FIFOs, which without multi-tile sync can change their
        latency. An image with tile sync is synced again afterwards. Otherwise nothing in the dry run."""
        if self.sync is not None:
            self.sync.restart_tiles(dac=dac_tiles, adc=adc_tiles)
            self._note_sync()
            return
        if self.fake:
            return
        for kind, tiles in (('dac', dac_tiles), ('adc', adc_tiles)):
            for t in tiles:
                self.soc.rf._get_tile(kind, int(t)).StartUp()

    def ahead(self, n_access, what='start'):
        """A system time far enough ahead for n_access more register accesses (Qick2Core.lead_cycles,
        from the measured cost), or --lead-ms if given. Load tables and envelopes before calling
        this: the lead covers only what is written after it."""
        if self.args.lead_ms is not None:
            lead = int(round(self.args.lead_ms * 1e-3 * self.desc['clocks']['G_MHz'] * 1e6))
        else:
            lead = self.q2.lead_cycles(n_access)
        self.res.measure('lead for the %s' % what, round(lead / self.desc['clocks']['G_MHz'], 1), 'us')
        return self.q2.time() + lead

    def check_ahead(self, t, what='the start'):
        """LateError (status ERROR, with numbers) if t had passed when everything for it was written."""
        return self.q2.check_ahead(t, what)

    def dac_zone(self, channel, freqs_mhz, zone=None):
        """Nyquist zone of a channel's DAC for these tone frequencies: zone if given (1 or 2), else
        2 when any frequency is above fs/2. Every frequency must be below fs; a frequency outside
        the zone set is allowed (the other zone's image is weaker) and noted. Sets the RFDC (zone 2:
        mixed mode) and returns the zone."""
        fs = self.desc['clocks']['dac_fs_MSps']
        fl = [float(f) for f in freqs_mhz]
        for f in fl:
            if not 0 < f < fs:
                raise Abort('frequency %.3f MHz: a DAC tone must lie in 0 .. %.1f MHz (zones 1 and 2 of %.1f MS/s)'
                            % (f, fs, fs))
        zones = [self.top.nyquist_zone(f, fs) for f in fl]
        z = int(zone) if zone is not None else max(zones)
        if z not in (1, 2):
            raise Abort('DAC Nyquist zone %r: 1 or 2' % zone)
        if any(zf != z for zf in zones):
            self.res.note('DAC zone %d with tones in zones %s: the others play as weaker images' % (z, zones))
        self.res.measure('DAC %s Nyquist zone' % self.desc['channels'][channel]['dac'], z)
        self.set_nyquist(channel, z)
        return z

    def verify(self):
        probs = self.q2.check_identity()
        if not self.fake:
            g = self.soc.fw_uid_gpio
            uid = g.read(H.GPIO_CH[1]) & 0xFFFFFFFF
            if uid != int(self.info['uid'], 16):
                probs.append('fw_uid_gpio reads 0x%08X, build.json says %s' % (uid, self.info['uid']))
        if probs:
            raise Abort('; '.join(probs))
        self.res.firmware['identity'] = 'ok'
        print('QICK II image %s, UID %s, configuration hash %s: identity checked'
              % (self.info['name'], self.info['uid'], self.info['cfg_hash']))

    # ---- RF board: explicit settings within SAFE
    def no_rf_board(self, what):
        """True (and a note, once) on an image built without an RF board (rf_board.present false):
        the converters connect straight to the lab's own chain, so card attenuators, filters, RF In
        amplifiers and the ADC step attenuators are left as the image load set them."""
        if (self.desc.get('rf_board') or {}).get('present', True):
            return False
        if not getattr(self, '_noted_no_rfb', False):
            self.res.note('image without an RF board: no card attenuation, filter or ADC step attenuator set '
                          '(the external chain is the lab\'s own)')
            self._noted_no_rfb = True
        self.res.measure('%s: RF board' % what, 'none')
        return True

    def set_dac_card(self, channel, att1, att2, filt):
        if self.no_rf_board('DAC %s' % self.desc['channels'][channel]['dac']):
            return
        ch = self.desc['channels'][channel]
        rb = ch['rf_board']
        if rb is None or rb['card'] != 'rf_out':
            raise Abort('channel %s is not on an RF Out card (%r)' % (ch['name'], rb))
        if att1 + att2 < self.limits['min_dac_att_db']:
            raise Abort('DAC card attenuation %.2f + %.2f dB is below the limit %.1f dB (cold sample)'
                        % (att1, att2, self.limits['min_dac_att_db']))
        self.res.measure('DAC card port %d attenuation' % rb['port'], [att1, att2], 'dB')
        self.res.measure('DAC card port %d filter' % rb['port'], filt)
        if self.fake:
            return
        chain = self.soc.dac_chains[rb['port']]
        chain.enable_rf(att1, att2)
        self._filter(chain, filt)

    def set_adc_card(self, capture, att, filt):
        if self.no_rf_board('capture %s' % self.desc['captures'][capture]['name']):
            return
        cp = self.desc['captures'][capture]
        rb = cp['rf_board']
        if rb is None or rb['card'] != 'rf_in':
            raise Abort('capture %s is not on an RF In card (%r)' % (cp['name'], rb))
        if att < self.limits['min_adc_att_db']:
            raise Abort('ADC card attenuation %.2f dB is below %.1f dB: the RF In chain is overdriven'
                        % (att, self.limits['min_adc_att_db']))
        self.res.measure('ADC card port %d attenuation' % rb['port'], att, 'dB')
        self.res.measure('ADC card port %d filter' % rb['port'], filt)
        if self.fake:
            return
        chain = self.soc.adc_chains[rb['port']]
        chain.enable_rf(att)
        self._filter(chain, filt)
        self._dsa(cp['adc'])
        self.rf_in_settle(rb['port'], cp['adc'])

    def set_ro_card(self, readout, att, filt):
        """The RF In card of readout `readout` (as set_adc_card for a capture)."""
        if self.no_rf_board('readout %s' % self.desc['readouts'][readout]['name']):
            return
        rd = self.desc['readouts'][readout]
        rb = rd['rf_board']
        if rb is None or rb['card'] != 'rf_in':
            raise Abort('readout %s is not on an RF In card (%r)' % (rd['name'], rb))
        if att < self.limits['min_adc_att_db']:
            raise Abort('ADC card attenuation %.2f dB is below %.1f dB: the RF In chain is overdriven'
                        % (att, self.limits['min_adc_att_db']))
        self.res.measure('ADC card port %d attenuation' % rb['port'], att, 'dB')
        self.res.measure('ADC card port %d filter' % rb['port'], filt)
        if self.fake:
            return
        chain = self.soc.adc_chains[rb['port']]
        chain.enable_rf(att)
        self._filter(chain, filt)
        self._dsa(rd['adc'])
        self.rf_in_settle(rb['port'], rd['adc'])

    # RF In switch-on (BF1, image U2): after enable_rf the receive chain needs 1-2 s before a
    # capture carries the line; a capture at once has the ADC's own noise only.
    SETTLE_MIN_S, SETTLE_STEP_S, SETTLE_TOL = 1.0, 0.25, 0.03

    def rf_in_settle(self, port, adc):
        """Wait, once per RF In port (again after safe_off), until its chain has switched on: the
        rms of a short capture on the same ADC stops changing (SETTLE_TOL between captures
        SETTLE_STEP_S apart, after at least SETTLE_MIN_S), or --rf-settle-s passes (then a note:
        the first measurement may be low). Without a capture on that ADC: a fixed --rf-settle-s
        wait. --rf-settle-s 0: no wait."""
        done = getattr(self, '_rf_settled', set())
        self._rf_settled = done
        tmax = self.args.rf_settle_s
        if self.fake or port in done or tmax <= 0:
            return
        done.add(port)
        caps = [c for c in self.desc.get('captures', []) if str(c.get('adc')) == str(adc)]
        t0 = time.time()
        if not caps:
            time.sleep(tmax)
            self.res.measure('RF In port %d: switch-on wait (no capture on ADC %s to check the level)' % (port, adc),
                             tmax, 's')
            return
        cap = caps[0]
        rms = []
        while True:
            t = self.ahead(4, 'RF In level capture')
            self.q2.capture_arm(cap['index'], t, min(512, cap['words']))
            x, _ = self.q2.capture_read(cap['index'], min(512, cap['words']))
            rms.append(float(np.std(np.asarray(x, dtype=float))))
            el = time.time() - t0
            if el >= self.SETTLE_MIN_S and len(rms) >= 3 and \
                    max(abs(rms[-1] - rms[-2]), abs(rms[-2] - rms[-3])) <= self.SETTLE_TOL * rms[-1]:
                ok = True
                break
            if el >= tmax:
                ok = False
                break
            time.sleep(self.SETTLE_STEP_S)
        self.res.measure('RF In port %d switch-on: capture rms (ADC LSB) every %.2f s' % (port, self.SETTLE_STEP_S),
                         [round(v, 1) for v in rms])
        self.res.measure('RF In port %d switch-on: settled' % port, ok, 'after %.2f s' % (time.time() - t0))
        if not ok:
            self.res.note('RF In port %d: the capture level was still changing after %.1f s (%s): the first '
                          'measurements may be low' % (port, tmax, [round(v, 1) for v in rms[-3:]]))

    def _dsa(self, adc):
        """The RFSoC ADC's step attenuator (--dsa-db, 0 .. 27 dB), set every time and recorded."""
        att = self.args.dsa_db
        if not 0 <= att <= 27:
            raise Abort('--dsa-db %.1f: the ADC step attenuator takes 0 .. 27 dB' % att)
        self._dsa_used = getattr(self, '_dsa_used', set()) | {str(adc)}
        got = att if self.fake else self.soc.set_adc_attenuator(str(adc), att)
        self.res.measure('ADC %s step attenuator' % adc, got if got is not None else att, 'dB')

    @staticmethod
    def _filter(chain, filt):
        if filt == 'bypass':
            chain.set_filter_raw(hpf=-1, lpf=-1)
        else:
            fc, bw = filt
            chain.set_filter(fc=fc / 1000.0, bw=bw / 1000.0, ftype='bandpass')

    def safe_off(self):
        """Outputs off: every tone and trigger player held (no pulses, pins idle), cards to maximum attenuation."""
        for t in [t['index'] for t in self.desc['tones']] + [t['target'] for t in self.desc.get('triggers', [])]:
            try:
                self.q2.player(t).hold(True)
            except Exception:
                pass
        if self.fake:
            return
        # RF In: amplifier off, the ADC step attenuators to maximum
        for it in list(self.desc.get('captures', [])) + list(self.desc.get('readouts', [])):
            rb = it.get('rf_board')
            if rb and rb['card'] == 'rf_in':
                try:
                    self.soc.adc_chains[rb['port']].disable()
                except Exception:
                    pass
                getattr(self, '_rf_settled', set()).discard(rb['port'])
        for adc in getattr(self, '_dsa_used', ()):
            try:
                self.soc.set_adc_attenuator(adc, DSA_SAFE_DB)
            except Exception:
                pass
        for ch in self.desc['channels']:
            rb = ch['rf_board']
            if rb and rb['card'] == 'rf_out':
                try:
                    self.soc.dac_chains[rb['port']].enable_rf(31.75, 31.75)
                except Exception:
                    pass

    def gain_word(self, frac):
        if not 0 <= frac <= self.limits['max_gain']:
            raise Abort('amplitude %.3f of full scale is above the limit %.3f'
                        % (frac, self.limits['max_gain']))
        return int(round(frac * 32767))

    def set_nyquist(self, channel, zone=1):
        if not self.fake:
            self.soc.rf.set_nyquist(self.desc['channels'][channel]['dac'], zone, blocktype='dac')


def parser(test, doc):
    p = argparse.ArgumentParser(prog=test, description=doc.strip().splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=doc)
    p.add_argument('--image', required=True, help='delivered build directory (has build.json)')
    p.add_argument('--out', default=os.environ.get('BOARD_TEST_OUT', os.path.join(os.getcwd(), 'board-test-results')))
    p.add_argument('--dry-run', action='store_true', help='no board: simulated window (qick.qick2.top_fake)')
    p.add_argument('--rf-settle-s', type=float, default=6.0,
                   help='RF In switch-on: wait at most this long for the capture level to settle after enable_rf '
                        '(once per port; a fixed wait without a capture on the ADC; 0: none)')
    p.add_argument('--dsa-db', type=float, default=DSA_DEFAULT_DB,
                   help='RFSoC ADC step attenuator, dB (0 .. 27; default %.0f; %.0f on exit)' % (DSA_DEFAULT_DB, DSA_SAFE_DB))
    p.add_argument('--lead-ms', type=float, default=None,
                   help='schedule starts this far ahead (default: from the measured register-access cost)')
    p.add_argument('--load', default='auto', choices=['auto', 'download', 'attach'],
                   help='auto (default): attach without downloading when the FPGA already runs this build (PYNQ\'s '
                        'record, or the board server\'s QICK_SERVE_LOADED_*; sha256 checked), else download; '
                        'download: always (restarts the converters: a new readout phase without multi-tile sync); '
                        'attach: never download')
    p.add_argument('--keep-avtt', action='store_true',
                   help='stop before loading if the image would change DAC_AVTT (its DAC output mode differs)')
    p.add_argument('--max-amp', type=float, default=None,
                   help='optional amplitude limit, fraction of full scale, and the top of an amplitude scan without a given range (default: no limit); recorded')
    p.add_argument('--unsafe-limits', action='store_true',
                   help='no effect any more: there are no default limits (kept for old commands)')
    return p


TERM = [False]


def on_term(*_):
    """SIGTERM (a cancelled or timed-out run of the board server): stop as after Ctrl-C, so that main() still switches the outputs off:
    the conductor plays on without this process."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    TERM[0] = True
    raise KeyboardInterrupt


def main_again(run):
    """``run(argv, held)`` (main() with these two, its exit code back), and in an entry with keep_s of the board server (QICK_SERVE_KEEP, class Kept in qick/boardserver/server.py) then the next runs
    too, in this process and with the board it has. Ends the process."""
    held = []
    code = run(None, held)
    sys.stderr.flush()
    if 'QICK_SERVE_KEEP' not in os.environ or TERM[0]:
        sys.exit(code)
    import socket
    s = socket.socket(fileno=int(os.environ.pop('QICK_SERVE_KEEP'))).makefile('rw')
    while True:
        sys.stdout.flush()
        sys.stderr.flush()
        try:
            s.write(json.dumps(dict(returncode=code)) + '\n')
            s.flush()
            line = s.readline()
        except (OSError, KeyboardInterrupt):
            break
        if not line:
            break
        q = json.loads(line)
        os.environ.update(q['env'])
        for fd, k in ((1, 'stdout'), (2, 'stderr')):
            f = os.open(q[k], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
            os.dup2(f, fd)
            os.close(f)
        cmd = q['cmd']
        at = [i for i, x in enumerate(cmd) if os.path.basename(x) == os.path.basename(sys.argv[0])][0]
        code = run(cmd[at + 1:], held)
        if TERM[0]:
            sys.exit(code)
    sys.exit(0)


def main(test, doc, add_args, body, argv=None, held=None):
    """One run of a test. ``held``: a list that keeps the board for the next run (main_again)."""
    try:
        signal.signal(signal.SIGTERM, on_term)
    except ValueError:                                            # not the main thread
        pass
    try:    # progress lines show up as they happen when the output is a pipe (board_run, labdev)
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    p = parser(test, doc)
    if add_args is not None:
        add_args(p)
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        if held is None or not held:
            raise
        return e.code                                             # wrong arguments end the run, not the process that stays
    args.image_dir = os.path.abspath(args.image)
    args.image = os.path.basename(args.image_dir.rstrip('/'))     # names the result files
    res = Result(test, args, doc)
    print('=== %s on %s%s' % (test, args.image_dir, ' (dry run)' if args.dry_run else ''))
    board = None
    try:
        if held and held[0].args.image_dir == args.image_dir and held[0].fake == bool(args.dry_run) and args.load != 'download':
            board = held.pop()
            board.again(args, res)
        else:
            board = Q2Board(args, res)
        board.limits = dict(SAFE, scan=SCAN_AMP)
        if getattr(args, 'pi_amp', None):                              # a scan has to reach the pi amplitude that was given
            board.limits['scan'] = min(1.0, max(SCAN_AMP, 2.5 * args.pi_amp))
        if args.max_amp is not None:
            if not 0 < args.max_amp <= 1:
                raise Abort('--max-amp %r: 0 .. 1' % args.max_amp)
            board.limits['max_gain'] = board.limits['scan'] = args.max_amp
            res.note('--max-amp %.3f: amplitude limit set to it' % args.max_amp)
        body(board, args, res)
        res.finish()
    except Abort as e:
        res.set_status('ABORT', str(e))
    except Skip as e:
        res.set_status('SKIP', str(e))
    except KeyboardInterrupt:
        res.set_status('ERROR', 'cancelled or out of time' if TERM[0] else 'interrupted by the operator')
    except Exception as e:
        res.set_status('ERROR', '%s: %s' % (type(e).__name__, e))
        res.notes.append(traceback.format_exc())
        traceback.print_exc()
    finally:
        if board is not None:
            board.safe_off()
            if held is not None:
                held[:] = [board] if res.status != 'ERROR' else []
    files = res.save(args.out)
    print('=== %s: %s %s' % (test, res.status, res.reason))
    print('    result: %s' % files['json'])
    return EXIT_CODES[res.status]


def checkpoint(res, out_dir):
    """Save what has been measured so far (the stored arrays and the measurements) before a long
    analysis step, so that an interruption loses nothing: <test>_<image>_<stamp>_measured.npz / .json.
    The final result is saved as usual. Returns the .npz path (None without arrays)."""
    import datetime
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    base = os.path.join(out_dir, '%s_%s_%s%s_measured' % (res.test, getattr(res.args, 'image', 'none'), stamp,
                                                         '_dryrun' if getattr(res.args, 'dry_run', False) else ''))
    if not res.arrays:
        return None
    np.savez_compressed(base + '.npz', **res.arrays)
    with open(base + '.json', 'w') as f:
        json.dump(dict(test=res.test, measured=res.measured, checks=res.checks, notes=res.notes),
                  f, indent=1, default=str)
    return base + '.npz'


def run_limited(fn, timeout_s):
    """fn() in a forked process, its result back (picklable); None if it takes longer than
    timeout_s (the process is then terminated). Without fork (not Linux): fn() directly."""
    import multiprocessing as mp
    try:
        ctx = mp.get_context('fork')
    except ValueError:
        return fn()
    q = ctx.Queue()

    def child():
        try:
            q.put(('ok', fn()))
        except BaseException as e:  # noqa: B036 -- report anything to the parent
            q.put(('err', '%s: %s' % (type(e).__name__, e)))

    p = ctx.Process(target=child, daemon=True)
    p.start()
    try:
        kind, val = q.get(timeout=timeout_s)
    except Exception:
        p.terminate()
        p.join(5)
        return None
    p.join(5)
    if kind == 'err':
        raise RuntimeError('in the time-limited step: ' + val)
    return val


# ---- tones
def fit_readout(board, tone, read_ns, woff_ns, window_ns, res, early_ns=0.0, pieces=False):
    """Readout pulse (ns) within the envelope memory of `tone`, and the window inside the pulse.
    Returns (pulse samples, woff_ns, window_ns). A pulse longer than the memory (a band-limited
    block has 512 words in images S and T: 0.95 us at N = 35) is shortened to it; then a window
    that would leave the pulse is moved to start at 1/4 of the pulse and shortened to end 40 ns
    before the pulse end. Each change is written to the result as a note.
    early_ns: the window may end this much later (the signal arrives later than the pulse is played).
    pieces: the caller plays a longer pulse as equal flat pieces (read_pieces), so nothing is shortened; the window may end up to
    400 G cycles after the pulse (the line's delay, and the resonator still rings)."""
    t = board.q2.tone(tone)
    g = board.desc['clocks']['G_MHz'] / 1000.0
    mem = t['generator']['env_words'] * 16
    nr = 16 * int(round(read_ns * g))
    if pieces:
        n, piece = read_pieces(t, nr)
        nr = 16 * n * piece
        if (woff_ns + window_ns) * g > nr / 16 + 400:
            raise Abort('the window ends %.0f ns after the readout pulse: --window-ns, --woff-ns or --read-us' % (woff_ns + window_ns - nr / 16 / g))
        return nr, woff_ns, window_ns
    if nr > mem:
        nr = mem
        res.note('readout pulse %.0f ns does not fit the envelope memory of tone %s (%d samples): %.0f ns'
                 % (read_ns, t['name'], mem, nr / 16 / g))
    pulse_ns = nr / 16 / g
    if woff_ns + window_ns > pulse_ns - 40 + early_ns + 1e-6:
        w0, l0 = woff_ns, window_ns
        woff_ns = min(woff_ns, pulse_ns / 4)
        window_ns = min(window_ns, pulse_ns - 40 + early_ns - woff_ns)
        if window_ns <= 0:
            raise Abort('readout pulse %.0f ns has no room for a window' % pulse_ns)
        res.note('window %.0f ns from %.0f ns moved inside the %.0f ns pulse: %.0f ns from %.0f ns'
                 % (l0, w0, pulse_ns, window_ns, woff_ns))
    return nr, woff_ns, window_ns


def read_pieces(tone, nr):
    """A flat pulse of nr samples on `tone` as equal pieces back to back: (how many, words = G cycles of one)."""
    words, most = nr // 16, min(tone['generator']['env_words'], 256)
    n = 1 if words <= tone['generator']['env_words'] else -(-words // most)
    return n, -(-words // n)


def pulse_freq_word(board, tone, freqs_mhz):
    """The frequency word of a pulse on `tone` that plays freqs_mhz (one value or a list). A plain
    generator plays the first. A multi-tone block (description tones[].multi) gets its tone set 0
    written: tone k at freqs_mhz[k] with gain 1 / len(freqs_mhz) (so the sum stays within the
    pulse's amplitude), the block's other tones gain 0; the word selects set 0. A band-limited
    block (multi.band = 'limited') needs every frequency within multi.passband_mhz of the centre
    of the lowest and highest (its carrier); else Abort."""
    q2 = board.q2
    fl = [float(f) for f in (freqs_mhz if isinstance(freqs_mhz, (list, tuple)) else [freqs_mhz])]
    t = q2.tone(tone)
    m = t.get('multi')
    if not m:
        if len(fl) > 1:
            raise Abort('tone %s is one generator: one frequency, not %d' % (t['name'], len(fl)))
        return q2.freq_word(fl[0])
    nt = m['count']
    if len(fl) > nt:
        raise Abort('tone %s is a block of %d tones: at most %d frequencies' % (t['name'], nt, nt))
    if m.get('band') == 'limited':
        fc = (min(fl) + max(fl)) / 2
        if max(abs(f - fc) for f in fl) > m['passband_mhz']:
            raise Abort('tone %s is band-limited: the frequencies must lie within +-%.1f MHz of their centre '
                        '(%.1f MHz)' % (t['name'], m['passband_mhz'], fc))
    q2.load_tone_set(t['index'], 0, fl + [fl[0]] * (nt - len(fl)),
                     gains=[1.0 / len(fl)] * len(fl) + [0.0] * (nt - len(fl)))
    return q2.set_freq_word(t['index'], 0)


def env_samples(board, tone):
    """Envelope memory of a tone's generator, in samples."""
    g = board.q2.tone(tone)['generator']
    return g['env_words'] * g.get('samples_per_word', 16)


# ---- analysis
def alias_mhz(f, fs):
    """Where a tone at f appears after sampling at fs (0 .. fs/2), any Nyquist zone."""
    r = f % fs
    return min(r, fs - r)


def tone_in_capture(x, fs_mhz, f_mhz, n_on, pre, at=None, max_delay_ns=2000.0):
    """Coherent detection of a tone in a capture that starts `pre` samples before the tone's
    start time. The capture is demodulated at f_mhz (any zone: f mod fs); the noise is the
    complex standard deviation sigma of the demodulated samples before the start time (where
    the tone cannot be yet); the tone's amplitude A is |mean| over n_on samples (the pulse
    train, cut so that it fits the capture after any onset) at the offset within max_delay_ns of
    the start that maximises it (the onset: path delay through converters, cables and fridge),
    or at sample `at` if given (to measure a tone's
    absence where it was seen). The standard error of A on noise alone is sigma / sqrt(n_on);
    detected = A >= DETECT_SIGMA standard errors. Returns dict(amp, onset_ns, at, sigma,
    stderr, n_sigma, detected)."""
    x = np.asarray(x, dtype=float)
    n = np.arange(len(x))
    y = (x - x.mean()) * np.exp(-2j * np.pi * (f_mhz % fs_mhz) / fs_mhz * n)
    pre = int(pre)
    D = int(round(max_delay_ns * fs_mhz / 1000.0))
    L = int(max(1, min(n_on, len(x) - pre - D)))
    sigma = float(np.std(y[:pre])) if pre >= 16 else float(np.std(y))
    c = np.concatenate([[0], np.cumsum(y)])
    if at is None:
        ks = np.arange(pre, min(pre + D, len(x) - L) + 1)
        a = np.abs(c[ks + L] - c[ks]) / L
        k = int(ks[np.argmax(a)])
    else:
        k = int(at)
    amp = float(abs(c[k + L] - c[k]) / L)
    se = sigma / np.sqrt(L) if sigma > 0 else float('inf')
    ns = amp / se if se > 0 else float('inf')
    return dict(amp=amp, onset_ns=(k - pre) / fs_mhz * 1e3, at=k, sigma=sigma, stderr=float(se),
                n_sigma=float(ns), detected=bool(ns >= DETECT_SIGMA))


def spectrum(x, fs_mhz):
    x = np.asarray(x, dtype=float)
    w = np.hanning(len(x))
    s = np.abs(np.fft.rfft((x - x.mean()) * w)) / (w.sum() / 2)
    f = np.fft.rfftfreq(len(x), 1.0 / fs_mhz)
    return f, s


def peak_near(f, s, f0, tol_mhz):
    m = np.abs(f - f0) <= tol_mhz
    i = np.argmax(np.where(m, s, -1))
    floor = float(np.median(s))
    return float(f[i]), float(s[i]), floor, 20 * np.log10(s[i] / floor) if floor > 0 else float('inf')
