"""Schuster Lab fork: release notes and firmware manifest shipped with the library.

Standard library only, so it works on a PC without pynq and on a board.

    import qick.lab_release as lr
    print(lr.version())          # e.g. '0.2.450.1'
    print(lr.notes())            # LAB_RELEASE.md
    lr.firmware()                # list of lab firmware builds
    lr.identify('/path/to/qick.bit')   # the matching build, or None
    lr.default_firmware()        # the build this release is meant to run with
"""
import hashlib
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))


def version():
    """Library version: upstream number plus the lab release number."""
    from . import __version__
    return __version__


def notes():
    """Text of the lab release notes."""
    with open(os.path.join(_HERE, 'LAB_RELEASE.md')) as f:
        return f.read()


def firmware():
    """Lab firmware builds, newest last: list of dicts (name, release, sha256s, summary, status)."""
    with open(os.path.join(_HERE, 'lab_firmware.json')) as f:
        return json.load(f)['builds']


def default_firmware(release=None):
    """The manifest entry of the default firmware image for a lab release (default: this library's), or None."""
    if release is None:
        release = version().split('+')[0]
    with open(os.path.join(_HERE, 'lab_firmware.json')) as f:
        name = json.load(f).get('defaults', {}).get(release)
    for build in firmware():
        if build['name'] == name:
            return build
    return None


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def identify_fw_id(fw_id):
    """Return the manifest entry whose "uid" (or "fw_id": the 32-bit build ID the firmware reports at fw_uid_gpio,
    as int or hex string) equals fw_id, or None."""
    for build in firmware():
        v = build.get('uid', build.get('fw_id'))
        if v is None:
            continue
        try:
            v = int(v, 0) if isinstance(v, str) else int(v)
        except ValueError:
            continue
        if v == int(fw_id):
            return build
    return None


def identify(path):
    """Return the manifest entry whose bitstream (.bit) or hardware description (.hwh) matches the file, or None.

    A .bit path is also matched through its .hwh, if one sits next to it."""
    digest = _sha256(path)
    for build in firmware():
        if digest in (build.get('bit_sha256'), build.get('hwh_sha256')):
            return build
    root, ext = os.path.splitext(path)
    if ext == '.bit' and os.path.exists(root + '.hwh'):
        digest = _sha256(root + '.hwh')
        for build in firmware():
            if digest == build.get('hwh_sha256'):
                return build
    return None
