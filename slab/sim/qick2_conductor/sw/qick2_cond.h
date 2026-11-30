/* Stand-in for the QICK II conductor header (qick2.h): memory-mapped registers only. */
#ifndef QICK2_COND_H
#define QICK2_COND_H
#include <stdint.h>
#define Q2_BASE 0x10000000u
#define Q2_REG(o) (*(volatile uint32_t *)(Q2_BASE + (o)))
#define Q2_RES_POLL 0x00 /* {valid, 15'b0, bits[15:0]} at once */
#define Q2_RES_WAIT 0x04 /* bits; the read stalls until the result is valid */
#define Q2_TIME     0x08
#define Q2_CMD_T    0x0C
#define Q2_CMD      0x10
#define Q2_RES_ACK  0x14
#define Q2_MARK     0x18 /* write: marker; read: bench mode word */
#define Q2_DONE     0x1C
static inline uint32_t q2_wait_result(void) { return Q2_REG(Q2_RES_WAIT); }
static inline uint32_t q2_poll_result(void) {
  uint32_t r;
  do { r = Q2_REG(Q2_RES_POLL); } while (!(r & 0x80000000u));
  return r & 0xffffu;
}
static inline void q2_ack(void) { Q2_REG(Q2_RES_ACK) = 0; }
static inline void q2_cmd(uint32_t t, uint32_t w) { Q2_REG(Q2_CMD_T) = t; Q2_REG(Q2_CMD) = w; }
static inline void q2_mark(uint32_t m) { Q2_REG(Q2_MARK) = m; }
#ifdef Q2_POLL
#define Q2_GET() q2_poll_result()
#else
#define Q2_GET() q2_wait_result()
#endif
#endif
