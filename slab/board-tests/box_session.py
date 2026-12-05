#!/usr/bin/env python3
"""Start and end a board-test session on a QICK box (README, "First session on a QICK box with cold chips").

  box_session.py start     with the measurement server stopped and the stock image still loaded: read and
                           save the box state, refuse nonzero bias setpoints, then make the box safe for
                           image loads
  box_session.py end       load the stock image again and put back every readable setting recorded by
                           start; then the measurement side restarts its engine

The stock bitfile and the server's systemd unit come from the site file (--site, README "Site file");
--stock-bit overrides the bitfile.

start (nothing is loaded; the running stock image is attached with download=False):
  1. Refuses if the measurement server's unit is active (systemctl is-active, read only), if another
     process that uses qick or a Jupyter kernel is running (--others-ok to override after checking it is
     idle), or if PYNQ says another bitstream is loaded. A Pyro name server is not counted: it is shared
     with other cryostats, and nothing here touches it.
  2. Reads every card (ID, expander pins), every RF filter's registers, the eight bias DAC setpoints
     (read only) and the RF-ADC attenuators. Attenuators cannot be read.
  3. If any bias setpoint is nonzero, stops (no record) unless --allow-nonzero-bias: every image load
     disconnects the bias outputs (the lab images' gate leaves the switch enable undriven; its pull-down
     opens the switch and the output falls to 0 V through about 100 ohm), and the stock library's
     constructor writes 0 V to every output when the server starts again.
  4. Safe for loads (unless --no-safe-before-load): every RF In amplifier off, every RF Out attenuator
     to 31.75 dB. Bias outputs and the bias switch are never touched.
  5. Writes box_start_<time>.json (the record the tests need) and session_start_stock_<time>.json.

end:
  1. Loads the stock image with plain QickSoc (not RFQickSoc216V1: no card or bias writes), unless --no-load.
  2. Restores filters, RF Out rail and RF In amplifier pins and RF-ADC attenuators to the start record,
     RF-ADC attenuators to 27 dB first and amplifiers last. Attenuators stay at 31.75 dB unless
     --restore-att FILE gives values ({"dac": {"<slot> <chain>": [a1, a2]}, "adc": {"<slot> <chain>": a}}).
  3. Reports bias setpoints against the start record (never written).
"""
import argparse
import datetime
import json
import os
import sys
import traceback

import bt_harness as H
import bt_box as B


END_REMINDER = 'The measurement side must restart its engine and re-apply attenuators and filters itself.'
NAME_SERVER = ('pyro4-ns', 'pyro5-ns', 'pyro4.naming', 'pyro5.nameserver', 'pyro4.naming_check', 'nameserver')


def is_name_server(cmd):
    low = cmd.lower()
    return any(k in low for k in NAME_SERVER)


def other_qick_processes(dry_flags=None):
    if dry_flags is not None:
        procs = [(4241, 'python3 -m Pyro4.naming -n 0.0.0.0 (fake, shared name server)')]
        if 'others' in dry_flags:
            procs.append((4242, 'python3 -m qick.pyro (fake)'))
        return [p for p in procs if not is_name_server(p[1])]
    me = {os.getpid(), os.getppid()}
    out = []
    for pid in os.listdir('/proc'):
        if not pid.isdigit() or int(pid) in me:
            continue
        try:
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                cmd = f.read().replace(b'\0', b' ').decode(errors='replace').strip()
        except OSError:
            continue
        low = cmd.lower()
        if is_name_server(cmd):
            continue                      # shared with other cryostats: never counted, never touched
        if any(k in low for k in ('pyro', 'qick', 'ipykernel')) and not any(
                k in low for k in ('box_session', 'run_all', 'board-tests/t')):
            out.append((int(pid), cmd[:200]))
    return out


