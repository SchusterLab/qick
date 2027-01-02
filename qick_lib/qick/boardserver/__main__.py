"""Command line of the QICK board server.

    python -m qick.boardserver --token-file F --image-dir D --port P [--load NAME | --attach NAME]
    python -m qick.boardserver --fake --token-file F --image-dir D --port P
    ... --name BF1 --riscq-bits ~/riscq-bits [--riscq-python PY] [--ns-host H]   (riscq mode, lab change)
    python -m qick.boardserver import-image --image-dir D --name NAME --bit X.bit [--hwh X.hwh]
        [--kind tproc|qick2|riscq|other] [--bundle B.tar.gz] [--entries E.json]
    python -m qick.boardserver new-token FILE [--role run|read]

The token is only ever read from a file (never a command-line argument or an
environment variable) and is never logged.
"""
import argparse
import json
import logging
import os
import secrets
import signal
import stat
import sys
import threading

from . import protocol as P

log = logging.getLogger('qick.boardserver')


def missing_board_environment(env=None):
    """What a start on a board lacks in its environment: text for the log, or None. Seen on a board: without
    /etc/environment and /etc/profile.d/*.sh sourced the server starts, and every load fails with 'No Devices Found'."""
    env = os.environ if env is None else env
    why = {'XILINX_XRT': 'image loads will fail with "No Devices Found"',
           'BOARD': 'QickSoc cannot tell which board this is'}
    lack = [v for v in ('XILINX_XRT', 'BOARD') if not env.get(v)]
    if not lack:
        return None
    return ('NOT SET in the environment: %s. Start the server from a shell or unit that sources /etc/environment and '
            '/etc/profile.d/*.sh (slab/board/qick-boardserver.sh does)' % '; '.join('%s (%s)' % (v, why[v]) for v in lack))


