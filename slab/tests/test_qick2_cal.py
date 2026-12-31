"""Board tests on images without a raw ADC capture and without an averager (setups/bf5.toml: a readout tone of its own; setups/bf1-four-chips.toml: one
player for gates and readout): q2t30_cal calibrates a simulated qubit from nothing; every other test works or stops with one sentence, and nothing is
played on a DAC that was not named."""
import ast
import glob
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
Q2, BT = os.path.join(REPO, "firmware", "qick2"), os.path.join(REPO, "slab", "board-tests", "qick2")
pytestmark = pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin/riscv-none-elf-gcc")), reason="no RISC-V GCC")
A, B, C = "bf5", "bf1-four-chips", "bf5-trace"
ALL = sorted(os.path.basename(f)[:-3] for f in glob.glob(os.path.join(BT, "q2t[0-9]*.py")))


@pytest.fixture(scope="module")
def images(tmp_path_factory):
    sys.path.insert(0, Q2)
    from q2cfg import deliver, gen, schema
    out = {}
    for name in (A, B, C):
        d = str(tmp_path_factory.mktemp("q") / name)
        c, _ = schema.normalize(schema.load(os.path.join(Q2, "setups", name + ".toml")))
        gen.generate(c, d, uid=1)
        desc = json.load(open(glob.glob(d + "/*.q2.json")[0]))
        for p, extra in deliver.programs(desc, d):
            deliver.build_program(desc, d, p, extra)
        out[name] = d
    return out


def dry(images, tmp_path, image, test, *args):
    r = subprocess.run([sys.executable, os.path.join(BT, test + ".py"), "--image", images[image], "--dry-run", "--out", str(tmp_path / "o")] + [str(a) for a in args],
                       capture_output=True, text=True, timeout=300, env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib"), OPENBLAS_NUM_THREADS="1"))
    return r.returncode, r.stdout + r.stderr


def many(images, tmp_path, jobs):
    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(lambda j: (j,) + dry(images, tmp_path, *j), jobs))


# ---------------------------------------------------------------------------------------- the tests that were there
def test_nothing_plays_without_a_name(images, tmp_path):
    """Without arguments every test stops with one sentence, before any DAC is driven, or does not play at all."""
    jobs = [(i, t) for t in ALL for i in (A, B)]
    for (image, t), rc, out in many(images, tmp_path, jobs):
        assert "Traceback" not in out and "will drive" not in out, (image, t, out[-2000:])
        if t == "q2t00_identify":
            assert rc == 0
        elif t == "q2t29_lanes":
            assert rc == 2 and "--lanes" in out
        else:
            assert rc in (3, 4) and ("SKIP this" in out or "ABORT" in out), (image, t, out[-2000:])


NO_CAPTURE = ("q2t01_tone", "q2t02_overlap", "q2t03_conductor", "q2t08_startslip", "q2t10_phase")
NO_AVERAGER = ("q2t05_avg", "q2t06_sweep", "q2t07_floor", "q2t09_qubit", "q2t11_envelopes", "q2t12_chirp", "q2t13_frames", "q2t15_rb")


def test_skips_say_what_is_missing(images, tmp_path):
    for (image, t), rc, out in many(images, tmp_path, [(A, t) for t in NO_CAPTURE + NO_AVERAGER]):
        assert rc == 4 and ("no raw ADC capture" if t in NO_CAPTURE else "no on-chip averager") in out, (t, out[-2000:])


def test_named_tones(images, tmp_path):
    """With their tones the others run, and drive only what was named."""
    a, b = ("--drive-tone", "qubit.drive"), ("--drive-tone", "chip2.q0", "--read-tone", "chip2.q1")
    jobs = [(B, "q2t04_feedback", "--channel", "0")]
    for i, x, tones in ((A, a, "qubit.drive"), (B, b, "chip2.q0")):
        jobs += [(i, "q2t18_condstream", "--tones", tones), (i, "q2t17_stream", "--tones", tones, "--parts", "play", "pattern", "--gates", "20000", "--shots", "3")]
        jobs += [(i, t) + x for t in ("q2t14_reset", "q2t20_bits", "q2t22_reset")]
    jobs += [(A, "q2t19_frames", "--tones", "none"), (A, "q2t16_stress", "--parts", "cmdq") + a, (A, "q2t24_ef", "--ef-freq", "1300") + a]
    for (image, t, *x), rc, out in many(images, tmp_path, jobs):
        assert rc == 0 and "Traceback" not in out, (image, t, out[-3000:])
        want = "no DAC" if "none" in x else "DAC 22 (qubit.drive)" if image == A else "DAC 00 (chip1" if t == "q2t04_feedback" else "DAC 01 (chip2.q0"
        assert "will drive " + want in out, (image, t, out[-3000:])
        assert "DAC 20" not in out


