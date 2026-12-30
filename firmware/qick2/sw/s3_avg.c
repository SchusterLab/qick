/* Averaged trace against a parameter (firmware/qick2/sim/run_core.py, case "avg"; board test
   q2t05_avg): the conductor sweeps one parameter over NROWS values, one shot per value in
   turn, and repeats the sweep REPS times (round robin), so slow drifts spread evenly over the
   rows. Each shot plays the readout tone with the row's gain and opens an averaged window
   (q2_avg_window: tag = row p) on it; the averager (q2_avg) adds the window's trace to row p.
   Per-parameter averaging inside one sweep (several shots of a row in a row) is the same loop
   with the shot index divided instead of taken modulo.

   Each repetition also runs one feedback round around its averaged shots, to show that they
   do not disturb a result word: a first window (Q2_TAG_BIT | 1: bit 1, more to come) on a
   pulse of gain FBG, then the sweep's averaged windows (rows 0..NROWS-1, tag = p, so p[3:0]
   names bits 0..NROWS-1), then a last window (Q2_TAG_LAST, bit 0) on a pulse of gain 0. The
   conductor waits for the word and writes it to MARK, so the PS (or the bench) sees it: bit 1
   must be the first window's bit, whatever the averaged windows' bits were.

   Each repetition takes its times from its own start time T0 (read after the previous
   repetition's result word, plus LEAD, made even so that every window starts on an R edge):
   shot k at T0 + k PERIOD (k counts the repetition's shots, the feedback ones included), its
   window WOFF after the pulse's start. MARK first carries the first repetition's T0.

   MODE (from the PS): [7:0] block of the readout tone (one pulse, gain from slot 0),
   [15:8] NROWS (0: 4), [23:16] REPS (0: 3), [30:24] readout tone + 1 (0: READ), [31] use the parameter block (else the defaults):
     P[0..15] gain per row, P[16] PERIOD, P[17] WOFF, P[18] FBG (G cycles, gains as the slot).
   Readout templates (the PS writes them): 0 the feedback window (trace off), 1 the averaged
   window (trace on, a threshold no shot reaches, so its bit is 0). */
#include "qick2.h"
#include "q2_build.h"

#ifndef READ
#define READ Q2_DEF_READ
#endif
#ifndef RO
#define RO Q2_DEF_AVG_RO
#endif
#define LEAD   1000  /* G cycles from the time read to the repetition's first shot */
#define PERIOD 400
#define WOFF   (Q2_DAC_LATENCY + 16)
#define FBG    20000

static const int32_t GAIN[4] = {6000, 12000, 18000, 24000};

/* One shot at system time T with the row's gain. q2_slot is seen by the iterations the player
   enters from then on, and the player enters an iteration shortly before it plays: so the
   gain of shot k is written only once shot k - 1's start time (prev) has passed, else a
   conductor running ahead would give every queued shot the last gain written. */
static uint64_t shot(uint32_t tone, uint64_t T, uint64_t prev, uint32_t br, int32_t gain) {
  while (q2_time() < prev) {
  }
  q2_slot(tone, 0, gain);
  q2_start_at(tone, br, T + Q2_PLAYER_OFFSET);
  return T;
}

int main(void) {
  uint32_t mode = q2_mode();
  uint32_t br = mode & 0xff;
  uint32_t nrows = (mode >> 8) & 0xff, reps = (mode >> 16) & 0xff;
  if (!nrows) nrows = 4;
  if (!reps) reps = 3;
  uint32_t tone = (mode >> 24) & 0x7f;
  tone = tone ? tone - 1 : READ;
  int use_p = (mode >> 31) & 1;
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t period = use_p ? (uint32_t)P[16] : PERIOD;
  uint32_t woff = use_p ? (uint32_t)P[17] : WOFF;
  int32_t fbg = use_p ? P[18] : FBG;
  for (uint32_t r = 0; r < reps; r++) {
    uint64_t T0 = (q2_time() + LEAD) & ~1ull;
    uint64_t k = 0;
    if (r == 0) q2_mark((uint32_t)T0);
    uint64_t T = shot(tone, T0 + (k++) * period, 0, br, fbg);
    q2_window(RO, 0, T + woff, 0, Q2_TAG_BIT | 1);            /* feedback: bit 1, more to come */
    for (uint32_t p = 0; p < nrows; p++) {
      T = shot(tone, T0 + (k++) * period, T, br, use_p ? P[p & 15] : GAIN[p & 3]);
      q2_avg_window(RO, 1, T + woff, 0, p);                    /* averaged: row p */
    }
    T = shot(tone, T0 + (k++) * period, T, br, 0);
    q2_window(RO, 0, T + woff, 0, Q2_TAG_LAST | 0);            /* feedback: bit 0, word complete */
    uint32_t w = q2_wait_result();
    q2_ack();
    q2_mark(w);
  }
  return 0;
}
