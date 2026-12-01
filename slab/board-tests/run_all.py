#!/usr/bin/env python3
"""Run the board tests in runbook order and write a summary.

  run_all.py --safe --board bare     every test that needs no cabling, on every image it applies to
  run_all.py --board bare            the same plus the loopback tests (asks for cabling as it goes)
  run_all.py --board box --stock-bit PATH [--path fridge]
                                     on a QICK box with cold chips (BF1): box_session start, the tests
                                     that are safe there, with --path fridge the fridge tests, box_session end

--safe runs: t00 on each image; t01, t02, t03, t05 and t10 --no-loopback on r31; t01 on sgb and intclk;
t08 on intclk. t09 (rate override) needs no cabling either but can leave the board needing a power cycle,
so it runs only with --with-rate-override, last. Each test loads its image itself.

--board box never runs intclk, t08 or t09 (other clock plans; a power cycle), t07 (needs a terminator on
the input) or t11 (drives the bias outputs; only with --bias-outputs-free). It runs box_session.py start
first and stops if that does not pass, and always runs box_session.py end at the finish.
--fridge-args passes extra arguments to the fridge tests (e.g. "--fridge-freq 6620 --drive-dbm -70").
Exit code: 0 if every test passed or was skipped, 1 otherwise.
"""
import argparse
import datetime
import json
import os
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

SAFE = [
    ('t00_identify', 'r31', []),
    ('t00_identify', 'sgb', []),
    ('t00_identify', 'intclk', []),
    ('t01_late_flag', 'r31', []),
    ('t02_stale_push', 'r31', []),
    ('t03_lost_push', 'r31', []),
    ('t05_box_presence', 'r31', ['--expect', '{board}']),
    ('t10_readout_timing', 'r31', ['--no-loopback']),
    ('t01_late_flag', 'sgb', []),
    ('t01_late_flag', 'intclk', []),
    ('t08_clock_plan', 'intclk', []),
]
CABLED = [
    ('t04_sgb_vs_v6', 'sgb', []),
    ('t06_output_floor', 'r31', []),
    ('t10_readout_timing', 'r31', []),
    ('t07_noise_floor', 'r31', []),
]
BOX = [
    ('t11_bias', 'r31', []),
]
BOX_SAFE = [
    ('t00_identify', 'r31', []),
    ('t00_identify', 'sgb', []),
    ('t05_box_presence', 'r31', ['--expect', 'box']),
    ('t01_late_flag', 'r31', []),
    ('t02_stale_push', 'r31', []),
    ('t03_lost_push', 'r31', []),
    ('t10_readout_timing', 'r31', ['--no-loopback']),
    ('t01_late_flag', 'sgb', []),
]
FRIDGE = [
    ('t04_sgb_vs_v6', 'sgb', ['--board', 'box', '--path', 'fridge']),
    ('t10_readout_timing', 'r31', ['--board', 'box', '--path', 'fridge']),
    ('t06_output_floor', 'r31', ['--board', 'box', '--path', 'fridge']),
]
LAST = [
    ('t09_rate_override', 'r31', []),
    ('t09_rate_override', 'intclk', []),
]
NAMES = {0: 'PASS', 1: 'FAIL', 2: 'ERROR', 3: 'ABORT', 4: 'SKIP'}


def plan(args):
    if args.board == 'box':
        steps = list(BOX_SAFE)
        if getattr(args, 'path', None) == 'fridge':
            steps += FRIDGE
        if getattr(args, 'bias_outputs_free', False):
            steps += [('t11_bias', 'r31', ['--bias-outputs-free'])]
        return steps
    steps = list(SAFE)
    if not args.safe:
        steps += CABLED
        if args.board == 'box':
            steps += BOX
    if args.with_rate_override:
        steps += LAST
    return steps


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0], epilog=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--safe', action='store_true', help='only tests that need no cabling')
    p.add_argument('--board', choices=['bare', 'box'], required=True)
    p.add_argument('--with-rate-override', action='store_true', help='bare only: also run t09 at the end')
    p.add_argument('--path', choices=['loopback', 'fridge'], default='loopback', help='box: fridge adds t04, t10, t06')
    p.add_argument('--stock-bit', default=None, help='box: the stock .bit the measurement server loads')
    p.add_argument('--fridge-args', default='', help='extra arguments for the fridge tests')
    p.add_argument('--allow-nonzero-bias', action='store_true', help='box: passed to box_session start')
    p.add_argument('--bias-outputs-free', action='store_true', help='box: also run t11 (nothing on the bias outputs)')
    p.add_argument('--only', default=None, help='comma-separated test names to keep')
    p.add_argument('--images-dir', default=None)
    p.add_argument('--out', default=os.path.join(os.getcwd(), 'board-test-results'))
    p.add_argument('--yes', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--fake', default=None, help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    steps = plan(args)
    if args.only:
        keep = set(args.only.split(','))
        steps = [s for s in steps if s[0] in keep]
    summary = []

    def common():
        c = ['--out', args.out]
        if args.yes:
            c += ['--yes']
        if args.dry_run:
            c += ['--dry-run']
        if args.fake:
            c += ['--fake', args.fake]
        return c

    def session(step):
        cmd = [sys.executable, os.path.join(HERE, 'box_session.py'), step, '--stock-bit', args.stock_bit] + common()
        if step == 'start' and args.allow_nonzero_bias:
            cmd += ['--allow-nonzero-bias']
        print('\n##### box_session %s' % step)
        rc = subprocess.call(cmd)
        summary.append({'test': 'box_session', 'image': step, 'args': [], 'status': NAMES.get(rc, 'ERROR(%d)' % rc)})
        return rc

    if args.board == 'box':
        if not args.stock_bit:
            p.error('--board box needs --stock-bit (the stock image, for box_session start and end)')
        if session('start') != 0:
            steps = []
    try:
        for test, image, extra in steps:
            cmd = [sys.executable, os.path.join(HERE, test + '.py'), '--image', image] + common()
            cmd += [x.format(board=args.board) for x in extra]
            if ('--path', 'fridge') == tuple(extra[2:4]) and args.fridge_args:
                cmd += shlex.split(args.fridge_args)
            if args.images_dir:
                cmd += ['--images-dir', args.images_dir]
            print('\n##### %s --image %s %s' % (test, image, ' '.join(extra).format(board=args.board)))
            rc = subprocess.call(cmd)
            summary.append({'test': test, 'image': image, 'args': extra, 'status': NAMES.get(rc, 'ERROR(%d)' % rc)})
    finally:
        if args.board == 'box' and summary and summary[0]['status'] == 'PASS':
            session('end')
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, 'run_all_%s.json' % datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
    with open(path, 'w') as f:
        json.dump({'safe': args.safe, 'board': args.board, 'path': args.path, 'dry_run': args.dry_run,
                   'steps': summary}, f, indent=1)
    print('\n%-22s %-8s %s' % ('test', 'image', 'status'))
    for s in summary:
        print('%-22s %-8s %s' % (s['test'], s['image'], s['status']))
    print('summary: %s' % path)
    return 0 if all(s['status'] in ('PASS', 'SKIP') for s in summary) else 1


if __name__ == '__main__':
    sys.exit(main())
