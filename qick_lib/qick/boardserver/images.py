"""Store of firmware images on the board: named .bit + .hwh pairs, by content hash.

Layout of the image directory:

    <root>/<name>/image.bit
    <root>/<name>/image.hwh
    <root>/<name>/bundle.tar.gz  optional: extra files (QICK II description, scripts, programs)
    <root>/<name>/bundle/        the bundle, extracted (safely: see extract_bundle)
    <root>/<name>/meta.json      name, hashes, sizes, kind, entries, when and by whom it was added
    <root>/<name>/soccfg.json    the configuration the image produced at its last load
    <root>/<name>/rf_safe.json   optional: the RF safe state applied right after loading it
    <root>/.uploads/<id>/        uploads in progress (removed on commit or abort)

An image is identified by `hash` = SHA-256 of (bit SHA-256 hex + hwh SHA-256 hex),
with the bundle's SHA-256 hex appended when the image has a bundle (so images without
one keep the hash they always had).

`kind` says what the image is: "tproc" (a QICK tProc image, the default and every
image stored before kinds existed), "qick2", "riscq" or "other" (programmed as plain
fabric, no QickSoc). `entries` are the image's named commands (the `run` request).
Standard library only.
"""
import hashlib
import json
import os
import re
import shutil
import tarfile
import threading
import time
import uuid

from .protocol import RequestError

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
FILES = ('bit', 'hwh')
FILE_NAMES = {'bit': 'image.bit', 'hwh': 'image.hwh', 'bundle': 'bundle.tar.gz'}
KINDS = ('tproc', 'qick2', 'riscq', 'other')
DEFAULT_KIND = 'tproc'
ENTRY_KEYS = ('cmd', 'timeout_s', 'outputs', 'note', 'keep_s')
ENTRY_TIMEOUT_DEFAULT = 3600
ENTRY_TIMEOUT_MAX = 86400
MAX_ENTRIES = 64
BUNDLE_MAX_BYTES = 2 << 30       # extracted size
BUNDLE_MAX_MEMBERS = 20000


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def image_hash(bit_sha256, hwh_sha256, bundle_sha256=None):
    return hashlib.sha256((bit_sha256 + hwh_sha256 + (bundle_sha256 or '')).encode('ascii')).hexdigest()


_VOP_RE = re.compile(rb'NAME="C_DAC_VOP_Mode"\s+VALUE="(\d)"')
_CUR_RE = re.compile(rb'NAME="C_DAC_Output_Current"\s+VALUE="(\d)"')


def avtt_needed(hwh_path):
    """DAC_AVTT (V) the image's RF-DAC output mode needs: 3.0 for VOP mode or 32 mA,
    else 2.5 (20 mA), as QickSoc decides it before a download (qick.py)."""
    with open(hwh_path, 'rb') as f:
        t = f.read()
    if any(m.group(1) == b'1' for m in _VOP_RE.finditer(t)) or any(m.group(1) == b'1' for m in _CUR_RE.finditer(t)):
        return 3.0
    return 2.5


def check_kind(kind):
    if kind is None:
        return DEFAULT_KIND
    if kind not in KINDS:
        raise RequestError('bad_request', 'kind must be one of %s' % ', '.join(KINDS), field='kind')
    return kind


def _safe_rel(path, field):
    """A relative path or glob that stays inside its directory."""
    if not isinstance(path, str) or not path or '\0' in path:
        raise RequestError('bad_request', '%s: must be a non-empty string' % field, field=field)
    p = path.replace('\\', '/')
    if p.startswith('/') or re.match(r'^[A-Za-z]:', p) or '..' in p.split('/'):
        raise RequestError('bad_request', '%s: %r must be relative, without ".." (and not start with "/")'
                           % (field, path), field=field)
    return path


