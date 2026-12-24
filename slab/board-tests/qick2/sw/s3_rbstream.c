/* Streamed gate sequences with a readout, one list entry per shot (board test q2t21_rb).
   Needs [conductor] stream = true (slab/notes/qick2-stream-rtl.md).

   The PL memory holds the gate sequences and a list with two 64-bit words per shot, which the conductor
   reads in order through its own stream:
     word 0: {length of the sequence in 8-byte words [63:32], its address in KB [31:0]}
     word 1: {tag [55:40], drive block [39:32], readout start after the shot's start D [31:0] (G, even)}
   Shot s: the sequence becomes the drive tone's stream 0, the drive block (which opens stream 0, waits and goes on to
   the stream block) starts at T, the readout block at T + D, a window WOFF later. The next shot starts D + RELAX
   later, so the wait after the readout does not depend on the length of the sequence.
   The table entry is rewritten LEAD before a shot: RELAX must be longer than the readout + LEAD.
   MARK: T0; at the end 0x80000000 | the number of shots.
   Parameter block (Q2_PARAMS, int32):
     P[0] NSHOTS  P[1] RELAX (G, even)  P[2] LEAD (G)  P[3] list (KB)  P[4] drive tone  P[5] readout tone
     P[6] readout target  P[7] readout block  P[8] WOFF (G, even)  P[9] template */
#include "qick2.h"
#include "q2_build.h"

#define OWN 5 /* the conductor's stream index for the list */

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], drive = (uint32_t)P[4], read = (uint32_t)P[5], ro = (uint32_t)P[6];
  uint32_t rblock = (uint32_t)P[7], woff = (uint32_t)P[8], tpl = (uint32_t)P[9];
  uint64_t relax = (uint32_t)P[1], lead = (uint32_t)P[2];
  q2_stream_set(Q2_STREAM, OWN, (uint32_t)P[3], 2 * n);
  q2_stream_open(OWN);
  uint64_t T = (q2_time() + lead + 4000) & ~1ull;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < n; s++) {
    uint64_t a = q2_stream_word(), b = q2_stream_word();
    uint64_t R = T + (uint32_t)b;
    while (q2_time() + lead < T) {
    }
    q2_stream_set(drive, 0, (uint32_t)a, (uint32_t)(a >> 32));
    q2_start_at(drive, (uint32_t)(b >> 32) & 0xff, T + Q2_PLAYER_OFFSET);
    q2_start_at(read, rblock, R + Q2_PLAYER_OFFSET);
    q2_window(ro, tpl, R + woff, 0, (uint32_t)(b >> 40) & 0xffff);
    T = R + relax;
  }
  q2_mark(0x80000000u | n);
  return 0;
}