def test_one_drive_channel_keeps_its_defaults():
    """Images with one drive channel need no names."""
    sys.path.insert(0, BT)
    import q2_harness as Q
    t = [dict(name=n, index=i, channel=c) for i, (n, c) in enumerate((("drive", 0), ("readout", 0), ("bias", 1)))]
    d = dict(tones=t, channels=[dict(index=0, name="q0", dac="00", tones=[0, 1]), dict(index=1, name="q0flux", dac="10", tones=[2])])
    assert not Q.several_drives(d)
    assert [x["name"] for x in Q.pick_tones(d, None, None)] == ["drive", "readout"]
    assert Q.pick_channel(d, None, None)[1]["name"] == "readout" and Q.pick_many(d, None) == (t, [])
    d["channels"].append(dict(index=2, name="q1", dac="11", tones=[3]))
    t.append(dict(name="q1.drive", index=3, channel=2))
    assert Q.several_drives(d)
    for f in (lambda: Q.pick_tones(d, None, None), lambda: Q.pick_channel(d, None, None), lambda: Q.pick_many(d, None), lambda: Q.pick_tones(d, "drive", "drive")):
        with pytest.raises(Q.Abort):
            f()
    assert [x["name"] for x in Q.pick_many(d, ["q1.drive"])[1]] == ["drive", "readout", "bias"]


def test_guard_refuses_a_tone_that_was_not_named(images, tmp_path):
    """The guard under all tests: tables for another tone are refused."""
    code = ("import sys; sys.path.insert(0, %r); import q2_harness as Q\n"
            "def body(b, a, r):\n"
            "    b.will_drive([b.desc['tones'][5]])\n"
            "    from qick.qick2.player_emu import Tables\n"
            "    tb = Tables(b.q2.player_cfg(0)); tb.block([], length=64); b.q2.load_tables(0, tb)\n"
            "sys.exit(Q.main('x', 'x', None, body, ['--image', %r, '--dry-run', '--out', %r]))" % (BT, images[A], str(tmp_path)))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=os.path.join(REPO, "qick_lib")))
    assert r.returncode == 3 and "tone sideband.tone (DAC 20) was not named" in r.stdout, r.stdout + r.stderr


# ---------------------------------------------------------------------------------------- q2t30_cal
FEW = ("--points", "41", "81", "31", "41", "21", "--shots", "2000")


def test_calibrate_with_a_readout_tone(images, tmp_path):
    """Every planted value comes back; the lanes file works in q2t29_lanes, which reads out on the separate tone."""
    lanes = tmp_path / "lanes.json"
    rc, out = dry(images, tmp_path, A, "q2t30_cal", "--drive-tone", "qubit.drive", "--freq-q", "3100", "--freq-r", "750", "--drag-ns", "0.5", "--write-lanes", lanes, *FEW)
    assert rc == 0 and out.count("comes back") >= 7 and "will drive DAC 22 (qubit.drive); DAC 31 (readout.tone)\n" in out, out[-4000:]
    x, = json.load(open(str(lanes)))["lanes"]
    assert x["read_tone"] == "readout.tone" and abs(x["f_q"] - 3103.3) < 0.01 and x["t2e_guess"]
    text, = [v.split("q2t29_lanes: ", 1)[1] for v in out.splitlines() if "as --lanes of q2t29_lanes" in v]
    assert json.loads(text)["lanes"] == [x]                              # printed too: the next job gives it as text
    rc, out = dry(images, tmp_path, A, "q2t29_lanes", "--lanes", text)
    assert rc == 0 and out.count("ok    emulator") == 3 and out.count("comes back") == 5, out[-4000:]


def test_a_drive_line_that_saturates(images, tmp_path):
    """The wide amplitude scan gives too large a pi pulse; the scan over the first maximum finds the planted one."""
    rc, out = dry(images, tmp_path, A, "q2t30_cal", "--drive-tone", "qubit.drive", "--freq-q", "3100", "--freq-r", "750", "--pi-amp", "0.15",
                  "--rabi-max", "0.6", "--fake-compress", "0.03", "--steps", "level", "rspec", "qspec", "rabi", *FEW)
    assert rc == 0 and "the drive line is not linear" in out and out.count("planted pi_amp comes back") >= 1, out[-4000:]


def test_reset_with_a_readout_longer_than_the_envelope_memory(images, tmp_path):
    """1.7 us from 0.93 us of memory: played in pieces, nothing shortened, the window ends after the pulse."""
    rc, out = dry(images, tmp_path, A, "q2t22_reset", "--drive-tone", "qubit.drive", "--freq-q", "3563.6", "--freq-r", "750.1", "--pi-amp", "0.08",
                  "--sigma-ns", "35", "--read-us", "1.7", "--window-ns", "1500", "--woff-ns", "890", "--ringdown-ns", "1000")
    assert rc == 0 and "does not fit" not in out and "moved inside" not in out and "a round takes 2854 ns" in out, out[-3000:]


def test_drag_and_fine_amplitudes(images, tmp_path):
    """On a line that saturates: the DRAG factor of the simulated transmon (-0.47 ns at -200 MHz), and both pulse amplitudes within 1 %."""
    rc, out = dry(images, tmp_path, A, "q2t30_cal", "--drive-tone", "qubit.drive", "--freq-q", "3563.6", "--freq-r", "750.1", "--pi-amp", "0.081", "--sigma-ns", "35",
                  "--fake-compress", "0.05", "--steps", "qspec", "rabi", "ramsey", "drag", "fine")
    assert rc == 0 and "planted 90 degree amplitude comes back" in out and "planted 180 degree amplitude comes back" in out, out[-4000:]
    v, = [float(x.split("drag_ns = ")[1].split()[0]) for x in out.splitlines() if "drag_ns = " in x]
    assert abs(v + 0.47) < 0.12


