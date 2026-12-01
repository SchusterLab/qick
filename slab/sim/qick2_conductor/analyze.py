"""Decision latency from a bench log (tb_cond.sv).

For each result (line "S c v": res_set high in clock c, so the result register is valid
from clock c+1), the latency of a command is the clock in which the core's store to CMD
is accepted minus (c+1). `waiting` says whether the core had already issued its read of
the result before it became valid (otherwise the latency includes the core arriving
late, and the trial is excluded from the decision-time statistics).
"""
import sys

CMD, WAIT, POLL = 0x10000010, 0x10000004, 0x10000000
# helper block stalling reads (q2_helper.sv): W_BITS, W_PEXT, W_DECODE, W_LUT
HWAIT = {0x10000104, 0x1000010C, 0x10000110, 0x10000114}


def parse(path):
    ev = []
    for line in open(path):
        p = line.split()
        if not p:
            continue
        k = p[0]
        if k == "D":
            ev.append(("D", int(p[1]), int(p[2]), int(p[3], 16), int(p[4], 16)))
        elif k == "S":
            ev.append(("S", int(p[1]), int(p[2], 16)))
        elif k in "ET":
            ev.append((k, int(p[1])))
    return ev


def trials(path):
    ev = parse(path)
    out = []
    end = [e for e in ev if e[0] in "ET"]
    if not end or end[-1][0] != "E":
        raise RuntimeError(f"{path}: program did not finish")
    cur = None
    last_read = None  # clock of the last read of the result register
    for e in ev:
        if e[0] == "S":
            if cur:
                out.append(cur)
            t0 = e[1] + 1
            cur = {"value": e[2], "t0": t0, "cmds": [],
                   "waiting": last_read is not None and last_read <= e[1]}
            last_read = None
        elif e[0] == "D":
            _, c, we, a, d = e
            if not we and (a in (WAIT, POLL) or a in HWAIT):
                if cur is None or cur["cmds"]:
                    last_read = c if last_read is None else last_read
            if we and a == CMD and cur is not None:
                cur["cmds"].append(c - cur["t0"])
    if cur:
        out.append(cur)
    return out


if __name__ == "__main__":
    for t in trials(sys.argv[1]):
        print(t["value"], t["waiting"], t["cmds"])
