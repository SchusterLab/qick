/* Step-2 test program (firmware/qick2/sim/run_core.py, case "cond"): the conductor plays the
   two tones of channel 0 together, then waits for a result and chooses the next pulse
   from it. MODE (from the PS): [7:0] block of tone 0, [15:8] block of tone 1, [31:16] lead in
   units of 1024 G cycles (0: 3000 G cycles, 5 us; a board test asks for ~0.1 s so that the PS can
   arm a capture at the marked time). */
#include "qick2.h"

#define LEAD 3000   /* G cycles between "now" and the start time: well ahead of the players */

int main(void) {
  uint32_t mode = q2_mode();
  uint32_t b0 = mode & 0xff, b1 = (mode >> 8) & 0xff;
  uint64_t lead = (mode >> 16) ? (uint64_t)(mode >> 16) << 10 : LEAD;
  uint64_t T = q2_time() + lead;
  q2_mark((uint32_t)T);
  q2_slot(0, 0, 20000);
  q2_start_at(0, b0, T);
  q2_start_at(1, b1, T);          /* the same start: drive and readout tone together */
  uint32_t r = q2_wait_result();  /* stalls until the PS (later: the readout) gives a result */
  q2_ack();
  uint64_t T2 = q2_time() + lead;
  q2_mark((uint32_t)T2);
  if (r & 1) q2_start_at(0, b0, T2);   /* branch on the result */
  else       q2_start_at(1, b1, T2);
  return 0;
}