def server_active(args, site):
    """True if the measurement server's systemd unit is active (read only: systemctl is-active)."""
    unit = site['server_unit']
    if args.dry_run:
        return 'server' in set(args.fake.split('+'))
    import subprocess
    try:
        r = subprocess.run(['systemctl', 'is-active', unit], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() == 'active'


def loaded_bitfile():
    try:
        from pynq import PL
        return PL.bitfile_name
    except Exception:
        return None


_SOCS = []


def attach(args, download):
    """The stock image as a plain QickSoc (download=True loads it)."""
    if args.dry_run:
        import bt_fake
        soc = bt_fake.FakeStockSoc(args.out, args.fake)
        if download:
            soc.fake_load()
        _SOCS.append(soc)
        return soc
    from qick import QickSoc
    return QickSoc(bitfile=args.stock_bit, download=download)


def readout_adcs(soc):
    return sorted(set(r['adc'] for r in soc['readouts']))


def print_state(st):
    for side in ('dac', 'adc'):
        for slot in range(4):
            c = st['cards'][side][str(slot)]
            line = '  %s slot %d: %-22s expander outputs 0b%s' % (side.upper(), slot, c['kind'], format(c['outputs'], '04b'))
            print(line)
    for k, f in sorted(st['filters'].items()):
        print('  filter %-8s product %s  hpf %s lpf %s' % (k, f['product_id'], f['hpf'], f['lpf']))
    if st['bias_V'] is not None:
        print('  bias setpoints (V): ' + ', '.join('%.6f' % v for v in st['bias_V']))
    print('  RF-ADC attenuators (dB): %s' % st['dsa'])


def start(args, res):
    flags = set(args.fake.split('+')) if args.dry_run else None
    active = server_active(args, args.site_cfg)
    res.measure('measurement server unit active', active)
    if active:
        raise H.Abort('the measurement server is running: sudo systemctl stop %s (this script never stops or '
                      'starts it, and never touches the name server)' % args.site_cfg['server_unit'])
    others = other_qick_processes(flags)
    res.measure('other processes using qick / Pyro / Jupyter kernels', others)
    if others and not args.others_ok:
        raise H.Abort('other processes may be using the board: %s. Stop the measurement server (and close '
                      'notebooks holding a QickSoc), or give --others-ok after checking they are idle.' % others)
    if not args.dry_run:
        if not os.path.exists(args.stock_bit):
            raise H.Abort('no stock bitfile at %s' % args.stock_bit)
        res.firmware['stock_bit_sha256'] = H.sha256(args.stock_bit)
        hwh = os.path.splitext(args.stock_bit)[0] + '.hwh'
        res.firmware['stock_hwh_sha256'] = H.sha256(hwh) if os.path.exists(hwh) else None
        lb = loaded_bitfile()
        res.firmware['pynq_loaded_bitfile'] = lb
        if lb and os.path.basename(lb) != os.path.basename(args.stock_bit) and not args.force_attach:
            raise H.Abort('PYNQ says %s is loaded, not %s: start must run on the stock image the measurement '
                          'used (restart the server once, stop it, then run start)' % (lb, args.stock_bit))
    res.firmware['stock_bit'] = os.path.basename(args.stock_bit)
    soc = attach(args, download=False)
    for name in ('rfb_gate_gpio', 'fw_uid_gpio'):
        if hasattr(soc, name):
            raise H.Abort('%s has %s: that is a lab image, not the stock image' % (args.stock_bit, name))
    io = B.BoxIO(soc, log=[])
    adcs = readout_adcs(soc)
    before = B.read_state(io, adcs)
    print('box state found:')
    print_state(before)
    res.measure('before', before)
    nz = B.nonzero_biases(before)
    res.measure('nonzero bias setpoints', nz)
    if nz and not args.allow_nonzero_bias:
        raise H.Abort('bias outputs %s have nonzero setpoints. Every image load disconnects them, and the '
                      'stock server writes 0 V to all of them when it starts again. Set them to 0 V from the '
                      'measurement first, or give --allow-nonzero-bias if the chips may lose them.'
                      % ', '.join('%d (%.4f V)' % (i, v) for i, v in nz))
    bad = [k for k, f in before['filters'].items() if not f['valid']]
    res.check('every RF filter answers (product ID 0x8818)', not bad, bad or 'all', 'all', required=False)
    actions = []
    if args.safe_before_load:
        actions = B.safe_before_load(io, before, res)
    after = B.read_state(io, adcs)
    res.measure('after safe-before-load', after)
    res.check('bias setpoints untouched', after['bias_V'] == before['bias_V'], after['bias_V'], before['bias_V'])
    if args.safe_before_load:
        amps_on = [s for s in range(4) if B.card_kind(after, 'adc', s) == 'RF In'
                   and after['cards']['adc'][str(s)]['outputs'] & 0b11]
        res.check('every RF In amplifier off before the first load', not amps_on, amps_on or 'all off', 'all off')
    res.check('no write to the bias DACs or the bias switch', True, 'none (this script has no bias write)',
              'none', required=False)
    rec = {'status': 'OK', 'created': datetime.datetime.now().isoformat(timespec='seconds'),
           'stock_bit': args.stock_bit, 'stock_sha256': res.firmware.get('stock_bit_sha256'),
           'allow_nonzero_bias': bool(args.allow_nonzero_bias), 'safe_before_load': actions,
           'adcs': adcs, 'before': before, 'after_safe': after, 'log': io.log}
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, 'box_start_%s.json' % datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
    with open(path, 'w') as f:
        json.dump(H._jsonable(rec), f, indent=1)
    res.measure('start record', os.path.basename(path))
    print('\nstart record: %s' % path)
    print('Next: the lab-image tests (README). At the end: box_session.py end')


def end(args, res):
    rec, path = B.load_start(args)
    if rec is None:
        raise H.Abort('no box_start record in %s' % args.out)
    res.measure('start record', os.path.basename(path))
    flags = set(args.fake.split('+')) if args.dry_run else None
    others = other_qick_processes(flags)
    if others and not args.others_ok:
        raise H.Abort('other processes may be using the board: %s' % others)
    if not args.dry_run and rec.get('stock_sha256') and H.sha256(args.stock_bit) != rec['stock_sha256']:
        raise H.Abort('%s is not the bitfile recorded at start (sha256 differs)' % args.stock_bit)
    if args.no_load and not args.dry_run:
        lb = loaded_bitfile()
        if lb and os.path.basename(lb) != os.path.basename(args.stock_bit):
            raise H.Abort('--no-load, but PYNQ says %s is loaded: load the stock image (drop --no-load)' % lb)
    print('%s the stock image ...' % ('attaching to' if args.no_load else 'loading'))
    soc = attach(args, download=not args.no_load)
    io = B.BoxIO(soc, log=[])
    adcs = rec['adcs']
    found = B.read_state(io, adcs)
    res.measure('found', found)
    now, diffs = B.restore_readable(io, rec['before'], adcs, res, label='restored to the start record')
    if args.restore_att:
        with open(args.restore_att) as f:
            att = json.load(f)
        for key, (a1, a2) in att.get('dac', {}).items():
            slot, ch = [int(x) for x in key.split()]
            io.set_att('dac', slot, ch, 0, a1)
            io.set_att('dac', slot, ch, 1, a2)
        for key, a in att.get('adc', {}).items():
            slot, ch = [int(x) for x in key.split()]
            io.set_att('adc', slot, ch, 0, a)
        res.note('attenuators written from %s' % args.restore_att)
    else:
        res.note('attenuators cannot be read: the RF Out attenuators are at 31.75 dB and the RF In attenuators '
                 'of the tested readouts at 31.75 dB; the measurement must set them again')
    bias = [io.read_bias(i) for i in range(8)]
    res.check('bias setpoints as at start (never written by the tests)', bias == rec['before']['bias_V'], bias,
              rec['before']['bias_V'])
    res.measure('after restore', now)
    res.measure('transactions', io.log)
    print('box state now:')
    print_state(now)



def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0], epilog=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('step', choices=['start', 'end'])
    p.add_argument('--stock-bit', default=None, help='the stock .bit the measurement server loads (its .hwh '
                                                    'beside it; default: stock_bit of the site file)')
    p.add_argument('--site', default=None, help='site file (default: $BOARD_TEST_SITE, else site.json beside '
                                                'the scripts)')
    p.add_argument('--out', default=os.environ.get('BOARD_TEST_OUT', os.path.join(os.getcwd(), 'board-test-results')))
    p.add_argument('--box-start', default=None, help='end: the start record (default: newest in --out)')
    p.add_argument('--allow-nonzero-bias', action='store_true')
    p.add_argument('--no-safe-before-load', dest='safe_before_load', action='store_false')
    p.add_argument('--others-ok', action='store_true')
    p.add_argument('--force-attach', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--no-load', action='store_true', help='end: do not load the stock image (it is still loaded)')
    p.add_argument('--restore-att', default=None)
    p.add_argument('--yes', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--fake', default='box', help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    args.image = 'stock'
    res = H.Result('session_' + args.step, args, __doc__)
    print('=== box_session %s%s' % (args.step, ' (dry run)' if args.dry_run else ''))
    try:
        H.require_lab_library()
        res.versions = H.versions()
        args.site_cfg = B.load_site(args, need=('stock_bit', 'server_unit'))
        res.firmware['site_file'] = os.path.basename(args.site_cfg['_path'])
        if args.stock_bit is None:
            args.stock_bit = args.site_cfg['stock_bit']
        (start if args.step == 'start' else end)(args, res)
    except H.Abort as e:
        res.set_status('ABORT', str(e))
    except KeyboardInterrupt:
        res.set_status('ERROR', 'interrupted by the operator')
    except Exception as e:
        res.set_status('ERROR', '%s: %s' % (type(e).__name__, e))
        res.notes.append(traceback.format_exc())
        traceback.print_exc()
    if res.status is None:
        res.finish()
    for soc in _SOCS:
        soc.fake_save_box()
    files = res.save(args.out)
    print('=== box_session %s: %s %s' % (args.step, res.status, res.reason))
    print('    result: %s' % files['json'])
    if args.step == 'end':
        unit = getattr(args, 'site_cfg', {}).get('server_unit', 'the measurement server unit')
        print('\nThis script does not start the server: sudo systemctl start %s' % unit)
        print(END_REMINDER)
    return H.EXIT_CODES[res.status]


if __name__ == '__main__':
    sys.exit(main())
