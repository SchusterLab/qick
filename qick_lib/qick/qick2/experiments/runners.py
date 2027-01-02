"""Where programs run: ``Simulator`` (the image's emulator and a simulated qubit, no board needed) and ``Board`` (a board server).

A runner is anything with ``run(cfgs, on_round=None)``: a list of descriptions in, for each the arrays of qick.qick2.seq.collect out;
``on_round(k, done, rounds, iq)`` gets the running average. labdev's sessions fit behind it the same way."""
import base64
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import numpy as np

from .core import ProgramError

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..'))
CACHE = os.path.join(os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'qick2-images')


class RunError(RuntimeError):
    """The board or the simulator refused or failed; the message is its reason."""


def image_dir(image, programs=False):
    """The folder of an image: a delivered one, or the name of a setup in firmware/qick2/setups or configs, generated once (programs: also built, for the simulator)."""
    if os.path.isdir(image):
        return image
    made = {os.path.basename(f)[:-5]: f for d in ('configs', 'setups') for f in glob.glob(os.path.join(REPO, 'firmware', 'qick2', d, '*.toml'))}
    src = made.get(image)
    if not src:
        have = sorted(made)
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


class Labdev:
    """A board through labdev, the lab's measurement system: every run waits its turn in the setup's queue, respects reservations and is kept there with its
    program and data. Needs only a labdev token, in the environment (LABDEV_TOKEN) or in ~/.config/labdev/NAME.env (agent=NAME, or the only one there).

        setup.runner = Labdev('bf5', image='bf5-trig', session='my-session')

    target: the qubit as labdev's configuration of the setup calls it ('q1'): its stored instrument values (an LO's frequency) are set by every job, with ours on top.
    The last run's address is in ``last`` (a page with its data). ``start()`` reserves the setup, sets ``instruments`` {name: {setting: value}} and loads the image; every job carries them too;
    ``finish()`` loads ``home``, the image everybody else uses, sets ``home_instruments`` and ends the reservation."""
    URL = 'https://labdev.circuitqed.com'

    def __init__(self, setup, image=None, session=None, notebook=None, tags=('qick2',), agent=None, timeout=900, dac_att=None, adc_att=None, home=None,
                 instruments=None, home_instruments=None, target=None):
        self.setup, self.image, self.session, self.notebook, self.tags, self.timeout, self.last, self.jobs, self.title = setup, image, session, notebook, list(tags), timeout, None, [], None
        self.cards = [x for k, v in (('--dac-att', dac_att), ('--adc-att', adc_att)) if v is not None for x in [k] + [str(y) for y in (v if isinstance(v, (list, tuple)) else [v])]]
        self.home, self.target, self.instruments, self.home_instruments = home, target, dict(instruments or {}), dict(home_instruments or {})
        self._env = self._find(agent)

    @staticmethod
    def _find(agent):
        agent = agent or os.environ.get('LABDEV_AGENT')
        env = {k: os.environ.get(k) for k in ('LABDEV_TOKEN', 'LABDEV_URL')}
        if env['LABDEV_TOKEN'] and not agent:
            return env
        have = {}
        for f in sorted(glob.glob(os.path.expanduser('~/.config/labdev/*.env'))):
            d = dict(x.strip().split('=', 1) for x in open(f) if '=' in x and not x.lstrip().startswith('#'))
            if d.get('LABDEV_TOKEN'):
                have[os.path.basename(f)[:-4]] = {k: v.strip('"\'') for k, v in d.items()}
        if agent in have or not agent and len(have) == 1:
            return have[agent or next(iter(have))]
        raise RunError('no labdev token%s: ask for one and keep it in ~/.config/labdev/NAME.env%s' % (' of %s' % agent if agent else '', '; here are %s, say which with agent=' % ', '.join(have) if have else ''))

    def _ask(self, path, body=None, timeout=120, late=0.0, again=None):
        """late: how many seconds it may take until what is asked for exists. again: it can be asked twice without harm, so an interruption of labdev
        of up to two minutes is waited out."""
        end, again = time.time() + late, body is None if again is None else again
        give_up = time.time() + 120
        q = urllib.request.Request((self._env.get('LABDEV_URL') or self.URL).rstrip('/') + path, data=None if body is None else json.dumps(body).encode(),
                                   headers={'Authorization': 'Bearer ' + self._env['LABDEV_TOKEN'], 'Content-Type': 'application/json', 'User-Agent': 'labdev-client'})
        while True:
            try:
                with urllib.request.urlopen(q, timeout=timeout) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code == 404 and time.time() < end:
                    time.sleep(0.5)
                    continue
                t = e.read().decode(errors='replace')
                if e.code in (502, 503, 504, 520, 522, 524) and again and time.time() < give_up:
                    time.sleep(2)
                    continue
                try:
                    t = json.loads(t)['detail']
                    t = t.get('message', t) if isinstance(t, dict) else t
                except (ValueError, KeyError, TypeError):
                    pass
                raise RunError('labdev: %s' % (t or e)) from None
            except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
                if again and time.time() < give_up:
                    time.sleep(2)
                    continue
                raise RunError('labdev cannot be reached: %s' % getattr(e, 'reason', e)) from None

    def _py(self, fn, *a, **k):
        return json.loads(self._ask('/api/py', dict(fn=fn, args=list(a), kwargs=k, files={}), timeout=400, again=fn in ('wait', 'cancel')))

    def submit(self, _job, about=None, **params):
        """One labdev job of its own library (not an experiment of ours), at the version the setup runs: its number. about: what it is for, which labdev asks of every job (120 characters)."""
        about = ' '.join(str(about or params.get('title') or _job).split())
        more = {}
        if self.instruments and params.get('image') != self.home:                # a job sets the configuration's values for its target: ours go with it, or it would undo start()
            more['values'] = {self.target or '-': {'bias.%s.%s' % (i, k): v for i, x in self.instruments.items() for k, v in x.items()}}
        if self.target:
            more['target'] = self.target
        return self._py('submit', self.setup, _job, params, description=about if len(about) <= 120 else about[:117] + '...', **({'session': self.session} if self.session else {}), **more)

    def wait(self, job, look=None):
        """The job's row once it is done; its error is raised. look(k, done, rounds, iq) gets the running averages, where the board's server sends them.
        Stopping here (Ctrl-C, or the notebook's stop button) cancels the job."""
        try:
            seen, told = -1, {}
            while look is not None:
                d = json.loads(self._ask('/api/jobs/%s/live?after=%d&wait=10' % (job, seen), timeout=60))
                for n, s in enumerate(d.get('streams') or []):
                    done, rounds = map(int, re.search(r'(\d+)/(\d+)', s.get('note') or '0/1').groups())
                    k = int((s.get('meta') or {}).get('k', n))
                    if told.get(k) != done and done and {'I', 'Q'} <= set(s.get('y') or {}):
                        told[k] = done
                        look(k, done, rounds, np.array(s['y']['I'], float) + 1j * np.array(s['y']['Q'], float))
                if d.get('status') not in ('queued', 'running'):
                    break
                seen = d.get('version', seen)
            while True:
                r = self._py('wait', [job], timeout=60)[0]
                if r['status'] not in ('queued', 'running'):
                    break
        except KeyboardInterrupt:
            self._py('cancel', job)
            print('labdev job %s is cancelled. What it had finished is kept: find its run on the setup\'s page, then experiment.collect(\'RUN\')' % job)
            raise
        self.jobs.append(r.get('code') or job)
        if r['status'] != 'done':
            raise RunError('labdev job %s %s: %s' % (r.get('code') or job, r['status'], r.get('error') or r.get('summary') or 'no reason given'))
        return r

    def load(self, image):
        """Load an image of the board's store: 'bf5-trig' for QICK II, another name to go back."""
        r = self.wait(self.submit('qmeas.boardjobs:board_mode', about='Load the image %s' % image + (' again, after QICK II work' if image == self.home else ' for QICK II programs'), to='qick', image=image))
        return r.get('summary')

    def _cli(self, *words):
        """One of labdev's commands, as on the command line: its output."""
        out, rc = [], None
        for line in self._ask('/api/cli', dict(argv=list(words)), timeout=300).decode().splitlines():
            if line.strip():
                d = json.loads(line)
                out.append(d.get('o') or d.get('e') or '')
                rc = d.get('rc', rc)
        out = ''.join(out).strip()
        if rc:
            raise RunError('labdev %s: %s' % (words[0], out or 'failed'))
        return out

    def _set(self, which):
        for name, k in which.items():
            self._cli('inst', self.setup, name, *['%s=%s' % x for x in k.items()])

    def start(self, hours=2.0, note=''):
        print(self._cli('reserve', self.setup, '--until', '%dm' % round(hours * 60), '--note', note or 'QICK II').splitlines()[0])
        self._set(self.instruments)
        if self.image:
            print(self.load(self.image))

    def finish(self):
        if self.home:
            print(self.load(self.home))
        self._set(self.home_instruments)
        print(self._cli('release', self.setup).splitlines()[0])

    def run(self, cfgs, on_round=None):
        z = pack(cfgs)
        r = self.wait(self.submit('qmeas.boardjobs:board_run', title=self.title or 'QICK II program', entry='q2seq', args=['--cfg', 'z:' + z] + self.cards, timeout_s=self.timeout, **({'image': self.image} if self.image else {})), on_round)
        code = r.get('code') or r['id']
        out = self.fetch(code, len(cfgs))
        if self.tags:
            self._ask('/api/runs/%s/tags' % code, dict(add=self.tags, remove=[]), again=True)
        if None in [o if o is None else 1 for o in out]:
            raise RunError('run %s has no result %d: see %s' % (code, [o is None for o in out].index(True), self.last))
        return out

    def sent(self, code):
        """The programs a run was asked to play, as they were sent; None if it was another kind of run."""
        args = (self._ask_json('/api/runs/%s' % str(code).rstrip('/').rsplit('/', 1)[-1]).get('cfg') or {}).get('args') or []
        x = next((b[2:] for a, b in zip(args, args[1:]) if a == '--cfg' and b.startswith('z:')), None)
        x = x and json.loads(zlib.decompress(base64.b64decode(x)))
        return x if isinstance(x, list) or not x else [x]

    def _ask_json(self, path):
        return json.loads(self._ask(path, again=True))

    def fetch(self, code, n):
        """The results of a run that labdev keeps, one per program; None for those it did not get to (a job that was cancelled)."""
        code = str(code).rstrip('/').rsplit('/', 1)[-1]
        self.last = '%s/run/%s' % ((self._env.get('LABDEV_URL') or self.URL).rstrip('/'), code)
        a = json.loads(self._ask('/api/runs/%s/data?max_points=100000000' % code, timeout=300, late=90))['arrays']
        out = []
        for k in range(n):
            v = a.get('file__seq_%d.npz' % k)
            if v is None:
                out.append(None)
                continue
            v = v.get('values', v.get('data')) if isinstance(v, dict) else v
            out.append(dict(np.load(io.BytesIO(bytes(v)))))
        return out
