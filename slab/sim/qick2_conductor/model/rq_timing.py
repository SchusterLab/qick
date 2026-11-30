"""Cycle-exact timing model of the RISC-Q core without predictors (pluginsNoPredict),
on the conductor bench's memories (one-cycle instruction and data RAM, register block
answering one cycle after the request, RES_WAIT holding its answer until the result is
valid). An RV32I + Zmmul (+ Zicsr reads of the few CSRs used) instruction-set simulator
with a per-instruction cost:

  every instruction                     1 clock in execute
  load or store                         + (response clock - request clock); 1 for RAM
  multiply (mul, mulh, mulhsu, mulhu)   + 3
  taken branch, jal, jalr               + 5 (redirect at the stage after execute,
                                          refetch through the 6-stage pipeline)
  rs1 or rs2 field equal to the         + 1 when that instruction is a load, shift,
  previous instruction's rd (not x0;
  the fields are compared even where
  they hold immediate bits)    slt/sltu(i), xor/or/and(i), multiply or CSR
                                          (the core forwards only add-class results at
                                          distance 1: aluFastAddOnly); not after a
                                          jal/jalr, whose refetch hides it

Execute-entry clock of instruction i: E[i] = E[i-1] + cost[i-1] + bubble[i]. A load or
store is presented on the data bus in its first execute clock. The model is checked
against the RTL by check_rq.py (every data-bus request clock must agree).
"""
import struct

MASK = 0xffffffff
FIRST_EXEC = 9   # bench clock at which the first instruction is in execute (reset released at 5)


def sx(v, b):
    v &= (1 << b) - 1
    return v - (1 << b) if v >> (b - 1) else v


