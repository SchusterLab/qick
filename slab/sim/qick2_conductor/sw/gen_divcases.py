"""Write divcases.h: operands and RISC-V results of signed/unsigned / and % (x/0 = -1,
x%0 = x, INT_MIN/-1 = INT_MIN, INT_MIN%-1 = 0) for divtest.c."""
import random


def tdiv(a, b):
    if b == 0:
        return -1
    if a == -2**31 and b == -1:
        return a
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def trem(a, b):
    if b == 0:
        return a
    if a == -2**31 and b == -1:
        return 0
    return a - b * tdiv(a, b)


def u(x):
    return x & 0xffffffff


def s32(x):
    x &= 0xffffffff
    return x - 2**32 if x >> 31 else x


rnd = random.Random(7)
ops = [(7, 2), (-7, 2), (7, -2), (-7, -2), (-2**31, -1), (-2**31, 1), (5, 0), (0, 5), (2**31 - 1, 1),
       (2**31 - 1, 2**31 - 1), (1, 2**31 - 1), (100000, 3), (-1, 1), (1, -1), (12345678, 1),
       (12345678, 12345677), (3, 7), (2**31 - 1, 3)]
ops += [(s32(rnd.getrandbits(32)), s32(rnd.getrandbits(rnd.randint(1, 32)) or 1)) for _ in range(30)]
with open("divcases.h", "w") as f:
    f.write("/* written by gen_divcases.py: a, b, a/b, a%b (signed), a/b, a%b (unsigned) */\n")
    f.write("static const uint32_t cases[][6] = {\n")
    for a, b in ops:
        ua, ub = u(a), u(b)
        uq = 0xffffffff if ub == 0 else ua // ub
        ur = ua if ub == 0 else ua % ub
        f.write("  {" + ", ".join("0x%08xu" % x for x in (ua, ub, u(tdiv(a, b)), u(trem(a, b)), uq, ur)) + "},\n")
    f.write("};\n")
