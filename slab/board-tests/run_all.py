#!/usr/bin/env python3
"""Run the board tests in runbook order and write a summary.

  run_all.py --safe --board bare     every test that needs no cabling, on every image it applies to
  run_all.py --board bare            the same plus the loopback tests (asks for cabling as it goes)

--safe runs: t00 on each image; t01, t02, t03, t05 and t10 --no-loopback on r31; t01 on sgb and intclk;
t08 on intclk. t09 (rate override) needs no cabling either but can leave the board needing a power cycle,
so it runs only with --with-rate-override, last. Each test loads its image itself.
Exit code: 0 if every test passed or was skipped, 1 otherwise.
"""
import argparse
import datetime
import json
import os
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
LAST = [
    ('t09_rate_override', 'r31', []),
    ('t09_rate_override', 'intclk', []),
]
NAMES = {0: 'PASS', 1: 'FAIL', 2: 'ERROR', 3: 'ABORT', 4: 'SKIP'}


def plan(args):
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
    p.add_argument('--with-rate-override', action='store_true', help='also run t09 at the end')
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
    for test, image, extra in steps:
        cmd = [sys.executable, os.path.join(HERE, test + '.py'), '--image', image, '--out', args.out]
        cmd += [x.format(board=args.board) for x in extra]
        if args.images_dir:
            cmd += ['--images-dir', args.images_dir]
        if args.yes:
            cmd += ['--yes']
        if args.dry_run:
            cmd += ['--dry-run']
        if args.fake:
            cmd += ['--fake', args.fake]
        print('\n##### %s --image %s %s' % (test, image, ' '.join(extra).format(board=args.board)))
        rc = subprocess.call(cmd)
        summary.append({'test': test, 'image': image, 'args': extra, 'status': NAMES.get(rc, 'ERROR(%d)' % rc)})
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, 'run_all_%s.json' % datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
    with open(path, 'w') as f:
        json.dump({'safe': args.safe, 'board': args.board, 'dry_run': args.dry_run, 'steps': summary}, f, indent=1)
    print('\n%-22s %-8s %s' % ('test', 'image', 'status'))
    for s in summary:
        print('%-22s %-8s %s' % (s['test'], s['image'], s['status']))
    print('summary: %s' % path)
    return 0 if all(s['status'] in ('PASS', 'SKIP') for s in summary) else 1


if __name__ == '__main__':
    sys.exit(main())
