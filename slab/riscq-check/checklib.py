#!/usr/bin/env python3
"""Python half of the RISC-Q checkpoint checker (stdlib only, no Vivado).

  checklib.py prep     OUT_DIR POLICY      config checks + policy.tcl for the Vivado pass
  checklib.py finalize OUT_DIR             RFDC (hwh) and config-vs-netlist checks, report, outputs
  checklib.py bitcmp   A.bit B.bit         compare two bitstreams' configuration data (header stripped)

check_dcp.sh drives the first two; see README.md.
"""
import hashlib
import json
import os
import shutil
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile


# ---------------------------------------------------------------- helpers

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def check(name, ok, detail):
    return {"name": name, "pass": bool(ok), "detail": detail}


def flat_ints(x):
    """All integers in a nested list (dac_map is [[gate, readout], ...])."""
    if isinstance(x, bool):
        raise ValueError(f"boolean {x!r} in map")
    if isinstance(x, int):
        return [x]
    if isinstance(x, list):
        return [v for e in x for v in flat_ints(e)]
    raise ValueError(f"not an integer or list: {x!r}")


def tcl_list(items):
    items = [str(i) for i in items]
    return "{" + " ".join("{%s}" % i if " " in i else i for i in items) + "}"


# ---------------------------------------------------------------- config checks