def _serve(argv):
    ap = argparse.ArgumentParser(prog='python -m qick.boardserver', description='QICK board server')
    ap.add_argument('--config', help='JSON file with any of the settings below (command line wins)')
    ap.add_argument('--host', default=None, help='address to listen on (default 0.0.0.0)')
    ap.add_argument('--port', type=int, default=None, help='TCP port (default 8788; 0 picks a free one)')
    ap.add_argument('--token-file', default=None, help='file holding the token(s); required unless --insecure-fake')
    ap.add_argument('--image-dir', default=None, help='image store directory (created if missing)')
    ap.add_argument('--lock-file', default=None, help='board ownership lock (default /tmp/qick-boardserver.lock)')
    ap.add_argument('--max-queue-mb', type=float, default=None, help='bound on chunk memory held (default 256)')
    ap.add_argument('--allow-job-image-load', action='store_true', default=None,
                    help='let a job naming another image load it (default: refuse with image_mismatch)')
    ap.add_argument('--load', metavar='IMAGE', help='load this store image at start (programs the FPGA)')
    ap.add_argument('--attach', metavar='IMAGE',
                    help='use what the FPGA already runs, assuming it is this store image (no download)')
    ap.add_argument('--soc-kwargs', default=None, help='JSON object of extra QickSoc arguments (real backend)')
    ap.add_argument('--soc-class', default=None, choices=['auto', 'QickSoc', 'RFQickSoc216V1'],
                    help='soc class for the real backend (default auto: RFQickSoc216V1 when the .hwh has the '
                         'rfb_control block)')
    ap.add_argument('--dac-avtt', type=float, default=None, metavar='VOLTS',
                    help='pin DAC_AVTT: never load an image that needs another rail (e.g. 2.5 where the external '
                         'chain is calibrated at 2.5 V)')
    ap.add_argument('--keep-dac-avtt', action='store_true',
                    help='with --dac-avtt: load an image that asks for a higher rail, but leave the rail where it is')
    ap.add_argument('--allow-avtt-at-start', action='store_true',
                    help='let --load change DAC_AVTT (default: refused like a load_image without allow_avtt)')
    ap.add_argument('--no-rf-safe-on-load', action='store_true',
                    help='do NOT switch readout amplifiers off before a load and apply the RF safe state after it')
    ap.add_argument('--name', default=None, help='this board\'s name (name-server entry; RISC-Q default riscq.NAME)')
    ap.add_argument('--riscq-bits', default=None, metavar='DIR',
                    help='enable riscq mode: load_image(kind="riscq", bundle=B) runs RISC-Q\'s board server on '
                         'bundle DIR/B (off by default; more settings under "riscq" in --config)')
    ap.add_argument('--riscq-python', default=None, help='interpreter for RISC-Q\'s server (default: this one)')
    ap.add_argument('--riscq-path', default=None, help='put this directory (a RISC-Q software/ checkout) on the '
                    'child\'s PYTHONPATH')
    ap.add_argument('--riscq-port', type=int, default=None, help='RISC-Q server port (default 9091)')
    ap.add_argument('--ns-host', default=None, help='Pyro name server to keep entries in (never started or '
                    'restarted by this server; more settings under "ns" in --config)')
    ap.add_argument('--ns-port', type=int, default=None, help='name server port (default 8888)')
    g = ap.add_argument_group('Pyro front', 'also serve the loaded soc to old Pyro4 clients (needs Pyro4; anyone who '
                              'reaches its port can run any code in this process, as with the stock Pyro server)')
    g.add_argument('--pyro-name', default=None, help='turn the front on: the name to register, e.g. myqick')
    g.add_argument('--pyro-ns-host', default=None, help='host of the Pyro4 name server (default localhost)')
    g.add_argument('--pyro-ns-port', type=int, default=None, help='port of the name server (default 8888)')
    g.add_argument('--pyro-host', default=None, help='own address to listen on and advertise (default: the one that '
                   'faces the name server; if that is loopback, the one of eth0)')
    g.add_argument('--pyro-iface', default=None, help='listen on the address of this network interface instead')
    g.add_argument('--pyro-port', type=int, default=None, help='port to listen on (default: any free one)')
    g.add_argument('--pyro-idle-s', type=float, default=None,
                   help='a Pyro client that made no call for this many seconds gives the board up (default 60)')
    g.add_argument('--pyro-share', action='store_true', default=None,
                   help='let Pyro clients at different addresses use the board at the same time, as the stock server does')
    ap.add_argument('--fake', action='store_true', help='fake board (no hardware); creates fake images if needed')
    ap.add_argument('--insecure-fake', action='store_true', help='with --fake only: accept any client, no token')
    ap.add_argument('--log-file', default=None)
    ap.add_argument('-v', '--verbose', action='store_true')
    a = ap.parse_args(argv)

    cfg = {}
    if a.config:
        with open(a.config) as f:
            cfg.update(json.load(f))
    if 'token' in cfg:
        sys.exit('refusing to start: the config file contains "token"; put tokens in a token file (token_file)')
    for key in ('host', 'port', 'token_file', 'image_dir', 'lock_file', 'allow_job_image_load', 'soc_kwargs',
                'log_file', 'soc_class', 'name', 'pyro_name', 'pyro_ns_host', 'pyro_ns_port', 'pyro_host',
                'pyro_iface', 'pyro_port', 'pyro_idle_s', 'pyro_share'):
        v = getattr(a, key)
        if v is not None:
            cfg[key] = v
    for group, pairs in (('riscq', (('bits', a.riscq_bits), ('python', a.riscq_python), ('path', a.riscq_path),
                                    ('port', a.riscq_port))),
                         ('ns', (('host', a.ns_host), ('port', a.ns_port)))):
        sub = dict(cfg.get(group) or {})
        sub.update({k: v for k, v in pairs if v is not None})
        if sub:
            cfg[group] = sub
    if a.no_rf_safe_on_load:
        cfg['rf_safe_on_load'] = False
    if a.dac_avtt is not None:
        cfg['dac_avtt_V'] = a.dac_avtt
    if a.keep_dac_avtt:
        cfg['dac_avtt_keep'] = True
    if a.allow_avtt_at_start:
        cfg['allow_avtt_at_start'] = True
    if a.max_queue_mb is not None:
        cfg['max_queue_bytes'] = int(a.max_queue_mb * (1 << 20))

    # the config file decides the start image: a start script owned by root then never has to change
    start_image = cfg.pop('start_image', None)
    if start_image is not None:
        if not isinstance(start_image, str):
            sys.exit('start_image in the config file must be the name of an image')
        a.load, a.attach = start_image, None

    handlers = [logging.StreamHandler()]
    if cfg.get('log_file'):
        handlers.append(logging.FileHandler(cfg.pop('log_file')))
    cfg.pop('log_file', None)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, handlers=handlers,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')

    from .images import ImageStore
    from .server import BoardServer

    if a.insecure_fake and not a.fake:
        sys.exit('refusing to start: --insecure-fake is only allowed together with --fake')
    tokens = None
    if cfg.get('token_file'):
        path = os.path.expanduser(cfg['token_file'])
        mode = os.stat(path).st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            log.warning('token file %s is readable by group/others; chmod 600 it', path)
        tokens = P.read_token_file(path)
    elif not a.insecure_fake:
        sys.exit('refusing to start: no --token-file (only --fake --insecure-fake may run without one)')
    cfg['insecure_fake'] = bool(a.insecure_fake and a.fake)

    if not cfg.get('image_dir'):
        sys.exit('--image-dir is required')
    images = ImageStore(os.path.expanduser(cfg['image_dir']))

    if a.fake:
        from .backend import FakeBackend, fake_image_files, FAKE_VARIANTS
        backend = FakeBackend()
        names = [m['name'] for m in images.list()]
        for variant in FAKE_VARIANTS:
            if variant not in names:
                bit, hwh = fake_image_files(variant)
                images.add_bytes(variant, bit, hwh, added_by='--fake', note='built-in fake image')
        if not a.load and not a.attach:
            a.load = 'fake-a'
    else:
        from .backend import QickSocBackend
        lack = missing_board_environment()
        if lack:
            log.error(lack)
        kw = cfg.get('soc_kwargs')
        if isinstance(kw, str):
            kw = json.loads(kw)
        backend = QickSocBackend(soc_kwargs=kw, soc_class=cfg.get('soc_class') or 'auto')
    if cfg.get('rf_safe_on_load') is False:
        log.warning('RF safe procedure around image loads is OFF (--no-rf-safe-on-load)')

    allow_avtt_at_start = bool(cfg.pop('allow_avtt_at_start', False))
    if cfg.get('dac_avtt_V') is not None:
        log.info('DAC_AVTT pinned at %.2f V: images that need another rail are %s', cfg['dac_avtt_V'],
                 'loaded without changing it' if cfg.get('dac_avtt_keep') else 'refused')
    server_cfg = {k: v for k, v in cfg.items() if k not in ('token_file', 'image_dir', 'soc_kwargs', 'soc_class')}
    try:
        srv = BoardServer(backend, images, server_cfg, tokens=tokens)
    except (ImportError, ValueError) as e:
        if not cfg.get('pyro_name'):
            raise
        sys.exit('refusing to start: %s' % e)
    srv.can_restart = True
    srv.start()
    try:
        if a.load:
            srv.load_at_start(a.load, allow_avtt=allow_avtt_at_start)
        elif a.attach:
            srv.attach_at_start(a.attach)
        else:
            log.info('no image loaded; clients must load_image before running jobs')
    except Exception:
        log.exception('could not load the start image; the server runs without one')
    srv.start_pyro()
    print('qick.boardserver ready on port %d' % srv.address[1], flush=True)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *x: stop.set())
    while not stop.wait(0.2) and not srv.restart_requested.is_set():
        pass
    if stop.is_set():
        log.info('shutting down')
        srv.stop()
        return
    stop.wait(0.5)                  # the reply goes out
    try:
        backend.idle()
    except Exception:
        log.exception('restart: could not make the outputs idle first')
    srv.stop()
    # the same process number and command line, so a systemd unit does not notice; Python's files are closed by exec
    log.warning('restarting')
    logging.shutdown()
    sys.stdout.flush()
    close_inherited()
    os.execv(sys.executable, [sys.executable, '-m', 'qick.boardserver'] + argv)


