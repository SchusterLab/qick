/* Any pulse sequence from a description (qick_lib/qick/qick2/seq.py compiles it; board entry q2seq). What a shot does is data: a list of
   timed events per row in the RAM from Q2_EVENTS on (the host writes it before the run). The conductor sends each event LEAD before its time.

   A row: header {NEVENTS, PERIOD}, then NEVENTS events of two words {w, dt}, in the order in which they are sent; times are T + dt, T the
   start of the shot. The next shot starts PERIOD later. Shot s plays row s mod NROWS.
     w = op | target << 4 | index << 12 | (op 5) back << 20 | not << 28
     op 1  start block `index` of tone `target` at T + dt
     op 2  window with template `index` of readout `target` at T + dt (even); its bit goes nowhere
     op 3  the same, and its bit (I >= the template's threshold) is what the next op 4 decides on
     op 4  wait for that bit; 1: start block `index` of tone `target` at T + dt; 0: nothing
     op 5  the same with the bit of an earlier op 3: w[27:20] = how many op 3 were sent after it (at most 63); w[28] = 1: start if the bit is 0.
           A bit can be used as often as wanted. (Programs before 31 Dec 2026 do not know op 5; its tag check fails on them.)
   The readout hands over one result at a time, so they are collected whenever the program waits, and kept for 64 of them.
   Tags: op 2: Q2_TAG_BIT | (n & 0x1ff) << 4 | 4 (n counts windows; the bit goes to an unused place); op 3: Q2_TAG_LAST | (n & 0x3ff) << 4.
   MARK: T of the first shot; at the end 0x80000000 | the number of shots.
   Parameter block (Q2_PARAMS): P[0] NSHOTS  P[1] LEAD (G)  P[2] NROWS */
#include "qick2.h"
#include "q2_build.h"
#define Q2_EVENTS ((volatile uint32_t *)0x80001000u)

static uint32_t sent, got;                                                       /* op 3 windows sent, and results that came back */
static uint8_t bits[64];
static inline void collect(void) {
  uint32_t r = Q2_REG(Q2_RES_POLL);
  if (r >> 31) {
    bits[got++ & 63] = r & 1;
    q2_ack();
  }
}

int main(void) {
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t n = (uint32_t)P[0], nrows = (uint32_t)P[2], p = 0, w = 0;
  uint64_t lead = (uint32_t)P[1];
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
        uint32_t k = sent - 1 - (x >> 20 & 255);
        while ((int32_t)(got - k) <= 0) collect();
        if (bits[k & 63] != (x >> 28 & 1)) q2_start_at(tgt, idx, t + Q2_PLAYER_OFFSET);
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
  q2_mark(0x80000000u | n);
  return 0;
}
