"""Check the RISC-Q timing model (rq_timing.py) against the RTL bench.

    python3 check_rq.py SIMDIR WORK [N_RANDOM]

1. Random programs (gen_random): straight-line mixes of ALU, shift, compare, multiply,
   load, store, taken and not-taken forward branches, jal/jalr and short counted
   loops, with back-to-back dependences; every instruction class next to every
   other (with CFG an extension variant, Zicond/Zbs/Zbb too). Each is run on the RTL
   (env CFG, default rq_nopred_mul) and in Model.for_config(CFG); the clock of every
   data-bus request must agree (and the stored values, which checks the ISS too).
2. The benchmark logs from measure.py (WORK/../meas): the model is given the result
   arrival clocks from the RTL log and must reproduce every data-bus request clock.
"""
import glob
import os
import random
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rq_timing  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import measure  # noqa: E402

G = os.path.expanduser("~/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin")
REGS = ["t0", "t1", "t2", "a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7", "s2", "s3"]


EXT_R = ["czero.eqz", "czero.nez", "bclr", "bset", "binv", "bext", "andn", "orn", "xnor",
         "min", "max", "minu", "maxu", "rol", "ror"]
EXT_I = ["bclri", "bseti", "binvi", "bexti", "rori"]
EXT_U = ["clz", "ctz", "cpop", "sext.b", "sext.h", "zext.h", "orc.b", "rev8"]


def gen_random(rnd, n=400, ext=False):
    L = ["  .section .text.init", "  .globl _reset", "_reset:",
         "  li s0, 0x10000000", "  li s1, 0x80008000"]
    for r in REGS:
        L.append(f"  li {r}, {rnd.randint(-5000, 5000)}")
    lab = 0
    i = 0
    while i < n:
        i += 1
        k = rnd.random()
        d, s1_, s2_ = rnd.choice(REGS), rnd.choice(REGS + ["zero"]), rnd.choice(REGS + ["zero"])
        if rnd.random() < 0.4:          # make back-to-back dependences common
            s1_ = prev if "prev" in dir() else s1_
        if ext and rnd.random() < 0.15:
            c = rnd.random()
            if c < 0.5:
                L.append(f"  {rnd.choice(EXT_R)} {d}, {s1_}, {s2_}")
            elif c < 0.75:
                L.append(f"  {rnd.choice(EXT_I)} {d}, {s1_}, {rnd.randint(0, 31)}")
            else:
                L.append(f"  {rnd.choice(EXT_U)} {d}, {s1_}")
        elif k < 0.25:
            op = rnd.choice(["add", "sub", "xor", "or", "and", "sll", "srl", "sra", "slt", "sltu"])
            L.append(f"  {op} {d}, {s1_}, {s2_}")
        elif k < 0.42:
            op = rnd.choice(["addi", "xori", "ori", "andi", "slti", "sltiu"])
            L.append(f"  {op} {d}, {s1_}, {rnd.randint(-2048, 2047)}")
        elif k < 0.48:
            op = rnd.choice(["slli", "srli", "srai"])
            L.append(f"  {op} {d}, {s1_}, {rnd.randint(0, 31)}")
        elif k < 0.52:
            L.append(f"  lui {d}, {rnd.randint(0, 0xfffff)}")
        elif k < 0.54:
            L.append(f"  auipc {d}, {rnd.randint(0, 0xff)}")
        elif k < 0.62:
            op = rnd.choice(["mul", "mulh", "mulhsu", "mulhu"])
            L.append(f"  {op} {d}, {s1_}, {s2_}")
        elif k < 0.72:
            op = rnd.choice(["lw", "lh", "lhu", "lb", "lbu"])
            al = {"lw": 4, "lh": 2, "lhu": 2}.get(op, 1)
            L.append(f"  {op} {d}, {al * rnd.randint(0, 60)}(s1)")
        elif k < 0.82:
            op = rnd.choice(["sw", "sh", "sb"])
            al = {"sw": 4, "sh": 2}.get(op, 1)
            L.append(f"  {op} {s2_}, {al * rnd.randint(0, 60)}(s1)")
        elif k < 0.90:
            op = rnd.choice(["beq", "bne", "blt", "bge", "bltu", "bgeu"])
            lab += 1
            L.append(f"  {op} {s1_}, {s2_}, L{lab}")
            for _ in range(rnd.randint(0, 2)):
                L.append(f"  addi {rnd.choice(REGS)}, {rnd.choice(REGS)}, 1")
            L.append(f"L{lab}:")
        elif k < 0.93:
            lab += 1
            L.append(f"  jal ra, L{lab}")
            L.append("  addi t0, t0, 1")
            L.append(f"L{lab}:")
            L.append(f"  add {d}, ra, {s1_}")
        elif k < 0.95:
            lab += 1
            L.append(f"  la t6, L{lab}")
            L.append("  jalr ra, 0(t6)")
            L.append("  addi t1, t1, 1")
            L.append(f"L{lab}:")
        elif k < 0.97:
            lab += 1
            L.append(f"  li t5, {rnd.randint(1, 4)}")
            L.append(f"L{lab}:")
            L.append(f"  {rnd.choice(['mul', 'add', 'xor'])} {d}, {d}, {s1_}")
            L.append("  addi t5, t5, -1")
            L.append(f"  bnez t5, L{lab}")
        else:
            L.append(f"  sw {d}, 0x18(s0)")      # MARK with a register value
        prev = d
    for r in REGS:
        L.append(f"  sw {r}, 0x18(s0)")
    L += ["  sw zero, 0x1c(s0)", "1: j 1b"]
    return "\n".join(L) + "\n"