def close_inherited():
    """Mark every file handle but 0, 1, 2 to close at exec. XRT opens /dev/dri/renderD128 without that mark, and the
    DMA buffers of an open handle stay allocated: the restarted server would start with the old one's memory taken."""
    for fd in map(int, os.listdir('/proc/self/fd')):
        if fd > 2:
            try:
                os.set_inheritable(fd, False)
            except OSError:
                pass


def _import_image(argv):
    ap = argparse.ArgumentParser(prog='python -m qick.boardserver import-image',
                                 description='copy a .bit/.hwh pair into the image store')
    ap.add_argument('--image-dir', required=True)
    ap.add_argument('--name', required=True)
    ap.add_argument('--bit', required=True)
    ap.add_argument('--hwh', default=None, help='default: the .bit path with .hwh')
    ap.add_argument('--note', default=None)
    ap.add_argument('--replace', action='store_true')
    ap.add_argument('--kind', default='tproc', choices=['tproc', 'qick2', 'riscq', 'other'],
                    help='what the image is (default tproc: a QICK tProc image, loaded with QickSoc; the others are '
                         'programmed as plain fabric)')
    ap.add_argument('--bundle', default=None, metavar='TAR_GZ',
                    help='extra files for the image (QICK II description *.q2.json, scripts, programs); extracted '
                         'into <image>/bundle/')
    ap.add_argument('--entries', default=None, metavar='JSON',
                    help='the image\'s named commands for the run request: {"name": {"cmd": [...], "timeout_s": n, '
                         '"outputs": ["*.json"]}}')
    ap.add_argument('--rf-safe', default=None, metavar='JSON',
                    help='RF safe state applied right after each load of this image: {"settings": [...], '
                         '"limits": {...}, "settle_s": s} (rf_set settings; limits as in the protocol note)')
    a = ap.parse_args(argv)
    from .images import ImageStore
    hwh = a.hwh or os.path.splitext(a.bit)[0] + '.hwh'
    store = ImageStore(a.image_dir)
    safe = None
    if a.rf_safe:
        from . import rf as RF
        with open(a.rf_safe) as f:
            doc = json.load(f)
        safe = {'settings': RF.check_items(doc.get('settings') or [], allow_empty=True),
                'limits': RF.check_limits_table(doc.get('limits')), 'stored_by': 'import-image'}
        if doc.get('settle_s') is not None:
            safe['settle_s'] = RF.check_settle(doc['settle_s'])
    entries = None
    if a.entries:
        with open(a.entries) as f:
            entries = json.load(f)
    from .protocol import RequestError
    try:
        meta = store.add_files(a.name, a.bit, hwh, added_by='import-image', replace=a.replace, note=a.note,
                               kind=a.kind, bundle_path=a.bundle, entries=entries)
    except RequestError as e:
        sys.exit('import-image: %s: %s%s' % (e.code, e, (' (%s)' % e.fields) if e.fields else ''))
    if safe is not None:
        store.set_rf_safe(a.name, safe)
        meta['rf_safe'] = safe
    print(json.dumps(meta, indent=1))


def _new_token(argv):
    ap = argparse.ArgumentParser(prog='python -m qick.boardserver new-token',
                                 description='append a new random token to a token file (mode 600)')
    ap.add_argument('file')
    ap.add_argument('--role', choices=['run', 'read'], default='run')
    a = ap.parse_args(argv)
    tok = secrets.token_urlsafe(32)
    fd = os.open(a.file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write('%s %s\n' % (a.role, tok))
    os.chmod(a.file, 0o600)
    print('appended a %s token to %s (copy the file to the client over a trusted channel)' % (a.role, a.file))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == 'import-image':
        _import_image(argv[1:])
    elif argv and argv[0] == 'new-token':
        _new_token(argv[1:])
    else:
        _serve(argv)


if __name__ == '__main__':
    main()
