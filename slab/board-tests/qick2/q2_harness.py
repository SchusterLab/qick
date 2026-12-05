"""Harness for the QICK II configurator images (firmware/qick2; slab/notes/qick2-top.md).

Same frame as ../bt_harness.py (result files, exit codes, --dry-run), for images that have no
tProc: the image is a delivered build directory (``--image DIR`` holding ``q2_<name>.bit``,
``.hwh``, ``<name>.q2.json`` and ``build.json``). Before anything is loaded the sha256 of the
.bit and .hwh are checked against ``build.json``; after loading, the UID (USR_ACCESS, read
through fw_uid_gpio and through the QICK II system registers) and the configuration hash
must match the description, else the test stops (ABORT) before any output is touched.

RF safety (the fridge): every script that drives an output sets the RF Out card's two
attenuators and its filter, and the RF In card's attenuator and filter, explicitly, and
refuses settings outside SAFE below (generator amplitude, total DAC-card attenuation, ADC
attenuation: the RF In chain of the BF1 box is overdriven by its room-temperature amplifiers
at low card attenuation). Outputs are switched off (amplitude 0, cards back to maximum
attenuation) in a ``finally``.
"""
import argparse
import json
import os
import sys
import traceback

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import bt_harness as H  # noqa: E402

Abort, Skip, Result, EXIT_CODES = H.Abort, H.Skip, H.Result, H.EXIT_CODES

# limits for a cold sample on a feedline (override only with --unsafe-limits, which is recorded)
SAFE = dict(max_gain=0.05,          # generator amplitude, fraction of full scale
            min_dac_att_db=30.0,    # att1 + att2 of the RF Out card
            min_adc_att_db=10.0,    # RF In card attenuator
            max_cap_words=4096)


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
            res.note('DRY RUN: QICK II window simulated by qick.qick2.top_fake (numbers are not measurements)')
        else:
            for key in ('bit', 'hwh'):
                got = H.sha256(self.files[key])
                if got != self.info['sha256'][key]:
                    raise Abort('sha256 of %s is %s, build.json says %s' % (self.files[key], got[:16],
                                                                             self.info['sha256'][key][:16]))
                res.firmware[key + '_sha256'] = got
            print('loading %s ...' % self.info['name'])
            self.soc = top.Qick2Soc(self.files['bit'], description=self.files['desc'])
            self.q2 = self.soc.q2
        self.verify()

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
    def set_dac_card(self, channel, att1, att2, filt):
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

    def set_ro_card(self, readout, att, filt):
        """The RF In card of readout `readout` (as set_adc_card for a capture)."""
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

    @staticmethod
    def _filter(chain, filt):
        if filt == 'bypass':
            chain.set_filter_raw(hpf=-1, lpf=-1)
        else:
            fc, bw = filt
            chain.set_filter(fc=fc / 1000.0, bw=bw / 1000.0, ftype='bandpass')

    def safe_off(self):
        """Outputs off: every tone player held (no pulses), cards to maximum attenuation."""
        for t in self.desc['tones']:
            try:
                self.q2.player(t['index']).hold(True)
            except Exception:
                pass
        if self.fake:
            return
        for ch in self.desc['channels']:
            rb = ch['rf_board']
            if rb and rb['card'] == 'rf_out':
                try:
                    self.soc.dac_chains[rb['port']].enable_rf(31.75, 31.75)
                except Exception:
                    pass

    def gain_word(self, frac):
        if not 0 <= frac <= self.limits['max_gain']:
            raise Abort('amplitude %.3f of full scale is above the limit %.3f (cold sample)'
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
    p.add_argument('--unsafe-limits', action='store_true',
                   help='allow amplitudes and attenuations outside the cold-sample limits (recorded in the result)')
    return p


def main(test, doc, add_args, body, argv=None):
    p = parser(test, doc)
    if add_args is not None:
        add_args(p)
    args = p.parse_args(argv)
    args.image_dir = os.path.abspath(args.image)
    args.image = os.path.basename(args.image_dir.rstrip('/'))     # names the result files
    res = Result(test, args, doc)
    print('=== %s on %s%s' % (test, args.image_dir, ' (dry run)' if args.dry_run else ''))
    board = None
    try:
        board = Q2Board(args, res)
        board.limits = dict(SAFE)
        if args.unsafe_limits:
            board.limits.update(max_gain=1.0, min_dac_att_db=0.0, min_adc_att_db=0.0)
            res.note('--unsafe-limits: cold-sample limits off')
        body(board, args, res)
        res.finish()
    except Abort as e:
        res.set_status('ABORT', str(e))
    except Skip as e:
        res.set_status('SKIP', str(e))
    except KeyboardInterrupt:
        res.set_status('ERROR', 'interrupted by the operator')
    except Exception as e:
        res.set_status('ERROR', '%s: %s' % (type(e).__name__, e))
        res.notes.append(traceback.format_exc())
        traceback.print_exc()
    finally:
        if board is not None:
            board.safe_off()
    files = res.save(args.out)
    print('=== %s: %s %s' % (test, res.status, res.reason))
    print('    result: %s' % files['json'])
    return EXIT_CODES[res.status]


# ---- tones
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
    """Where a tone at f appears after sampling at fs (0 .. fs/2)."""
    r = f % fs
    return min(r, fs - r)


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