class Model:
    # costs (clocks), see the module docstring
    MEM_EXTRA = 1          # one-cycle RAM: response the clock after the request
    MUL_EXTRA = 3
    TAKEN_EXTRA = 5
    EXPENSIVE_BUBBLE = 1

    def __init__(self, image_words, base=0x80000000, results=None, mode=0):
        self.mem = {}
        for i, w in enumerate(image_words):
            self.mem[base + 4 * i] = w
        self.x = [0] * 32
        self.pc = base
        self.results = list(results or [])  # clocks (from the RTL log) when results become valid, values
        self.res_valid_from = None
        self.res_val = 0
        self.mode = mode
        self.cmd_t = 0
        self.trace = []    # (clock, we, addr, wdata) for every data-bus request
        self.retire = []   # (clock leaving execute, pc)
        self.cmds = []
        self.done = None

    # ---------------------------------------------------------------- memory
    def rd32(self, a):
        return self.mem.get(a & ~3, 0)

    def wr(self, a, v, be):
        w = self.rd32(a)
        for b in range(4):
            if be >> b & 1:
                w = (w & ~(0xff << 8 * b)) | (v & (0xff << 8 * b))
        self.mem[a & ~3] = w & MASK

    def io_read(self, a, clk):
        """returns (value, response clock)"""
        off = a & 0x1f
        valid = self.res_valid_from is not None and clk >= self.res_valid_from
        if off == 0x00:
            return ((1 << 31) if valid else 0) | (self.res_val if valid else 0), clk + 1
        if off == 0x04:
            if valid:
                return self.res_val, clk + 1
            if self.res_valid_from is None:
                raise RuntimeError("RES_WAIT with no result pending")
            return self.res_val, self.res_valid_from + 1
        if off == 0x08:
            return clk & MASK, clk + 1   # bench: time counter = clocks since reset (offset fitted)
        if off == 0x18:
            return self.mode, clk + 1
        return 0, clk + 1

    def io_write(self, a, v, clk):
        off = a & 0x1f
        if off == 0x0c:
            self.cmd_t = v
        elif off == 0x10:
            self.cmds.append((clk, v, self.cmd_t))
        elif off == 0x14:
            self.res_valid_from = None
            if self.results:
                t, val = self.results.pop(0)
                self.pending = (t, val)
                self.res_valid_from, self.res_val = t, val
        elif off == 0x1c:
            self.done = clk

    # ---------------------------------------------------------------- run
    def run(self, start_clk, max_insn=5_000_000, time_offset=0):
        self.time_offset = time_offset
        E = start_clk
        prev_rd, prev_exp = 0, False
        n = 0
        while self.done is None and n < max_insn:
            n += 1
            pc = self.pc
            ins = self.rd32(pc)
            op = ins & 0x7f
            rd = (ins >> 7) & 31
            f3 = (ins >> 12) & 7
            rs1 = (ins >> 15) & 31
            rs2 = (ins >> 20) & 31
            f7 = ins >> 25
            x = self.x
            # The interlock compares the rs1 and rs2 FIELDS of every instruction, whether
            # or not the instruction reads them (RegFilePlugin `deps`): an I-, U- or J-type
            # whose immediate bits equal the previous rd also waits.
            reads = [rs1, rs2]
            if prev_exp and prev_rd != 0 and prev_rd in reads:
                E += self.EXPENSIVE_BUBBLE
            a, b = x[rs1], x[rs2]
            npc = (pc + 4) & MASK
            cost = 1
            wr = None
            exp = False
            taken = False
            if op == 0x37:                                   # lui
                wr = ins & 0xfffff000
            elif op == 0x17:                                 # auipc
                wr = (pc + (ins & 0xfffff000)) & MASK
            elif op == 0x6f:                                 # jal
                imm = sx(((ins >> 31) << 20) | (((ins >> 12) & 0xff) << 12) |
                         (((ins >> 20) & 1) << 11) | (((ins >> 21) & 0x3ff) << 1), 21)
                wr = npc
                npc = (pc + imm) & MASK
                cost += self.TAKEN_EXTRA; taken = True
                exp = True
            elif op == 0x67:                                 # jalr
                wr = npc
                npc = (a + sx(ins >> 20, 12)) & ~1 & MASK
                cost += self.TAKEN_EXTRA; taken = True
                exp = True
            elif op == 0x63:                                 # branches
                imm = sx(((ins >> 31) << 12) | (((ins >> 7) & 1) << 11) |
                         (((ins >> 25) & 0x3f) << 5) | (((ins >> 8) & 0xf) << 1), 13)
                sa, sb = sx(a, 32), sx(b, 32)
                t = {0: a == b, 1: a != b, 4: sa < sb, 5: sa >= sb, 6: a < b, 7: a >= b}[f3]
                if t:
                    npc = (pc + imm) & MASK
                    cost += self.TAKEN_EXTRA; taken = True
            elif op == 0x03:                                 # loads
                addr = (a + sx(ins >> 20, 12)) & MASK
                self.trace.append((E, 0, addr & ~3, 0))
                if addr >> 28 == 0x1:
                    w, rsp = self.io_read(addr, E)
                else:
                    w, rsp = self.rd32(addr), E + self.MEM_EXTRA
                sh = (addr & 3) * 8
                v = (w >> sh) & MASK
                wr = {0: sx(v, 8) & MASK, 1: sx(v, 16) & MASK, 2: v, 4: v & 0xff, 5: v & 0xffff}[f3]
                cost += rsp - E
                exp = True
            elif op == 0x23:                                 # stores
                imm = sx(((ins >> 25) << 5) | ((ins >> 7) & 31), 12)
                addr = (a + imm) & MASK
                size = {0: 1, 1: 3, 2: 15}[f3]
                be = (size << (addr & 3)) & 15
                data = (b << (8 * (addr & 3))) & MASK
                self.trace.append((E, 1, addr & ~3, data))
                if addr >> 28 == 0x1:
                    self.io_write(addr, b, E)
                elif addr >> 28 == 0x8:
                    self.wr(addr, data, be)
                cost += self.MEM_EXTRA
            elif op == 0x13 or op == 0x33:                   # ALU
                if op == 0x13:
                    bb = sx(ins >> 20, 12) & MASK
                    sub = False
                else:
                    bb = b
                    sub = f7 == 0x20
                sh = bb & 31
                if op == 0x33 and f7 == 1:                   # multiply group
                    sa, sb = sx(a, 32), sx(b, 32)
                    if f3 == 0:
                        wr = (a * b) & MASK
                    elif f3 == 1:
                        wr = ((sa * sb) >> 32) & MASK
                    elif f3 == 2:
                        wr = ((sa * b) >> 32) & MASK
                    elif f3 == 3:
                        wr = ((a * b) >> 32) & MASK
                    else:
                        raise RuntimeError("divide on a core without one at %08x" % pc)
                    cost += self.MUL_EXTRA
                    exp = True
                elif f3 == 0:
                    wr = (a - bb if sub else a + bb) & MASK
                elif f3 == 1:
                    wr = (a << sh) & MASK
                    exp = True
                elif f3 == 2:
                    wr = int(sx(a, 32) < sx(bb, 32)); exp = True
                elif f3 == 3:
                    wr = int(a < bb); exp = True
                elif f3 == 4:
                    wr = a ^ bb; exp = True
                elif f3 == 5:
                    if (ins >> 30) & 1:
                        wr = (sx(a, 32) >> sh) & MASK
                    else:
                        wr = a >> sh
                    exp = True
                elif f3 == 6:
                    wr = a | bb; exp = True
                elif f3 == 7:
                    wr = a & bb; exp = True
            elif op == 0x0f:                                 # fence
                pass
            elif op == 0x73:                                 # csr: reads give 0 here
                if f3:
                    wr = 0
                    exp = True
                else:
                    raise RuntimeError("ecall/ebreak/mret at %08x" % pc)
            else:
                raise RuntimeError("illegal %08x at %08x" % (ins, pc))
            if wr is not None and rd:
                x[rd] = wr & MASK
            # after a redirect the refetch hides any interlock
            prev_rd, prev_exp = (rd if wr is not None else 0), exp and not taken
            self.retire.append((E + cost - 1 - (self.TAKEN_EXTRA if taken else 0), pc))
            self.pc = npc
            E += cost
        return E


def load_hex(path):
    return [int(l, 16) for l in open(path) if l.strip()]
