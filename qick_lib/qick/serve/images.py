"""qick-serve image registry: one directory per image under the registry root, each with the
files and a manifest image.json:

    {"name": ..., "kind": "tproc" | "qick2" | "riscq" | "other",
     "files": {"bit": "x.bit", "hwh": "x.hwh", "desc": "x.q2.json" (optional), ...},
     "sha256": {"bit": ..., "hwh": ..., ...},
     "scripts": {"q2t06_sweep": "board-tests/q2t06_sweep.py", ...} (optional),
     "added_by": ..., "added_at": ...}

The DAC output mode (and so the DAC_AVTT the image needs) is read from the hwh, as QickSoc does."""
import hashlib
import json
import os
import re

KINDS = ("tproc", "qick2", "riscq", "other")


class ImageError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def avtt_needed(hwh_path):
    """DAC_AVTT (V) the image's RF-DAC output mode needs: 3.0 for VOP or 32 mA, 2.5 for 20 mA."""
    t = open(hwh_path, errors="replace").read()
    vop = re.search(r'NAME="C_DAC_VOP_Mode" VALUE="(\d)"', t)
    cur = re.search(r'NAME="C_DAC_Output_Current" VALUE="(\d)"', t)
    if (vop and vop.group(1) == "1") or (cur and cur.group(1) == "1"):
        return 3.0
    return 2.5


class Registry:
    def __init__(self, root):
        self.root = root

    def names(self):
        if not os.path.isdir(self.root):
            return []
        return sorted(d for d in os.listdir(self.root) if os.path.exists(os.path.join(self.root, d, "image.json")))

    def manifest(self, name):
        if not re.match(r"^[A-Za-z0-9._-]+$", name or ""):
            raise ImageError("image name %r: letters, digits, '.', '_' and '-' only" % (name,))
        p = os.path.join(self.root, name, "image.json")
        if not os.path.exists(p):
            raise ImageError("no image %r in the registry" % name)
        m = json.load(open(p))
        if m.get("kind") not in KINDS:
            raise ImageError("image %r: kind %r is not one of %s" % (name, m.get("kind"), ", ".join(KINDS)))
        for k in ("bit", "hwh"):
            if k not in m.get("files", {}):
                raise ImageError("image %r: manifest has no %s file" % (name, k))
        m["name"] = name
        m["dir"] = os.path.join(self.root, name)
        return m

    def path(self, m, key):
        f = m["files"][key]
        p = os.path.normpath(os.path.join(m["dir"], f))
        if not p.startswith(os.path.normpath(m["dir"]) + os.sep):
            raise ImageError("image %r: file %r is outside its directory" % (m["name"], f))
        return p

    def verify(self, m):
        """Check every listed file against its sha256; returns the list of problems."""
        probs = []
        for k, f in m["files"].items():
            p = self.path(m, k)
            want = m.get("sha256", {}).get(k)
            if not os.path.exists(p):
                probs.append("%s: %s missing" % (k, f))
            elif want is None:
                probs.append("%s: no sha256 in the manifest" % k)
            elif sha256_file(p) != want:
                probs.append("%s: %s does not match its sha256" % (k, f))
        return probs

    def summary(self, name):
        m = self.manifest(name)
        return {"name": name, "kind": m["kind"], "sha256": m.get("sha256", {}),
                "avtt_V": avtt_needed(self.path(m, "hwh")), "scripts": sorted(m.get("scripts", {})),
                "added_by": m.get("added_by"), "added_at": m.get("added_at")}