def build(src, out, march="rv32i_zmmul"):
    open(out + ".S", "w").write(src)
    subprocess.run([f"{G}/riscv-none-elf-gcc", f"-march={march}", "-mabi=ilp32", "-nostdlib",
                    "-Wl,-e,_reset", "-Ttext=0x80000000", "-o", out + ".elf", out + ".S"], check=True)
    subprocess.run([f"{G}/riscv-none-elf-objcopy", "-O", "binary", out + ".elf", out + ".bin"], check=True)
    b = open(out + ".bin", "rb").read()
    b += b"\0" * (-len(b) % 4)
    words = list(struct.unpack("<%dI" % (len(b) // 4), b))
    open(out + ".hex", "w").write("".join("%08x\n" % w for w in words))
    return words


def rtl_trace(log):
    tr, res = [], []
    for line in open(log):
        p = line.split()
        if p[0] == "D":
            tr.append((int(p[1]), int(p[2]), int(p[3], 16), int(p[4], 16) if p[2] == "1" else 0))
        elif p[0] == "S":
            res.append((int(p[1]) + 1, int(p[2], 16)))
    return tr, res


def compare(words, log, mode=0, cfg="rq_nopred_mul"):
    tr, res = rtl_trace(log)
    M = rq_timing.Model.for_config(cfg)
    m = M(words, results=res, mode=mode)
    # the bench releases reset at clock 5; the first instruction is in execute at clock 9
    m.run(M.FIRST_EXEC)
    mt = m.trace
    if not tr or not mt:
        return False, "empty"
    off = 0
    if len(tr) != len(mt):
        return False, f"length rtl {len(tr)} model {len(mt)}"
    for (a, b) in zip(tr, mt):
        if a[1:] != b[1:] or a[0] != b[0] + off:
            return False, f"rtl {a} model {(b[0] + off,) + b[1:]}"
    return True, f"{len(tr)} requests agree"


def main():
    simdir, work = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 50
    cfg = os.environ.get("CFG", "rq_nopred_mul")
    os.makedirs(work, exist_ok=True)
    rnd = random.Random(12345)
    ok = 0
    ext = rq_timing.Model.for_config(cfg).EXT
    for i in range(n):
        base = os.path.join(work, f"rand{i}")
        words = build(gen_random(rnd, ext=ext), base,
                      "rv32i_zmmul_zicond_zbs_zbb" if ext else "rv32i_zmmul")
        subprocess.run([os.path.join(simdir, cfg, "tb"), f"+img={base}.hex", f"+log={base}.log"],
                       check=True, cwd=work, stdout=subprocess.DEVNULL)
        good, msg = compare(words, base + ".log", cfg=cfg)
        ok += good
        if not good:
            print(f"rand{i}: MISMATCH {msg}")
    print(f"random programs: {ok}/{n} agree")
    meas = os.environ.get("MEAS")
    if meas:
        ok = tot = 0
        for log in sorted(glob.glob(os.path.join(meas, f"{cfg}_*_[ABC]_*.log"))):
            name = os.path.basename(log)
            cc, r, var = name[len(cfg) + 1:-4].split("_")
            ma = measure.march(cfg)
            suf = {"poll": "_p", "helper": "_h"}.get(var, "")
            hexf = os.path.join(meas, f"{cc}_{ma}_{r}{suf}.hex")
            words = rq_timing.load_hex(hexf)
            good, msg = compare(words, log, mode=1 if var == "disturb" else 0, cfg=cfg)
            ok += good
            tot += 1
            print(f"{name}: {'ok' if good else 'MISMATCH'} {msg}")
        print(f"benchmark runs: {ok}/{tot} agree")


if __name__ == "__main__":
    main()
