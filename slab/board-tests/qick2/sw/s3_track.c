/* Ramsey probes back to back with estimates that steer the next pulses (board test q2t28_track; images with [player] bits = true: the second
   threshold, slab/notes/qick2-bits.md).

   Row p = s mod NROWS: ROW[p] = drive block | first pulse block of the reset << 8 | F << 12 | L << 14, D[p] (G, even). Shot s at T:
     slot 0 of the drive tone = FBASE + acc (a frequency word), slot 1 = FPLUS if llr >= 0, else FMINUS; the drive block at T;
     rounds j = 0, 1, .. at R = T + D + j RSPACE: the readout block, and a window at R + WOFF with two bits, as s3_until.c:
       bit 0 (I >= the template's threshold) = 0: clearly g: the rounds end; both 1: excited: one of the NPULSE pulse blocks from PULSE0 on at
       R + DECIDE, in turn from the row's first one; bit 1 (I >= THR2) alone cannot be; after MAXR rounds the shot ends in any case.
     Bit 1 of round 0 is the shot's outcome o. If the shot before ended in g, it moves the estimates:
       F = 1: acc += o ? FGAIN : -FGAIN, F = 2: the opposite; then |acc| <= FMAX;
       L = 1: llr += o ? LGAIN : -LGAIN, L = 2: the opposite; then |llr| <= LMAX.
   The next shot is REST after the last readout's start (REST > DECIDE + the time for the arithmetic and the commands).
   Log: one 16-bit word per shot from byte LOG of the RAM on: o << 15 | bit 0 of round 0 << 14 | pulse blocks played << 6 | rounds (63: gave up); then,
   at the next multiple of 4, acc and llr.
   Results beyond the readout's FIFO (1024) are lost to the PS and set its LOST flag; the bits and the log do not need it.
   MARK: T0; at the end 0x80000000 | the number of shots.
   Tag: LAST | second bit to bit 1 | p << 4.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] REST (G, even)  P[2] LEAD (G)  P[3] WOFF (G, even)  P[4] drive tone  P[5] readout tone  P[6] readout target
     P[7] readout block  P[8] MAXR (1..62)  P[9] LOG  P[10] FBASE  P[11] RSPACE (even)  P[12] NROWS (1..20)  P[13] template  P[14] DECIDE (even)
     P[15] NPULSE  P[16] PULSE0  P[17] acc at the start  P[18] FGAIN  P[19] FMAX  P[20] FPLUS  P[21] FMINUS  P[22] LGAIN  P[23] LMAX
     P[24 + 2 p] ROW[p]  P[25 + 2 p] D[p] */
#include "qick2.h"
#include "q2_build.h"

static inline int32_t move(int32_t v, uint32_t how, uint32_t o, int32_t gain, int32_t max) {
  if (!how) return v;
  v += (how == 1u) == (o != 0u) ? gain : -gain;
  return v > max ? max : v < -max ? -max : v;
}

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], rest = (uint32_t)P[1], woff = (uint32_t)P[3], drive = (uint32_t)P[4], read = (uint32_t)P[5];
  uint32_t ro = (uint32_t)P[6], rblock = (uint32_t)P[7], maxr = (uint32_t)P[8], rspace = (uint32_t)P[11], nrows = (uint32_t)P[12];
  uint32_t tpl = (uint32_t)P[13], decide = (uint32_t)P[14], npulse = (uint32_t)P[15], pulse0 = (uint32_t)P[16], p = 0, good = 0;
  uint32_t fbase = (uint32_t)P[10], fplus = (uint32_t)P[20], fminus = (uint32_t)P[21];
  int32_t acc = P[17], fgain = P[18], fmax = P[19], lgain = P[22], lmax = P[23], llr = 0;
  volatile uint16_t *log = (volatile uint16_t *)(0x80000000u + (uint32_t)P[9]);
  uint64_t lead = (uint32_t)P[2];
  uint64_t T = (q2_time() + lead + 1000) & ~1ull;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < n; s++) {
    uint32_t row = (uint32_t)P[24 + 2 * p], k = row >> 8 & 15, j = 0, kicks = 0, first = 0, clear;
    uint64_t R = T + (uint32_t)P[25 + 2 * p];
    uint32_t tag = Q2_TAG_LAST | Q2_TAG_BIT2(1) | p << 4;
    q2_slot(drive, 0, (int32_t)(fbase + (uint32_t)acc));
    q2_slot(drive, 1, (int32_t)(llr >= 0 ? fplus : fminus));
    q2_start_at(drive, row & 255, T + Q2_PLAYER_OFFSET);
    for (;;) {
      q2_start_at(read, rblock, R + Q2_PLAYER_OFFSET);
      q2_window(ro, tpl, R + woff, 0, tag);
      uint32_t r = q2_wait_result();
      q2_ack();
      if ((r & 3u) == 3u) {
        q2_start_at(drive, pulse0 + k, R + decide + Q2_PLAYER_OFFSET);
        kicks++;
        if (++k == npulse) k = 0;
      }
      if (!j) first = r;
      clear = !(r & 1u);
      if (++j == maxr || clear) break;
      R += rspace;
    }
    uint32_t o = first >> 1 & 1u;
    if (good) {
      acc = move(acc, row >> 12 & 3u, o, fgain, fmax);
      llr = move(llr, row >> 14 & 3u, o, lgain, lmax);
    }
    good = clear;
    *log++ = (uint16_t)(o << 15 | (first & 1u) << 14 | kicks << 6 | (clear ? j : 63u));
    T = R + rest;
    if (++p == nrows) p = 0;
  }
  if (n & 1u) *log++ = 0;
  *(volatile int32_t *)log = acc;
  *(volatile int32_t *)(log + 2) = llr;
  q2_mark(0x80000000u | n);
  return 0;
}