def check_entries(entries):
    """Validate an image's entries {name: {"cmd": [str, ...], "timeout_s": n, "outputs": [glob, ...]}}.
    Returns the normalised dict (timeout_s default 3600, outputs default [])."""
    if entries is None:
        return {}
    if not isinstance(entries, dict):
        raise RequestError('bad_request', 'entries must be an object {name: {cmd, timeout_s, outputs}}',
                           field='entries')
    if len(entries) > MAX_ENTRIES:
        raise RequestError('bad_request', 'at most %d entries' % MAX_ENTRIES, field='entries')
    out = {}
    for name, e in entries.items():
        f = 'entries.%s' % name
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise RequestError('bad_request', 'entry name %r must match %s' % (name, NAME_RE.pattern), field=f)
        if not isinstance(e, dict):
            raise RequestError('bad_request', '%s must be an object' % f, field=f)
        extra = sorted(set(e) - set(ENTRY_KEYS))
        if extra:
            raise RequestError('bad_request', '%s: unknown key(s) %s (allowed: %s)' % (f, extra, ', '.join(ENTRY_KEYS)),
                               field=f)
        cmd = e.get('cmd')
        if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd) or not cmd[0]:
            raise RequestError('bad_request', '%s.cmd must be a non-empty list of strings' % f, field=f + '.cmd')
        t = e.get('timeout_s', ENTRY_TIMEOUT_DEFAULT)
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not 1 <= t <= ENTRY_TIMEOUT_MAX:
            raise RequestError('bad_request', '%s.timeout_s must be a number in 1..%d' % (f, ENTRY_TIMEOUT_MAX),
                               field=f + '.timeout_s')
        outs = e.get('outputs', [])
        if not isinstance(outs, list):
            raise RequestError('bad_request', '%s.outputs must be a list of glob patterns' % f, field=f + '.outputs')
        for o in outs:
            _safe_rel(o, f + '.outputs')
        note = e.get('note')
        if note is not None and not isinstance(note, str):
            raise RequestError('bad_request', '%s.note must be a string' % f, field=f + '.note')
        ent = {'cmd': list(cmd), 'timeout_s': t, 'outputs': list(outs)}
        k = e.get('keep_s')
        if k is not None:
            if isinstance(k, bool) or not isinstance(k, (int, float)) or not 1 <= k <= ENTRY_TIMEOUT_MAX:
                raise RequestError('bad_request', '%s.keep_s must be a number in 1..%d' % (f, ENTRY_TIMEOUT_MAX), field=f + '.keep_s')
            ent['keep_s'] = k
        if note is not None:
            ent['note'] = note
        out[name] = ent
    return out


def _bundle_error(message, member=None):
    return RequestError('bad_image_bundle', message, field='bundle', member=member)


