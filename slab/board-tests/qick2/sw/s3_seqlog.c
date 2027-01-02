/* s3_seq that writes down what it decided on (board entry q2seqlog): one word per conditional start, from RAM byte P[3] on, P[4] words at most.
     [15:0] the result word as read (bit 31 of RES_POLL taken off), [16] the pulse was started, [17] the result was there without waiting
     (read before this event came up), [25:18] results collected beyond the one used, [31:26] how many windows back the one used lies, at most 63.
   Then a word 0x5E000000 | results collected, and one 0x5F000000 | op 3 windows sent. All else is s3_seq.c's. */
#include "qick2.h"
#include "q2_build.h"
#define Q2_EVENTS ((volatile uint32_t *)0x80001000u)

static uint32_t sent, got;                                                       /* op 3 windows sent, and results that came back */
static uint16_t bits[64];
static inline void collect(void) {
  uint32_t r = Q2_REG(Q2_RES_POLL);
  if (r >> 31) {
    bits[got++ & 63] = (uint16_t)r;
    q2_ack();
  }
}

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], nrows = (uint32_t)P[2], p = 0, w = 0;
  uint64_t lead = (uint32_t)P[1];
  volatile uint32_t *log = (volatile uint32_t *)(0x80000000u + (uint32_t)P[3]);
  uint32_t room = (uint32_t)P[4];
  volatile uint32_t *e = Q2_EVENTS;
  uint64_t T = (q2_time() + lead + 2000) & ~1ull;
  q2_mark((uint32_t)T);
  for (uint32_t s = 0; s < n; s++) {
    uint32_t m = e[0], period = e[1];
    e += 2;
    for (; m; m--, e += 2) {
      uint32_t x = e[0], tgt = x >> 4 & 255, idx = x >> 12 & 255, op = x & 15;
      uint64_t t = T + e[1];
      do collect();
      while (q2_time() + lead < t);
      if (op == 1) {
        q2_start_at(tgt, idx, t + Q2_PLAYER_OFFSET);
      } else if (op == 4 || op == 5) {
        uint32_t back = x >> 20 & 255, k = sent - 1 - back, there = (int32_t)(got - k) > 0;
        while ((int32_t)(got - k) <= 0) collect();
        uint32_t b = bits[k & 63], on = (b & 1) != (x >> 28 & 1);
        if (on) q2_start_at(tgt, idx, t + Q2_PLAYER_OFFSET);
        if (room) {
          *log++ = b | on << 16 | there << 17 | ((got - k - 1) & 255) << 18 | (back & 63) << 26;
          room--;
        }
      } else {
        q2_window(tgt, idx, t, 0, op == 3 ? Q2_TAG_LAST | (w & 0x3ff) << 4 : Q2_TAG_BIT | (w & 0x1ff) << 4 | 4u);
        w++;
        sent += op == 3;
      }
    }
    T += period;
    if (++p == nrows) {
      p = 0;
      e = Q2_EVENTS;
    }
  }
  log[0] = 0x5E000000u | (got & 0xffffff);
  log[1] = 0x5F000000u | (sent & 0xffffff);
  q2_mark(0x80000000u | n);
  return 0;
}
