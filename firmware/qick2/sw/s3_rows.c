/* Row-table sweep, averaged per row: every row names its own drive block, slot values and
   readout time, so one run can interleave different pulse sequences (envelope shapes, DRAG
   pairs, virtual-Z phases, chirps, reference rows). Host side qick.qick2.rows.RowSweep;
   board tests q2t11_envelopes, q2t12_chirp, q2t13_frames.

   Each shot: (row flags) both drive frames set to 0, the row's drive slots written, the row's
   drive block at the shot's time T (none when the block is negative), the readout block at
   T + D (D: the row's, made even), and an averaged window (template TPL, tag = row p) WOFF
   after the readout's start; the averager (q2_avg) adds the window's trace to row p.

   Order: REPS repetitions (round robin, so slow drifts spread evenly over the rows); in each,
   rows 0..NROWS-1; in each row, SHOTS shots back to back. Shot k (counted over the whole run)
   is at T0 + k PERIOD; T0 = the time read at the start + LEAD, rounded up to a multiple of
   2^ALIGN (so that the absolute sample count of every shot is the same modulo 16 x 2^ALIGN
   when PERIOD is a multiple of 2^ALIGN too: a frequency ramp's frame update then repeats
   exactly from shot to shot). MARK carries T0 first, then the number of shots at the end.

   Slot rule (as s3_sweep.c): a shot's slot and frame writes are made only once the previous
   shot's last start (its readout's) has passed, so a conductor running ahead never changes
   the values of a queued shot; the same wait bounds every queue.

   MODE: unused (the blocks are in the parameter block).
   Parameter block (Q2_PARAMS, int32):
     P[0] NROWS (1..60)  P[1] SHOTS  P[2] REPS  P[3] PERIOD (G)  P[4] WOFF (G, even)
     P[5] LEAD (G)  P[6] drive tone  P[7] readout tone  P[8] readout target  P[9] RGAIN
     P[10] readout block  P[11] ALIGN (bits, 1..20)  P[12..15] reserved
     row p at P[16 + 6 p]: [0] bits 15:0 drive block (0xFFFF: no drive), bits 23:16 flags (bits
     0..3: write drive slot 0..3, bit 4: set both drive frames to 0), bits 31:24 window template;
     [1] D (G); [2..5] slot 0..3 values. (The stack shares the top 2 KB with the parameter block:
     16 + 6 x 60 words leave it 352 bytes.) */
#include "qick2.h"
#include "q2_build.h"

#define NHDR 16
#define ROWW 6
#define MAXROWS 60

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t nrows = (uint32_t)P[0], shots = (uint32_t)P[1], reps = (uint32_t)P[2];
  uint64_t period = (uint32_t)P[3], woff = (uint32_t)P[4], lead = (uint32_t)P[5];
  uint32_t tdrv = (uint32_t)P[6], tro = (uint32_t)P[7], ro = (uint32_t)P[8];
  int32_t rgain = P[9];
  uint32_t br = (uint32_t)P[10], al = (uint32_t)P[11];
  if (nrows > MAXROWS) nrows = MAXROWS;
  if (al < 1) al = 1;
  if (al > 20) al = 20;
  uint64_t amask = (1ull << al) - 1;
  uint64_t T0 = (q2_time() + lead + amask) & ~amask;
  q2_mark((uint32_t)T0);
  q2_slot(tro, 0, rgain);              /* before any shot: no iteration of the readout is queued */
  uint64_t k = 0, prev = 0;
  for (uint32_t r = 0; r < reps; r++) {
    for (uint32_t p = 0; p < nrows; p++) {
      volatile int32_t *R = P + NHDR + ROWW * p;
      uint32_t w0 = (uint32_t)R[0];
      uint32_t bd = w0 & 0xffff, fl = (w0 >> 16) & 0xff, tpl = w0 >> 24;
      uint64_t D = ((uint64_t)(uint32_t)R[1] + 1) & ~1ull;
      for (uint32_t s = 0; s < shots; s++) {
        uint64_t T = T0 + k * period;
        while (q2_time() < prev) {
        }
        if (fl & 16) {
          q2_push(tdrv, Q2_OP_FRAME, 0, 0, 0);
          q2_push(tdrv, Q2_OP_FRAME, 1, 0, 0);
        }
        for (uint32_t i = 0; i < 4; i++)
          if (fl & (1u << i)) q2_slot(tdrv, i, R[2 + i]);
        if (bd != 0xffff) q2_start_at(tdrv, bd, T + Q2_PLAYER_OFFSET);
        q2_start_at(tro, br, T + D + Q2_PLAYER_OFFSET);
        q2_avg_window(ro, tpl, T + D + woff, 0, p);
        prev = T + D;
        k++;
      }
    }
  }
  q2_mark((uint32_t)k);
  return 0;
}