def extract_bundle(tar_path, dest, max_bytes=BUNDLE_MAX_BYTES, max_members=BUNDLE_MAX_MEMBERS):
    """Extract a (gzip) tar into dest, refusing anything unsafe: absolute names, '..'
    components, links (symbolic or hard), devices, FIFOs, anything that would land
    outside dest, more than max_members members or max_bytes bytes. Only regular files
    and directories are created; file modes are 0644, or 0755 when any execute bit
    was set. Raises RequestError('bad_image_bundle') naming the member; dest may then
    hold a partial extraction (the caller removes it). Returns the number of files."""
    os.makedirs(dest, exist_ok=True)
    root = os.path.realpath(dest)
    nfiles, total, n = 0, 0, 0
    try:
        tf = tarfile.open(tar_path, 'r:*')
    except (tarfile.TarError, OSError, EOFError) as e:
        raise _bundle_error('bundle is not a readable tar(.gz) file: %s' % e)
    with tf:
        try:
            for m in tf:
                n += 1
                if n > max_members:
                    raise _bundle_error('bundle has more than %d members' % max_members)
                name = m.name.replace('\\', '/')
                if name.startswith('/') or re.match(r'^[A-Za-z]:', name):
                    raise _bundle_error('absolute path in bundle: %r' % m.name, m.name)
                parts = [x for x in name.split('/') if x not in ('', '.')]
                if '..' in parts:
                    raise _bundle_error('".." in bundle path: %r' % m.name, m.name)
                if not (m.isdir() or m.isreg()):
                    what = ('symbolic link' if m.issym() else 'hard link' if m.islnk() else
                            'device' if (m.ischr() or m.isblk()) else 'FIFO' if m.isfifo() else 'special member')
                    raise _bundle_error('%s in bundle refused: %r' % (what, m.name), m.name)
                if not parts:
                    continue
                target = os.path.join(root, *parts)
                if not os.path.realpath(target).startswith(root + os.sep):
                    raise _bundle_error('bundle path leaves the bundle directory: %r' % m.name, m.name)
                if m.isdir():
                    os.makedirs(target, exist_ok=True)
                    continue
                total += m.size
                if total > max_bytes:
                    raise _bundle_error('bundle extracts to more than %d bytes' % max_bytes, m.name)
                parent = os.path.dirname(target)
                os.makedirs(parent, exist_ok=True)
                rp = os.path.realpath(parent)
                if rp != root and not rp.startswith(root + os.sep):
                    raise _bundle_error('bundle path leaves the bundle directory: %r' % m.name, m.name)
                if os.path.lexists(target) and not os.path.isfile(target):
                    raise _bundle_error('bundle member %r collides with a directory' % m.name, m.name)
                src = tf.extractfile(m)
                with open(target, 'wb') as f:
                    shutil.copyfileobj(src, f, 1 << 20)
                os.chmod(target, 0o755 if m.mode & 0o111 else 0o644)
                nfiles += 1
        except (tarfile.TarError, EOFError, OSError) as e:
            raise _bundle_error('bundle could not be extracted: %s: %s' % (type(e).__name__, e))
    return nfiles


def _write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


