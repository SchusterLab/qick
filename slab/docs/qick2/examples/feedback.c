/* Measure, decide, act: a conductor program written by hand. Four times: play the readout pulse, open the window,
   wait for its bit, and start the pi pulse at a time fixed in advance when the bit is 1. */
#include "qick2.h"
#include "q2_build.h"

#define READ   Q2_TONE_READOUT_TONE
#define DRIVE  Q2_TONE_QUBIT_DRIVE
#define ROUNDS 4
#define PERIOD 4000                 /* G cycles between rounds */
#define WINDOW (Q2_DAC_LATENCY + 16)  /* the window opens this long after the readout pulse's start */
#define ACT    1400                 /* the pi pulse, after the readout pulse's start: a 829-cycle window, and time to decide */

int main(void) {
  uint64_t T = (q2_time() + 1000) & ~1ull;      /* all times follow from this one; windows start on even cycles */
  q2_mark((uint32_t)T);                         /* tell the computer */
  for (uint32_t i = 0; i < ROUNDS; i++, T += PERIOD) {
    q2_start_at(READ, 0, T + Q2_PLAYER_OFFSET);                   /* block 0 of the readout tone's player */
    q2_window(Q2_RO_RO0, 0, T + WINDOW, 0, Q2_TAG_LAST | i << 4); /* template 0; its bit completes the result word */
    uint32_t bits = q2_wait_result();                             /* the core stands still until the window has ended */
    q2_ack();
    if (bits & 1) q2_start_at(DRIVE, 0, T + ACT + Q2_PLAYER_OFFSET);
    q2_mark(bits & 1);
  }
  q2_mark(0x80000000u | ROUNDS);
  return 0;
}
