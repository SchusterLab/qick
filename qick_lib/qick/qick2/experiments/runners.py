"""Where programs run: ``Simulator`` (the image's emulator and a simulated qubit, no board needed) and ``Board`` (a board server).

A runner is anything with ``run(cfgs, on_round=None)``: a list of descriptions in, for each the arrays of qick.qick2.seq.collect out;
``on_round(k, done, rounds, iq)`` gets the running average. labdev's sessions fit behind it the same way."""
import base64
import glob
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zlib

import numpy as np

from .core import ProgramError

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..'))
CACHE = os.path.join(os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'qick2-images')


class RunError(RuntimeError):
    """The board or the simulator refused or failed; the message is its reason."""


def image_dir(image, programs=False):
    """The folder of an image: a delivered one, or the name of a setup in firmware/qick2/setups, generated once (programs: also built, for the simulator)."""
    if os.path.isdir(image):
        return image
    src = os.path.join(REPO, 'firmware', 'qick2', 'setups', image + '.toml')
    if not os.path.exists(src):
        have = sorted(os.path.basename(f)[:-5] for f in glob.glob(os.path.join(os.path.dirname(src), '*.toml')))
        raise ProgramError('no image %r: give its folder, or one of %s' % (image, ', '.join(have)))
    sys.path.insert(0, os.path.join(REPO, 'firmware', 'qick2'))
    try:
        from q2cfg import deliver, gen, schema
        h = hashlib.sha256()
        for f in [src] + sorted(glob.glob(os.path.join(REPO, 'slab', 'board-tests', 'qick2', 'sw', '*'))) + sorted(glob.glob(os.path.join(REPO, 'firmware', 'qick2', 'q2cfg', '*.py'))):
            if os.path.isfile(f):
                h.update(open(f, 'rb').read())
        d = os.path.join(CACHE, '%s-%s%s' % (image, h.hexdigest()[:12], '-sim' if programs else ''))
        if not os.path.isdir(d):
            os.makedirs(CACHE, exist_ok=True)
            tmp = tempfile.mkdtemp(dir=CACHE)
            gen.generate(schema.normalize(schema.load(src))[0], tmp, uid=1)
            if programs:
                desc = json.load(open(glob.glob(tmp + '/*.q2.json')[0]))
                for p, extra in deliver.programs(desc, tmp):
                    deliver.build_program(desc, tmp, p, extra)
            try:
                os.rename(tmp, d)
            except OSError:                                                      # another process was first
                shutil.rmtree(tmp)
        return d
    finally:
        sys.path.pop(0)


def image_desc(image):
    f = glob.glob(os.path.join(image_dir(image), '*.q2.json'))
    if len(f) != 1:
        raise ProgramError('%s holds no image description (.q2.json)' % image)
    return json.load(open(f[0]))


def player_cfg(desc):
    from .. import top
    return top.Qick2Core(None, desc).player_cfg


def pack(cfg):
    return base64.b64encode(zlib.compress(json.dumps(cfg, separators=(',', ':')).encode(), 9)).decode()


class Simulator:
    """Every pulse is played by the image's emulator and compared with the program; one simulated qubit (``qubit``: f_q, f_r, pi_amp, sigma_us, t1, t2,
    alpha, chi, kappa, noise) answers the readout. Other lines are checked pulse by pulse, but nothing physical answers them."""

    def __init__(self, image, qubit=None):
        self.image, self.qubit, self.log = image, dict(qubit or {}), ''

    def run(self, cfgs, on_round=None):
        tmp = tempfile.mkdtemp(prefix='q2sim-')
        try:
            f = os.path.join(tmp, 'cfg.json')
            with open(f, 'w') as h:
                json.dump(cfgs, h)
            env = dict(os.environ, PYTHONPATH=os.path.join(REPO, 'qick_lib'), OPENBLAS_NUM_THREADS='1')
            cmd = [sys.executable, os.path.join(REPO, 'slab', 'board-tests', 'qick2', 'q2seq.py'), '--image', image_dir(self.image, programs=True), '--dry-run',
                   '--out', tmp, '--cfg', f, '--fake', json.dumps(self.qubit)]
            err = open(os.path.join(tmp, 'err'), 'w+')
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, env=env)
            out = []
            for line in p.stdout:
                out.append(line)
                if on_round and line.startswith('SEQ round '):
                    d = json.loads(line[10:])
                    on_round(d['k'], d['done'], d['rounds'], np.array(d['i']) + 1j * np.array(d['q']))
            p.wait()
            err.seek(0)
            self.log, e = ''.join(out), err.read().strip()
            err.close()
            if p.returncode:
                raise RunError('the simulator: %s' % (e.splitlines()[-1] if e else 'failed'))
            return [dict(np.load(os.path.join(tmp, 'seq_%d.npz' % k))) for k in range(len(cfgs))]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Board:
    """A board whose board server holds the image (qick.boardserver). Averaging rounds are separate runs, so that the average can be watched."""

    def __init__(self, client, image=None):
        self.client, self.image = client, image

    def run(self, cfgs, on_round=None):
        return [self._one(k, c, on_round) for k, c in enumerate(cfgs)]

    def _one(self, k, cfg, on_round):
        n, got = int(cfg.get('rounds') or 1), []
        for r in range(n):
            d = self.client.run('qexp', ['--cfg-z', pack(dict(cfg, rounds=1))], image=self.image)
            f = [v for name, v in d['files'].items() if os.path.basename(name) == 'out.npz']
            if d.get('returncode') or not f:
                e = d.get('stderr') or ''
                raise RunError('the board: %s' % (e.strip().splitlines()[-1] if e.strip() else 'the run failed (%s)' % d.get('returncode')))
            got.append(dict(np.load(io.BytesIO(f[0]))))
            if on_round:
                on_round(k, r + 1, n, np.mean([x['i'] + 1j * x['q'] for x in got], axis=0))
        out = dict(got[0])
        for a in out:
            if a.startswith('shots_') and a != 'shots_correction' or a in ('si', 'sq'):
                out[a] = np.concatenate([x[a] for x in got])
            elif a in ('i', 'q', 'reads_i', 'reads_q', 'reset_i', 'reset_q'):
                out[a] = np.mean([x[a] for x in got], axis=0)
        if n > 1:
            out.update(round_i=np.array([x['i'] for x in got]), round_q=np.array([x['q'] for x in got]))
        return out