class ImageStore:
    def __init__(self, root, max_file_bytes=512 << 20):
        self.root = os.path.abspath(root)
        self.max_file_bytes = max_file_bytes
        os.makedirs(self.root, exist_ok=True)
        self.upload_root = os.path.join(self.root, '.uploads')
        if os.path.isdir(self.upload_root):
            # uploads do not survive a restart
            shutil.rmtree(self.upload_root, ignore_errors=True)
        os.makedirs(self.upload_root, exist_ok=True)
        self.lock = threading.RLock()
        self.uploads = {}

    # --- reading ---------------------------------------------------------

    def _dir(self, name):
        return os.path.join(self.root, name)

    def paths(self, meta):
        d = self._dir(meta['name'])
        return os.path.join(d, 'image.bit'), os.path.join(d, 'image.hwh')

    def image_dir(self, meta):
        return self._dir(meta['name'])

    def bundle_dir(self, meta):
        """The extracted bundle of the image, or None when it has none."""
        d = os.path.join(self._dir(meta['name']), 'bundle')
        return d if meta.get('bundle_sha256') and os.path.isdir(d) else None

    def description(self, meta):
        """The image's machine description from its bundle (QICK II: the first `*.q2.json`
        in the bundle, by sorted path), or None."""
        d = self.bundle_dir(meta)
        if d is None:
            return None
        found = []
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames.sort()
            for fn in sorted(filenames):
                if fn.endswith('.q2.json'):
                    found.append(os.path.join(dirpath, fn))
        for path in sorted(found):
            with open(path) as f:
                return json.load(f)
        return None

    @staticmethod
    def _normalise(meta):
        """Fields of images stored before kinds and bundles existed."""
        meta = dict(meta)
        meta.setdefault('kind', DEFAULT_KIND)
        meta.setdefault('entries', {})
        meta.setdefault('bundle_sha256', None)
        meta.setdefault('bundle_size', None)
        meta['has_bundle'] = bool(meta['bundle_sha256'])
        return meta

    def _meta(self, name):
        try:
            with open(os.path.join(self._dir(name), 'meta.json')) as f:
                return self._normalise(json.load(f))
        except (OSError, ValueError):
            return None

    def list(self):
        out = []
        with self.lock:
            for name in sorted(os.listdir(self.root)):
                if name.startswith('.') or not os.path.isdir(self._dir(name)):
                    continue
                meta = self._meta(name)
                if meta is None:
                    continue
                cfg = self.cached_soccfg(name)
                meta = dict(meta)
                meta['has_soccfg'] = cfg is not None
                meta['has_rf_safe'] = os.path.exists(os.path.join(self._dir(name), 'rf_safe.json'))
                if cfg is not None:
                    meta['fw_timestamp'] = cfg.get('fw_timestamp')
                    meta['board'] = cfg.get('board')
                out.append(meta)
        return out

    def resolve(self, ref):
        """Find an image by exact name, or by hash (full, or a unique prefix of 8+ hex digits)."""
        if not isinstance(ref, str) or not ref:
            raise RequestError('bad_request', 'image must be a name or hash', field='image')
        images = self.list()
        for m in images:
            if m['name'] == ref:
                return m
        if len(ref) >= 8 and re.match(r'^[0-9a-f]+$', ref):
            hits = [m for m in images if m['hash'].startswith(ref)]
            if len(hits) >= 1 and len(set(m['hash'] for m in hits)) == 1:
                return hits[0]
            if hits:
                raise RequestError('bad_request', 'hash prefix %s is ambiguous' % ref, field='image')
        raise RequestError('unknown_image', 'no image named or hashed %r in the store' % ref, image=ref)

    def cached_soccfg(self, name):
        try:
            with open(os.path.join(self._dir(name), 'soccfg.json')) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def save_soccfg(self, name, cfg):
        with self.lock:
            if os.path.isdir(self._dir(name)):
                _write_json(os.path.join(self._dir(name), 'soccfg.json'), cfg)

    def rf_safe(self, name):
        """The image's RF safe-state document {'settings': [...], 'settle_s'?, ...} or None."""
        try:
            with open(os.path.join(self._dir(name), 'rf_safe.json')) as f:
                return json.load(f)
        except OSError:
            return None

    def set_rf_safe(self, name, doc):
        """Store (doc) or remove (None) the image's RF safe-state document."""
        with self.lock:
            if not os.path.isdir(self._dir(name)):
                raise RequestError('unknown_image', 'no image named %r' % name, image=name)
            path = os.path.join(self._dir(name), 'rf_safe.json')
            if doc is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                _write_json(path, doc)

    # --- adding ----------------------------------------------------------

    def _install(self, name, src_dir, meta, replace):
        """Move a directory holding image.bit/image.hwh (and bundle.tar.gz) into place under
        `name`, extracting the bundle into bundle/ first."""
        if meta.get('bundle_sha256'):
            try:
                extract_bundle(os.path.join(src_dir, FILE_NAMES['bundle']), os.path.join(src_dir, 'bundle'))
            except RequestError:
                shutil.rmtree(src_dir, ignore_errors=True)
                raise
        with self.lock:
            existing = self._meta(name)
            if existing is not None:
                same_desc = (existing['kind'] == meta['kind'] and existing['entries'] == meta['entries'])
                if existing['hash'] == meta['hash'] and (same_desc or not replace):
                    shutil.rmtree(src_dir, ignore_errors=True)
                    if not same_desc:
                        raise RequestError('name_exists', 'image %r exists with the same files but another kind or '
                                           'other entries; pass replace to change them' % name,
                                           existing_hash=existing['hash'])
                    return existing
                if not replace:
                    shutil.rmtree(src_dir, ignore_errors=True)
                    raise RequestError('name_exists', 'image %r exists with hash %s' % (name, existing['hash']),
                                       existing_hash=existing['hash'])
                if existing['hash'] == meta['hash']:
                    # same files, new kind/entries: keep what was learnt about the image
                    for fn in ('soccfg.json', 'rf_safe.json'):
                        old = os.path.join(self._dir(name), fn)
                        if os.path.exists(old):
                            shutil.copyfile(old, os.path.join(src_dir, fn))
            _write_json(os.path.join(src_dir, 'meta.json'), meta)
            if existing is not None:
                old = os.path.join(self.upload_root, 'replaced-' + uuid.uuid4().hex)
                os.replace(self._dir(name), old)
                shutil.rmtree(old, ignore_errors=True)
            os.replace(src_dir, self._dir(name))
            return self._normalise(meta)

    def _check_name(self, name):
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise RequestError('bad_request', 'image name must match %s' % NAME_RE.pattern, field='name')

    @staticmethod
    def _make_meta(name, tmp, kind, entries, added_by, note):
        bsha = file_sha256(os.path.join(tmp, 'image.bit'))
        hsha = file_sha256(os.path.join(tmp, 'image.hwh'))
        bpath = os.path.join(tmp, FILE_NAMES['bundle'])
        usha = file_sha256(bpath) if os.path.exists(bpath) else None
        meta = {'name': name, 'hash': image_hash(bsha, hsha, usha), 'bit_sha256': bsha, 'hwh_sha256': hsha,
                'bit_size': os.path.getsize(os.path.join(tmp, 'image.bit')),
                'hwh_size': os.path.getsize(os.path.join(tmp, 'image.hwh')),
                'kind': kind, 'entries': entries,
                'added': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'added_by': added_by, 'note': note}
        if usha is not None:
            meta['bundle_sha256'] = usha
            meta['bundle_size'] = os.path.getsize(bpath)
        return meta

    def add_files(self, name, bit_path, hwh_path, added_by, replace=False, note=None, kind=None, bundle_path=None,
                  entries=None):
        """Copy a bit/hwh pair (and an optional bundle tar.gz) into the store (used by
        `python -m qick.boardserver import-image`)."""
        self._check_name(name)
        kind = check_kind(kind)
        entries = check_entries(entries)
        tmp = os.path.join(self.upload_root, 'import-' + uuid.uuid4().hex)
        os.makedirs(tmp)
        try:
            shutil.copyfile(bit_path, os.path.join(tmp, 'image.bit'))
            shutil.copyfile(hwh_path, os.path.join(tmp, 'image.hwh'))
            if bundle_path is not None:
                shutil.copyfile(bundle_path, os.path.join(tmp, FILE_NAMES['bundle']))
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        meta = self._make_meta(name, tmp, kind, entries, added_by, note)
        return self._install(name, tmp, meta, replace)

    def add_bytes(self, name, bit, hwh, added_by, replace=False, note=None, kind=None, bundle=None, entries=None):
        tmp = os.path.join(self.upload_root, 'bytes-' + uuid.uuid4().hex)
        os.makedirs(tmp)
        files = [('image.bit', bit), ('image.hwh', hwh)]
        if bundle is not None:
            files.append((FILE_NAMES['bundle'], bundle))
        for fn, data in files:
            with open(os.path.join(tmp, fn), 'wb') as f:
                f.write(data)
        try:
            return self.add_files(name, os.path.join(tmp, 'image.bit'), os.path.join(tmp, 'image.hwh'),
                                  added_by, replace=replace, note=note, kind=kind, entries=entries,
                                  bundle_path=os.path.join(tmp, FILE_NAMES['bundle']) if bundle is not None else None)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # --- chunked upload --------------------------------------------------

    def begin_upload(self, name, bit_sha256, hwh_sha256, bit_size, hwh_size, added_by, owner, replace=False,
                     note=None, kind=None, entries=None, bundle_sha256=None, bundle_size=None):
        """bundle_sha256/bundle_size: an optional third file `bundle` (a tar.gz) follows."""
        self._check_name(name)
        kind = check_kind(kind)
        entries = check_entries(entries)
        files = [('bit', bit_sha256, bit_size), ('hwh', hwh_sha256, hwh_size)]
        if bundle_sha256 is not None or bundle_size is not None:
            files.append(('bundle', bundle_sha256, bundle_size))
        for which, sha, size in files:
            field = '%s_sha256' % which
            if not isinstance(sha, str) or not re.match(r'^[0-9a-f]{64}$', sha):
                raise RequestError('bad_request', '%s must be 64 lowercase hex digits' % field, field=field)
            field = '%s_size' % which
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0 or size > self.max_file_bytes:
                raise RequestError('limit_exceeded' if isinstance(size, int) and size > 0 else 'bad_request',
                                   '%s must be 1..%d bytes' % (field, self.max_file_bytes), field=field,
                                   limit='max_file_bytes')
        upload = uuid.uuid4().hex
        d = os.path.join(self.upload_root, upload)
        os.makedirs(d)
        for which, _, _ in files:
            open(os.path.join(d, FILE_NAMES[which]), 'wb').close()
        with self.lock:
            self.uploads[upload] = {'dir': d, 'name': name, 'owner': owner, 'replace': bool(replace),
                                    'note': note, 'added_by': added_by, 'kind': kind, 'entries': entries,
                                    'expect': {w: (sha, size) for w, sha, size in files},
                                    'written': {w: 0 for w, _, _ in files}}
        return upload

    def _upload(self, upload, owner):
        with self.lock:
            u = self.uploads.get(upload)
        if u is None or u['owner'] != owner:
            raise RequestError('upload_unknown', 'no upload %r on this connection' % (upload,))
        return u

    def write_upload(self, upload, owner, which, offset, data):
        u = self._upload(upload, owner)
        if which not in u['expect']:
            raise RequestError('bad_request', 'file must be %s' % ' or '.join('"%s"' % w for w in u['expect']),
                               field='file')
        if not isinstance(offset, int) or offset != u['written'][which]:
            raise RequestError('bad_request', 'offset must be %d (chunks are sent in order)' % u['written'][which],
                               field='offset')
        size = u['expect'][which][1]
        if offset + len(data) > size:
            raise RequestError('limit_exceeded', 'chunk runs past the announced %s_size %d' % (which, size),
                               limit='%s_size' % which)
        with open(os.path.join(u['dir'], FILE_NAMES[which]), 'r+b') as f:
            f.seek(offset)
            f.write(data)
        u['written'][which] = offset + len(data)
        return u['written'][which]

    def commit_upload(self, upload, owner):
        u = self._upload(upload, owner)
        got = {}
        which_files = [w for w in ('bit', 'hwh', 'bundle') if w in u['expect']]
        for which in which_files:
            sha, size = u['expect'][which]
            if u['written'][which] != size:
                raise RequestError('bad_request', '%s has %d of %d bytes' % (which, u['written'][which], size),
                                   field=which)
            got[which] = file_sha256(os.path.join(u['dir'], FILE_NAMES[which]))
        bad = [w for w in which_files if got[w] != u['expect'][w][0]]
        if bad:
            self.abort_upload(upload, owner)
            raise RequestError('hash_mismatch', 'SHA-256 of %s does not match what was announced' % ' and '.join(bad),
                               files=bad, expected={w: u['expect'][w][0] for w in bad},
                               received={w: got[w] for w in bad})
        meta = self._make_meta(u['name'], u['dir'], u['kind'], u['entries'], u['added_by'], u['note'])
        with self.lock:
            self.uploads.pop(upload, None)
        return self._install(u['name'], u['dir'], meta, u['replace'])

    def abort_upload(self, upload, owner=None):
        with self.lock:
            u = self.uploads.get(upload)
            if u is None or (owner is not None and u['owner'] != owner):
                return False
            shutil.rmtree(u['dir'], ignore_errors=True)
            self.uploads.pop(upload)
        return True

    def abort_owner(self, owner):
        """Discard every upload a vanished connection left unfinished."""
        with self.lock:
            ids = [k for k, u in self.uploads.items() if u['owner'] == owner]
        for k in ids:
            self.abort_upload(k)
        return ids
