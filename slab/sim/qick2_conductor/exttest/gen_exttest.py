"""Directed-random test of Zicond, Zbs and Zbb for RVLS lock-step (every rd write is
compared with Spike) and for the bench (results stored to RAM).

    python3 gen_exttest.py OUT.S [seed] [exts]      exts: any of zicond,zbs,zbb

Each instruction runs on edge operands (0, 1, -1, INT_MIN, INT_MAX, single bits) and on
random ones, alone and in back-to-back dependent pairs (result feeding the next op as
rs1 and rs2, which exercises the interlock), with every shift amount for the immediate
forms. Ends with a store to DONE (0x1000001C)."""
import random
import sys

R = ["czero.eqz", "czero.nez"]
S_R = ["bclr", "bset", "binv", "bext"]
S_I = ["bclri", "bseti", "binvi", "bexti"]
B_R = ["andn", "orn", "xnor", "min", "max", "minu", "maxu", "rol", "ror"]
B_U = ["clz", "ctz", "cpop", "sext.b", "sext.h", "zext.h", "orc.b", "rev8"]
B_I = ["rori"]


def main():
    out = sys.argv[1]
    rnd = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    exts = (sys.argv[3] if len(sys.argv) > 3 else "zicond,zbs,zbb").split(",")
    rr, ri, ru = [], [], []
    if "zicond" in exts:
        rr += R
    if "zbs" in exts:
        rr += S_R
        ri += S_I
    if "zbb" in exts:
        rr += B_R
        ru += B_U
        ri += B_I
    edge = [0, 1, -1, -2**31, 2**31 - 1, 0x80, 0xff, 0x7f, 0x8000, 0xffff, 0x7fff, 0x00ff00ff, 0x01000000]
    ops = edge + [1 << i for i in range(32)] + [rnd.getrandbits(32) for _ in range(40)]
    L = ["  .section .text.init", "  .globl _reset", "_reset:", "  li s0, 0x10000000", "  li s1, 0x80080000"]
    k = 0

    def st(r):
        nonlocal k
        L.append(f"  sw {r}, {4 * (k % 512)}(s1)")
        k += 1

    def val(x):
        return x & 0xffffffff

    for op in rr:
        for _ in range(60):
            a, b = val(rnd.choice(ops)), val(rnd.choice(ops + [0, 0, 0]))
            L += [f"  li a0, {a}", f"  li a1, {b}", f"  {op} a2, a0, a1"]
            o2 = rnd.choice(rr)
            L.append(f"  {o2} a3, a2, a2")        # dependent right behind
            L.append(f"  {o2} a4, a0, a2")
            L.append("  add a5, a4, a3")          # ALU after
            st("a2"); st("a3"); st("a5")
    for op in ri:
        for sh in range(32):
            a = val(rnd.choice(ops))
            L += [f"  li a0, {a}", f"  {op} a2, a0, {sh}", f"  {op} a3, a2, {(sh * 7) % 32}"]
            st("a2"); st("a3")
    for op in ru:
        for x in ops:
            L += [f"  li a0, {val(x)}", f"  {op} a2, a0", f"  {op} a3, a2", "  addi a4, a3, 1"]
            st("a2"); st("a4")
    # random mixes with base instructions
    allr = rr + ["add", "sub", "xor", "sll", "sltu", "mul"]
    regs = ["a0", "a1", "a2", "a3", "a4", "a5", "t0", "t1"]
    for r in regs:
        L.append(f"  li {r}, {val(rnd.choice(ops))}")
    for _ in range(600):
        c = rnd.random()
        d, s1, s2 = rnd.choice(regs), rnd.choice(regs), rnd.choice(regs)
        if c < 0.6:
            L.append(f"  {rnd.choice(allr)} {d}, {s1}, {s2}")
        elif c < 0.75 and ri:
            L.append(f"  {rnd.choice(ri)} {d}, {s1}, {rnd.randint(0, 31)}")
        elif c < 0.9 and ru:
            L.append(f"  {rnd.choice(ru)} {d}, {s1}")
        else:
            st(d)
    L += ["  sw zero, 0x1c(s0)", "1: j 1b"]
    open(out, "w").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
