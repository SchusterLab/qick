/* Single shots with measurement-based feedback (active reset, conditional pulses): host side
   qick.qick2.rows.Shots; board test q2t14_reset. Unlike s3_reset.c (tones fixed at build
   time from channel 0, at most 255 rounds), the tones, blocks and every time come from the
   parameter block, and a shot can hold several readout rounds.

   Shot k at T = T0 + k PERIOD (T0 = time read at the start + LEAD, even), row p = k mod NROWS:
     drive slot 0 = PGAIN[p]; the prep block at T (unless PGAIN[p] is 0 or there is none);
     then NROUNDS readout rounds, round j at Tr = T + TPRE + j RSPACE: the readout block at Tr,
     a window (template 0, tag = TAG_LAST | p << 8 | j << 4: its bit is bit 0 of the result
     word) WOFF after Tr; the conductor waits for the result word and, when FBMASK bit j is
     set and the bit equals FBPOL bit j, starts the feedback block at Tr + TFB.
   Every time is fixed in advance, so outputs do not depend on the conductor's speed and an
   emulator predicts them exactly: a result that comes too late for Tr + TFB shows up as a late
   flag of the drive tone's player, not as a shifted pulse. Each window's result (I, Q, bit, tag)
   also goes to the readout's result FIFO for the PS: NSHOTS x NROUNDS must fit in it.

   Slot rule: shot k's slot write waits until shot k - 1's last start time has passed.
   MODE: unused.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] PERIOD (G)  P[2] WOFF (G, even)  P[3] LEAD (G)  P[4] drive tone
     P[5] readout tone  P[6] readout target  P[7] RGAIN  P[8] readout block
     P[9] prep block (< 0: none)  P[10] feedback block  P[11] TPRE (G, even)  P[12] RSPACE (G, even)
     P[13] NROUNDS (1..15)  P[14] FBMASK  P[15] FBPOL  P[16] TFB (G)  P[17] NROWS (1..32)
     P[18..23] reserved  P[24 + p] PGAIN[p]. */
#include "qick2.h"
#include "q2_build.h"

#define NHDR 24
#define MAXROWS 32

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t nshots = (uint32_t)P[0];
  uint64_t period = (uint32_t)P[1], woff = (uint32_t)P[2], lead = (uint32_t)P[3];
  uint32_t tdrv = (uint32_t)P[4], tro = (uint32_t)P[5], ro = (uint32_t)P[6];
  int32_t rgain = P[7], bprep = P[9];
  uint32_t br = (uint32_t)P[8], bfb = (uint32_t)P[10];
  uint64_t tpre = (uint32_t)P[11], rspace = (uint32_t)P[12];
  uint32_t nrounds = (uint32_t)P[13], fbmask = (uint32_t)P[14], fbpol = (uint32_t)P[15];
  uint64_t tfb = (uint32_t)P[16];
  uint32_t nrows = (uint32_t)P[17];
  if (nrows < 1) nrows = 1;
  if (nrows > MAXROWS) nrows = MAXROWS;
  if (nrounds < 1) nrounds = 1;
  if (nrounds > 15) nrounds = 15;
  uint64_t T0 = (q2_time() + lead) & ~1ull;
  q2_mark((uint32_t)T0);
  q2_slot(tro, 0, rgain);
  uint64_t prev = 0;
  uint32_t p = 0;
  for (uint32_t k = 0; k < nshots; k++) {
    uint64_t T = T0 + (uint64_t)k * period;
    int32_t g = P[NHDR + p];
    while (q2_time() < prev) {
    }
    q2_slot(tdrv, 0, g);
    if (bprep >= 0 && g != 0) q2_start_at(tdrv, (uint32_t)bprep, T + Q2_PLAYER_OFFSET);
    for (uint32_t j = 0; j < nrounds; j++) {
      uint64_t Tr = T + tpre + j * rspace;
      q2_start_at(tro, br, Tr + Q2_PLAYER_OFFSET);
      q2_window(ro, 0, Tr + woff, 0, Q2_TAG_LAST | (p << 8) | (j << 4));
      uint32_t r = q2_wait_result();
      q2_ack();
      prev = Tr;
      if ((fbmask >> j) & 1) {
        if ((r & 1) == ((fbpol >> j) & 1)) q2_start_at(tdrv, bfb, Tr + tfb + Q2_PLAYER_OFFSET);
        prev = Tr + tfb;
      }
    }
    if (++p == nrows) p = 0;
  }
  q2_mark(nshots);
  return 0;
}
