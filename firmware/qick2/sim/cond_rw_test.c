/* Unit program for tb_cond_rw.sv: for each result, MARK the low half (RES_WAIT), then the high
   half (RES_HI), then acknowledge. */
#include "qick2.h"
int main(void) {
  for (int i = 0; i < 8; i++) {
    uint32_t lo = q2_wait_result();
    uint32_t hi = q2_result_hi();
    Q2_REG(Q2_MARK) = lo;
    Q2_REG(Q2_MARK) = hi;
    q2_ack();
  }
  Q2_REG(Q2_DONE) = 1;
  for (;;) {}
}
