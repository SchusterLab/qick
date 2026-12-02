/* Step-3 feedback program (firmware/qick2/sim/run_core.py, case "loop"; board test q2t04):
   active reset in its simplest form. Each round plays a readout pulse, integrates it with a
   readout window, waits for the window's bit, and plays the drive pulse ("pi pulse") only
   when the bit is 1. In simulation the DAC is looped back into the ADC, so the bit depends on
   the readout pulse's amplitude, which this program steps through GAIN[] (pulse and no pulse);
   on the fridge the bit is the measured state.

   Every time is fixed in advance from one start time T0: round i at T0 + i PERIOD, its
   conditional pulse TFB after the round's start whether or not it is played. So the outputs
   do not depend on how fast the conductor runs, an emulator predicts them exactly, and a
   result that comes too late for TFB shows up as a late flag of the drive tone's player
   (the strict-timing rule), not as a shifted pulse.

   MODE (from the PS): [7:0] block of the drive tone, [15:8] block of the readout tone,
   [23:16] rounds (0: 8), [31] use the parameter block (else the defaults below):
     P[0..7] readout-pulse gain per round (cycled), P[8] WOFF, P[9] TFB, P[10] PERIOD (G cycles).
   Template 0 of the readout is the window (the PS writes it: frequency, phase, length,
   threshold). Tone and readout indices come from the build's q2_build.h (-I the build
   directory). */
#include "qick2.h"
#include "q2_build.h"

#ifndef DRIVE
#define DRIVE Q2_TONE_Q0_DRIVE
#endif
#ifndef READ
#define READ Q2_TONE_Q0_READOUT
#endif
#ifndef RO
#define RO Q2_RO_RO0
#endif
#define LEAD   400   /* G cycles from the first time read to round 0 */
/* defaults (the simulation's loopback): */
#define PERIOD 600   /* G cycles per round (1.0 us) */
#define WOFF   (Q2_DAC_LATENCY + 16)   /* window start after the readout pulse's start */
#ifdef Q2_S3_TFB
#define TFB    Q2_S3_TFB   /* conditional pulse after the round's start: window end (WOFF + 32) + feedback (per conductor clock) */
#else
#define TFB    248   /* conditional pulse after the round's start: window end (WOFF + 32) + feedback */
#endif

static const int32_t GAIN[8] = {20000, 0, 20000, 20000, 0, 0, 20000, 0};

int main(void) {
  uint32_t mode = q2_mode();
  uint32_t bd = mode & 0xff, br = (mode >> 8) & 0xff;
  uint32_t rounds = (mode >> 16) & 0xff;
  if (!rounds) rounds = 8;
  int use_p = (mode >> 31) & 1;
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t woff = use_p ? (uint32_t)P[8] : WOFF;
  uint32_t tfb = use_p ? (uint32_t)P[9] : TFB;
  uint32_t period = use_p ? (uint32_t)P[10] : PERIOD;
  uint64_t T0 = q2_time() + LEAD;
  q2_mark((uint32_t)T0);
  for (uint32_t i = 0; i < rounds; i++) {
    uint64_t T = T0 + (uint64_t)i * period;
    q2_slot(READ, 0, use_p ? P[i & 7] : GAIN[i & 7]);
    q2_start_at(READ, br, T + Q2_PLAYER_OFFSET);
    q2_window(RO, 0, T + woff, 0, 0x8000 | (i << 4));   /* to bit 0 of the result word; round in the tag */
    uint32_t r = q2_wait_result();
    q2_ack();
    if (r & 1) q2_start_at(DRIVE, bd, T + tfb + Q2_PLAYER_OFFSET);
  }
  return 0;
}