def test_level_drives_the_readout_only(images, tmp_path):
    rc, out = dry(images, tmp_path, A, "q2t30_cal", "--steps", "level", "rspec", "--level-ref", "-40", "0.1")
    assert rc == 0 and "will drive DAC 31 (readout.tone)\n" in out and "dB against the reference" in out, out[-3000:]


def lanes_b(tmp_path):
    f = tmp_path / "b.json"
    f.write_text(json.dumps(dict(lanes=[dict(name="a", tone="chip1.q0", readout="chip1.r0", f_q=3100.0, f_r=6600.0, sigma_ns=20, read_us=2.0, window_ns=1500, amp_r=0.05),
                                        dict(name="b", tone="chip1.q1", readout="chip1.r1", f_q=3400.0, f_r=6700.0, sigma_ns=40, read_us=1.6, window_ns=1200, amp_r=0.05),
                                        dict(name="other", tone="chip4.q0")])))
    return f


def test_calibrate_with_one_player(images, tmp_path):
    """Two qubits one after the other; the readout pulse is longer than the envelope memory; the third lane of the file stays."""
    f = lanes_b(tmp_path)
    rc, out = dry(images, tmp_path, B, "q2t30_cal", "--lanes", f, "--only", "a", "b", "--write-lanes", f, *FEW)
    assert rc == 0 and out.count("comes back") >= 14 and "will drive DAC 00 (chip1.q0, chip1.q1)\n" in out and "in 5 x 400 ns" in out, out[-4000:]
    x = {v["name"]: v for v in json.load(open(str(f)))["lanes"]}
    assert set(x) == {"a", "b", "other"} and "read_tone" not in x["a"] and x["b"]["window_ns"] == 1200


@pytest.mark.parametrize("fault, image, sees", [("tone", A, "FAIL  q level: on the emulator"), ("tone", B, "FAIL  a level: on the emulator"), ("late", A, "FAIL  q level: on the emulator"),
                                                ("late", B, "FAIL  a level: on the emulator"), ("swap", B, "FAIL  a rspec: a resonance")])
def test_planted_faults(images, tmp_path, fault, image, sees):
    x = ("--drive-tone", "qubit.drive") if image == A else ("--lanes", lanes_b(tmp_path), "--only", "a", "b")
    rc, out = dry(images, tmp_path, image, "q2t30_cal", "--dry-fault", fault, "--steps", "level", "rspec", "qspec", *(x + FEW))
    assert rc == 1 and sees in out and "Traceback" not in out, out[-4000:]


def test_averager_and_capture_with_a_readout_dac(images, tmp_path):
    """The tests that need an averager or a capture play the readout on its own DAC, and a scan reaches the pi amplitude that was given."""
    q = ("--drive-tone", "qubit.drive", "--freq-q", "3563.6", "--freq-r", "750.1")
    for (_, t, *_a), rc, out in many(images, tmp_path, [(C, "q2t05_avg", "--freq-r", "750.1"), (C, "q2t10_phase", "--tone", "readout.tone"), (C, "q2t06_sweep") + q,
                                                        (C, "q2t09_qubit", "--pi-amp", "0.166") + q]):
        assert rc == 0 and "DAC 31 (readout.tone)" in out and "DAC 20" not in out, (t, out[-3000:])


def test_python38():
    """The boards run Python 3.8."""
    for f in glob.glob(os.path.join(BT, "*.py")) + glob.glob(os.path.join(REPO, "qick_lib", "qick", "qick2", "*.py")):
        ast.parse(open(f).read(), f, feature_version=(3, 8))


@pytest.mark.parametrize("sign, high", [(1, True), (-1, False)])
def test_the_simulated_transmon_has_its_ef_line_below_ge(sign, high):
    """A tone at f_q + alpha turns e into f, one at f_q - alpha does not: the drive's sign in the frame of the qubit (it decides the sign of DRAG)."""
    import numpy as np
    sys.path[:0] = [BT, os.path.join(REPO, "qick_lib")]
    import q2_qubit as QQ
    from qick.qick2 import player_drv as drv
    fs, n = 8.84736, 8192
    fq = dict(f_q=3500.0, T1=1e6, T2=1e6, alpha=-200.0, omega=2 * np.pi / (n / fs) / np.sqrt(2) / 2, thermal=0.0)
    sim = QQ.QubitSim(fq, drv.default_cfg(), fs, np.full(n, 32767.0))
    f = round((fq["f_q"] + sign * fq["alpha"]) / (fs * 1000) * 2 ** 32)
    u = sim.pulse_unitary(dict(phase=0, freq=f, dur=n, frate=0, grate=0, gain=32767, env=0, tAbs=0), 0)
    assert (abs(u[2, 1]) ** 2 > 0.95) == high and (abs(u[2, 1]) ** 2 < 0.05) != high
