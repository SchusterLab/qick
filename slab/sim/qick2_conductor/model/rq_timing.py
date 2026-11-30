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

    FIRST_EXEC = FIRST_EXEC
    RSP_DELAY = 0          # clocks added after the response (RSP_REG: 1)
    IO_DELAY = 0           # clocks between the request and the register block seeing it (REQ_REG: 1)
    FWD_ADD = True         # add-class results forwarded at distance 1 (aluFastAddOnly)
    EXT = False            # Zicond/Zbs/Zbb (BitExtPlugin): results not forwarded at distance 1

    @classmethod
    def for_config(cls, cfg):
        """A model class for one generated configuration (conductor/ConductorGen.scala)."""
        attrs = dict(VARIANTS.get(cfg, {}))
        return type("Model_" + cfg, (cls,), attrs)

    def __init__(self, image_words, base=0x80000000, results=None, mode=0):
        self.helper_mask, self.helper_lut, self.helper_lut_a = 0, [0] * 256, 0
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

    def helper_read(self, off, clk):
        """q2_helper.sv (at 0x1000_0100): the decoders see the bits and the mask at arrival"""
        vf = self.res_valid_from
        valid = vf is not None and clk >= vf
        bits, m = self.res_val & 0xff, self.helper_mask
        px, k = 0, 0
        for i in range(8):
            if m >> i & 1:
                px |= (bits >> i & 1) << k
                k += 1
        pc, pm = bin(bits & m).count("1"), bin(m).count("1")
        if off == 0x00:
            return ((1 << 31) | bits) if valid else 0, clk + 1
        if off == 0x08:
            return m, clk + 1
        if off == 0x28:
            return clk & MASK, clk + 1
        if off in (0x04, 0x0C, 0x10, 0x14):
            if vf is None:
                raise RuntimeError("helper wait with no result pending")
            ready = vf + (1 if off == 0x14 else 0)
            rsp = max(clk, ready) + 1
            v = {0x04: bits, 0x0C: px,
                 0x10: (int(pc > pm // 2) << 31) | ((pc & 1) << 30) | (pc << 24) | px,
                 0x14: self.helper_lut[px]}[off]
            return v, rsp
        return 0, clk + 1

    def helper_write(self, off, v, clk):
        if off == 0x08:
            self.helper_mask = v & 0xff
        elif off == 0x18:
            self.helper_lut_a = v & 0xff
        elif off == 0x1C:
            self.helper_lut[self.helper_lut_a] = v & MASK
            self.helper_lut_a = (self.helper_lut_a + 1) & 0xff
        elif off == 0x20:
            self.res_valid_from = None
        elif off == 0x24:
            raise RuntimeError("WAIT_UNTIL not modelled")

    def io_read(self, a, clk):
        """returns (value, response clock)"""
        if a & 0x100:
            return self.helper_read(a & 0x3f, clk)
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
        if a & 0x100:
            return self.helper_write(a & 0x3f, v, clk)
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
            ext = self.bitext(ins, op, f3, f7, a, b) if self.EXT and op in (0x13, 0x33) else None
            if op == 0x37:                                   # lui
                wr = ins & 0xfffff000
                exp = not self.FWD_ADD
            elif op == 0x17:                                 # auipc
                wr = (pc + (ins & 0xfffff000)) & MASK
                exp = not self.FWD_ADD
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
                    w, rsp = self.io_read(addr, E + self.IO_DELAY)
                    rsp += self.RSP_DELAY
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
                    self.io_write(addr, b, E + self.IO_DELAY)
                elif addr >> 28 == 0x8:
                    self.wr(addr, data, be)
                cost += self.MEM_EXTRA
            elif ext is not None:                            # Zicond/Zbs/Zbb
                wr = ext
                exp = True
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
                    exp = not self.FWD_ADD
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


def _clz(v):
    return 32 - v.bit_length()


def _bitext(ins, op, f3, f7, a, b):
    """Zicond, Zbs and Zbb (RV32) result, or None when ins is none of them."""
    rs2f = (ins >> 20) & 31
    sh_i, sh_r = rs2f, b & 31
    if op == 0x33:
        if f7 == 0x07 and f3 == 5:
            return 0 if b == 0 else a
        if f7 == 0x07 and f3 == 7:
            return 0 if b != 0 else a
        if f7 == 0x24 and f3 == 1:
            return a & ~(1 << sh_r) & MASK
        if f7 == 0x14 and f3 == 1:
            return a | (1 << sh_r)
        if f7 == 0x34 and f3 == 1:
            return a ^ (1 << sh_r)
        if f7 == 0x24 and f3 == 5:
            return (a >> sh_r) & 1
        if f7 == 0x20 and f3 == 7:
            return a & ~b & MASK
        if f7 == 0x20 and f3 == 6:
            return (a | ~b) & MASK
        if f7 == 0x20 and f3 == 4:
            return ~(a ^ b) & MASK
        if f7 == 0x05:
            sa, sb = sx(a, 32), sx(b, 32)
            return {6: a if sa >= sb else b, 7: a if a >= b else b,
                    4: a if sa < sb else b, 5: a if a < b else b}.get(f3)
        if f7 == 0x04 and f3 == 4 and rs2f == 0:
            return a & 0xffff
        if f7 == 0x30 and f3 == 1:
            return ((a << sh_r) | (a >> (32 - sh_r))) & MASK if sh_r else a
        if f7 == 0x30 and f3 == 5:
            return ((a >> sh_r) | (a << (32 - sh_r))) & MASK if sh_r else a
        return None
    # OP-IMM
    if f3 == 1 and f7 == 0x24:
        return a & ~(1 << sh_i) & MASK
    if f3 == 1 and f7 == 0x14:
        return a | (1 << sh_i)
    if f3 == 1 and f7 == 0x34:
        return a ^ (1 << sh_i)
    if f3 == 5 and f7 == 0x24:
        return (a >> sh_i) & 1
    if f3 == 1 and f7 == 0x30:
        if rs2f == 0:
            return _clz(a)
        if rs2f == 1:
            return 32 if a == 0 else (a & -a).bit_length() - 1
        if rs2f == 2:
            return bin(a).count("1")
        if rs2f == 4:
            return sx(a, 8) & MASK
        if rs2f == 5:
            return sx(a, 16) & MASK
    if f3 == 5 and f7 == 0x30:
        return ((a >> sh_i) | (a << (32 - sh_i))) & MASK if sh_i else a
    if f3 == 5 and (ins >> 20) == 0x287:
        return sum((0xff if (a >> 8 * i) & 0xff else 0) << 8 * i for i in range(4))
    if f3 == 5 and (ins >> 20) == 0x698:
        return int.from_bytes(a.to_bytes(4, "little"), "big")
    return None


Model.bitext = staticmethod(_bitext)

# Measured differences of the generated variants from rq_nopred_mul (all without predictors);
# each checked against the RTL by check_rq.py.
VARIANTS = {
    "rq_nopred_mul": {},
    "rq_np_mulreg": {"MUL_EXTRA": 4},
    "rq_np_nofwd": {"FWD_ADD": False},
    "rq_np_nofwd_mulreg": {"FWD_ADD": False, "MUL_EXTRA": 4},
    "rq_np_short": {"FIRST_EXEC": 8, "TAKEN_EXTRA": 4},   # executeAt 3: one stage less to refetch
    "rq_np_ext": {"EXT": True},
    "rq_np_ext_mulreg": {"EXT": True, "MUL_EXTRA": 4},
    "rq_np_zicond_mulreg": {"EXT": True, "MUL_EXTRA": 4},
    "rq_np_zicond_mulreg_rr": {"EXT": True, "MUL_EXTRA": 4, "MEM_EXTRA": 2, "IO_DELAY": 1},
    # _rrr: request and read data both registered in the harness: every access + 2
    "rq_np_mulreg_rrr": {"MUL_EXTRA": 4, "MEM_EXTRA": 3, "IO_DELAY": 1, "RSP_DELAY": 1},
    "rq_np_zicond_mulreg_rrr": {"EXT": True, "MUL_EXTRA": 4, "MEM_EXTRA": 3, "IO_DELAY": 1, "RSP_DELAY": 1},
    # _rr: the harness registers the data request (cond_sys REQ_REG): every access + 1
    "rq_np_mulreg_rr": {"MUL_EXTRA": 4, "MEM_EXTRA": 2, "IO_DELAY": 1},
    "rq_np_ext_mulreg_rr": {"EXT": True, "MUL_EXTRA": 4, "MEM_EXTRA": 2, "IO_DELAY": 1},
    "rq_np_zicond": {"EXT": True},
    "rq_np_zbs": {"EXT": True},
    "rq_np_zbb": {"EXT": True},
}


def load_hex(path):
    return [int(l, 16) for l in open(path) if l.strip()]