def config_checks(cfg, pol):
    """Checks of the submitted SoC config against the policy. Returns (checks, dac_set, adc_set)."""
    out = []
    dac, adc = pol["dac"], pol["adc"]
    forbidden, allowed = set(dac["forbidden"]), set(dac["allowed"])
    dac_set = adc_set = None

    try:
        dacs = flat_ints(cfg["dac_map"])
        dac_set = sorted(set(dacs))
        bad = sorted(d for d in dac_set if d in forbidden)
        unknown = sorted(d for d in dac_set if d not in allowed and d not in forbidden)
        ok = not bad and not unknown
        det = f"dac_map {cfg['dac_map']} uses DACs {dac_set}"
        if bad:
            det += f"; FORBIDDEN on BF1: {bad}"
        if unknown:
            det += f"; not in the allowed list {sorted(allowed)}: {unknown}"
        out.append(check("config_dac_map", ok, det))
    except (KeyError, ValueError) as e:
        out.append(check("config_dac_map", False, f"unreadable dac_map: {e!r}"))

    try:
        adcs = flat_ints(cfg["adc_map"])
        adc_set = sorted(set(adcs))
        bad = sorted(a for a in adc_set
                     if not 0 <= a < 16 or adc["tile_base"] + a // 4 not in adc["allowed_tiles"])
        det = (f"adc_map {cfg['adc_map']} uses ADCs {adc_set} (tiles "
               f"{sorted({adc['tile_base'] + a // 4 for a in adc_set})}); allowed tiles {adc['allowed_tiles']}")
        if bad:
            det += f"; NOT ALLOWED: {bad}"
        out.append(check("config_adc_map", not bad, det))
    except (KeyError, ValueError) as e:
        out.append(check("config_adc_map", False, f"unreadable adc_map: {e!r}"))

    try:
        q = int(cfg["qubit_num"])
        ok = (len(cfg["dac_map"]) == q and len(cfg["adc_map"]) == q
              and int(cfg.get("dac_num", 16)) <= 16 and int(cfg.get("adc_num", 16)) <= 16)
        out.append(check("config_counts", ok,
                         f"qubit_num {q}, {len(cfg['dac_map'])} dac_map and {len(cfg['adc_map'])} adc_map "
                         f"entries, dac_num {cfg.get('dac_num')}, adc_num {cfg.get('adc_num')}"))
    except (KeyError, TypeError, ValueError) as e:
        out.append(check("config_counts", False, f"unreadable: {e!r}"))

    try:
        f = float(cfg["dsp_freq_hz"])
        lanes = pol["config"]
        dfs = f * lanes["dac_lanes"] / 1e9
        afs = f * lanes["adc_lanes"] / 1e9
        ok = abs(dfs - dac["sampling_rate_gsps"]) < 1e-9 and abs(afs - adc["sampling_rate_gsps"]) < 1e-9
        out.append(check("config_rates", ok,
                         f"dsp_freq_hz {f:g}: DAC {dfs:g} GS/s ({lanes['dac_lanes']} lanes), ADC {afs:g} GS/s "
                         f"({lanes['adc_lanes']} lanes); policy DAC {dac['sampling_rate_gsps']:g}, "
                         f"ADC {adc['sampling_rate_gsps']:g}"))
    except (KeyError, TypeError, ValueError) as e:
        out.append(check("config_rates", False, f"unreadable dsp_freq_hz: {e!r}"))
    return out, dac_set, adc_set


def policy_tcl(pol):
    """The policy as Tcl `set P(...)` lines for check_dcp.tcl."""
    t, d, a, r = pol["timing"], pol["dac"], pol["adc"], pol["rfb_pins"]
    lines = [
        # one version or a list of accepted versions
        f"set P(vivado_version) {{{' '.join(pol['vivado_version']) if isinstance(pol['vivado_version'], list) else pol['vivado_version']}}}",
        f"set P(part) {{{pol['part']}}}",
        f"set P(wns_min) {float(t['wns_min_ns'])}",
        f"set P(whs_min) {float(t['whs_min_ns'])}",
        f"set P(wpws_min) {float(t['wpws_min_ns'])}",
        f"set P(check_timing_zero) {tcl_list(t['check_timing_must_be_zero'])}",
        f"set P(clocks) {tcl_list(f'{k} {float(v)}' for k, v in t['clocks'].items())}",
        f"set P(dac_forbidden) {tcl_list(d['forbidden'])}",
        f"set P(dac_tiles) {tcl_list(d['tiles_enabled'])}",
        f"set P(dac_fs_msps) {int(round(d['sampling_rate_gsps'] * 1000))}",
        f"set P(adc_tile_base) {a['tile_base']}",
        f"set P(adc_allowed_tiles) {tcl_list(a['allowed_tiles'])}",
        f"set P(adc_tiles) {tcl_list(a['tiles_enabled'])}",
        f"set P(adc_fs_msps) {int(round(a['sampling_rate_gsps'] * 1000))}",
        f"set P(rfb_iostd) {{{r['iostandard']}}}",
        f"set P(rfb_pins) {tcl_list(f'{n} {v['site']} {v['pull']}' for n, v in r['pins'].items())}",
    ]
    return "\n".join(lines) + "\n"


def prep(out, policy_path):
    work = os.path.join(out, "work")
    pol = json.load(open(policy_path))
    checks = []
    try:
        cfg = json.load(open(os.path.join(out, "input", "config.json")))
        if not isinstance(cfg, dict):
            raise ValueError("top level is not an object")
        checks.append(check("config_json", True, f"name {cfg.get('name')!r}"))
        more, dac_set, adc_set = config_checks(cfg, pol)
        checks += more
    except (OSError, ValueError) as e:
        checks.append(check("config_json", False, f"cannot read config: {e!r}"))
        dac_set = adc_set = None
    json.dump({"checks": checks, "dac_set": dac_set, "adc_set": adc_set},
              open(os.path.join(work, "config_checks.json"), "w"), indent=1)
    go = all(c["pass"] for c in checks)
    with open(os.path.join(work, "policy.tcl"), "w") as f:
        f.write(policy_tcl(pol))
        f.write(f"set GO_CONFIG {int(go)}\n")
    return 0


# ---------------------------------------------------------------- hwh / RFDC

def hwh_from_hwdef(hwdef):
    """(name, bytes) of the top block design's .hwh inside a .hwdef written from the checkpoint."""
    with zipfile.ZipFile(hwdef) as z:
        root = ET.fromstring(z.read("hwdef.xml"))
        tops = [f.get("Name") for f in root.iter("File")
                if f.get("Type") == "HW_HANDOFF" and f.get("BD_TYPE") == "DEFAULT_BD"]
        if len(tops) != 1:
            raise ValueError(f"expected one top-level HW_HANDOFF in hwdef.xml, found {tops}")
        return tops[0], z.read(tops[0])


def rfdc_params(hwh_bytes):
    root = ET.fromstring(hwh_bytes)
    mods = [m for m in root.iter("MODULE") if m.get("MODTYPE") == "usp_rf_data_converter"]
    if len(mods) != 1:
        raise ValueError(f"expected one usp_rf_data_converter in the hwh, found {len(mods)}")
    m = mods[0]
    params = {p.get("NAME"): p.get("VALUE") for p in m.iter("PARAMETER")}
    return m.get("INSTANCE"), m.get("VLNV"), params


def rfdc_check(hwh_bytes, pol):
    inst, vlnv, p = rfdc_params(hwh_bytes)
    problems, summary = [], []
    for kind in ("DAC", "ADC"):
        k = pol[kind.lower()]
        for t in range(4):
            pre = f"C_{kind}{t}_"
            en = p.get(pre + "Enable")
            fs = p.get(pre + "Sampling_Rate")
            pll = p.get(pre + "PLL_Enable")
            ref = p.get(pre + "Refclk_Freq")
            summary.append(f"{kind}{t}: en={en} fs={fs} pll={pll} ref={ref}")
            want_en = t in k["tiles_enabled"]
            if (en == "1") != want_en:
                problems.append(f"{kind} tile {t} enable {en}, policy {'on' if want_en else 'off'}")
            if not want_en:
                continue
            try:
                if abs(float(fs) - k["sampling_rate_gsps"]) > 1e-9:
                    problems.append(f"{kind} tile {t} at {fs} GS/s, policy {k['sampling_rate_gsps']}")
                if t == k["pll_tile"]:
                    if pll != "true" or abs(float(ref) - k["refclk_mhz"]) > 1e-6:
                        problems.append(f"{kind} tile {t} should take the {k['refclk_mhz']} MHz reference "
                                        f"into its PLL: PLL_Enable={pll}, Refclk_Freq={ref}")
            except (TypeError, ValueError):
                problems.append(f"{kind} tile {t}: unreadable rate/refclk ({fs}, {ref})")
    det = f"{inst} {vlnv}: " + "; ".join(summary)
    if problems:
        det = "MISMATCH: " + "; ".join(problems) + " || " + det
    return check("rfdc_config", not problems, det)


# ---------------------------------------------------------------- finalize

def read_tsv_checks(path):
    out = []
    if not os.path.exists(path):
        return out
    for line in open(path):
        f = line.rstrip("\n").split("\t", 2)
        if len(f) == 3:
            out.append(check(f[0], f[1] == "PASS", f[2]))
    return out


def read_facts(path):
    facts = {}
    if os.path.exists(path):
        for line in open(path):
            k, _, v = line.rstrip("\n").partition("\t")
            facts[k] = v
    return facts


def ints(s):
    return sorted(int(x) for x in s.split()) if s else []


def finalize(out):
    work = os.path.join(out, "work")
    pol = json.load(open(os.path.join(work, "policy.json")))
    meta = json.load(open(os.path.join(work, "meta.json")))
    cc = json.load(open(os.path.join(work, "config_checks.json")))
    checks = list(cc["checks"])
    checks += read_tsv_checks(os.path.join(work, "checks_dcp.tsv"))
    facts = read_facts(os.path.join(work, "facts.tsv"))

    if not any(c["name"] == "open_checkpoint" for c in checks):
        checks.append(check("open_checkpoint", False, "the Vivado pass did not report (see vivado.log)"))

    # RFDC configuration from the hwh embedded in the checkpoint
    hwdef = os.path.join(work, "design.hwdef")
    hwh_name = None
    if os.path.exists(hwdef):
        try:
            hwh_name, hwh = hwh_from_hwdef(hwdef)
            open(os.path.join(work, "top.hwh"), "wb").write(hwh)
            checks.append(rfdc_check(hwh, pol))
        except (ValueError, KeyError, zipfile.BadZipFile, ET.ParseError) as e:
            checks.append(check("rfdc_config", False, f"cannot read the hwh from the checkpoint: {e!r}"))
    else:
        checks.append(check("rfdc_config", False, "write_hwdef produced nothing (see vivado.log)"))

    # the config must describe this netlist: driven DACs and read ADCs are the config's
    if "dac_driven" in facts and cc.get("dac_set") is not None:
        drv, used = ints(facts["dac_driven"]), ints(facts.get("adc_used", ""))
        ok = drv == cc["dac_set"] and used == cc["adc_set"]
        checks.append(check("config_matches_netlist", ok,
                            f"netlist drives DACs {drv}, reads ADCs {used}; config dac_map DACs {cc['dac_set']}, "
                            f"adc_map ADCs {cc['adc_set']}"))
    else:
        checks.append(check("config_matches_netlist", False, "netlist or config facts missing"))

    staged = os.path.join(work, "top.bit")
    allpass = all(c["pass"] for c in checks)
    outputs = {}
    if allpass and os.path.exists(staged) and os.path.exists(os.path.join(work, "top.hwh")):
        shutil.move(staged, os.path.join(out, "top.bit"))
        shutil.move(os.path.join(work, "top.hwh"), os.path.join(out, "top.hwh"))
        for f in ("top.bit", "top.hwh"):
            outputs[f] = sha256(os.path.join(out, f))
    else:
        if allpass:
            checks.append(check("bitstream_written", False, "all checks passed but no bitstream was staged"))
            allpass = False
        for f in ("top.bit", "top.hwh"):
            p = os.path.join(work, f)
            if os.path.exists(p):
                os.remove(p)

    rep = {
        "result": "PASS" if allpass else "FAIL",
        "policy": {"file": meta["policy_name"], "sha256": meta["policy_sha256"], "name": pol.get("name")},
        "inputs": meta["inputs"],
        "commit": meta.get("commit"),
        "facts": facts,
        "hwh_source": f"{hwh_name} from write_hwdef on the checkpoint" if hwh_name else None,
        "vivado_wall_s": meta.get("vivado_wall_s"),
        "checks": checks,
        "outputs": outputs,
    }
    json.dump(rep, open(os.path.join(out, "report.json"), "w"), indent=1)

    w = max(len(c["name"]) for c in checks)
    lines = [f"RISC-Q checkpoint check: {rep['result']}",
             f"policy     {meta['policy_name']} ({meta['policy_sha256'][:16]})"]
    for k, v in meta["inputs"].items():
        lines.append(f"{k:<10} {v['name']} sha256 {v['sha256']}")
    if meta.get("commit"):
        lines.append(f"commit     {meta['commit']}")
    lines.append(f"vivado     {facts.get('vivado_version', '?')}, wall {meta.get('vivado_wall_s')} s")
    lines.append("")
    for c in checks:
        lines.append(f"{'PASS' if c['pass'] else 'FAIL'}  {c['name']:<{w}}  {c['detail']}")
    lines.append("")
    if outputs:
        lines += [f"wrote {k} sha256 {v}" for k, v in outputs.items()]
    else:
        lines.append("no bitstream written")
    open(os.path.join(out, "report.txt"), "w").write("\n".join(lines) + "\n")
    if outputs:
        with open(os.path.join(out, "SHA256SUMS"), "w") as f:
            for k, v in outputs.items():
                f.write(f"{v}  {k}\n")
            for k, v in meta["inputs"].items():
                f.write(f"{v['sha256']}  input/{v['staged']}\n")
            f.write(f"{sha256(os.path.join(out, 'report.json'))}  report.json\n")
    print("\n".join(lines))
    return 0 if allpass else 1


# ---------------------------------------------------------------- bitstreams

def bit_fields(path):
    """Header fields a-d and the configuration data ('e') of a Xilinx .bit file."""
    b = open(path, "rb").read()
    i = 2 + struct.unpack(">H", b[0:2])[0]
    if struct.unpack(">H", b[i:i + 2])[0] != 1:
        raise ValueError(f"{path}: not a .bit header")
    i += 2
    f = {}
    while i < len(b):
        k = chr(b[i])
        i += 1
        if k == "e":
            n = struct.unpack(">I", b[i:i + 4])[0]
            f["e"] = b[i + 4:i + 4 + n]
            if len(f["e"]) != n:
                raise ValueError(f"{path}: truncated")
            return f
        n = struct.unpack(">H", b[i:i + 2])[0]
        f[k] = b[i + 2:i + 2 + n].rstrip(b"\0").decode(errors="replace")
        i += 2 + n
    raise ValueError(f"{path}: no data field")


def bitcmp(a, b):
    fa, fb = bit_fields(a), bit_fields(b)
    for p, f in ((a, fa), (b, fb)):
        print(f"{p}: design {f.get('a')!r} part {f.get('b')!r} {f.get('c')} {f.get('d')}, "
              f"{len(f['e'])} bytes config data sha256 {hashlib.sha256(f['e']).hexdigest()}")
    same = fa["e"] == fb["e"]
    print("configuration data IDENTICAL" if same else "configuration data DIFFERS")
    return 0 if same else 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "prep" and len(sys.argv) == 4:
        sys.exit(prep(sys.argv[2], sys.argv[3]))
    if cmd == "finalize" and len(sys.argv) == 3:
        sys.exit(finalize(sys.argv[2]))
    if cmd == "bitcmp" and len(sys.argv) == 4:
        sys.exit(bitcmp(sys.argv[2], sys.argv[3]))
    print(__doc__, file=sys.stderr)
    sys.exit(2)
