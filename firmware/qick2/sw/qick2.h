/* QICK II conductor: registers of q2_cond (firmware/qick2/hdl/q2_cond.sv) and the tone
   players' command words (the format of qick_lib/qick/qick2/player_drv.py). */
#ifndef QICK2_H
#define QICK2_H
#include <stdint.h>
#define Q2_BASE 0x10000000u
#define Q2_REG(o) (*(volatile uint32_t *)(Q2_BASE + (o)))
#define Q2_RES_POLL 0x00 /* {valid, 15'b0, bits[15:0]} at once */
#define Q2_RES_WAIT 0x04 /* bits; the read stalls until the result is valid */
#define Q2_TIME     0x08 /* system time [31:0], G cycles since time zero */
#define Q2_TIME_HI  0x0C /* [47:32], latched by the read of Q2_TIME */
#define Q2_RES_HI   0x10 /* bits[31:16] of the latest result (0 when the result word has 16 bits) */
#define Q2_RES_ACK  0x14
#define Q2_MARK     0x18 /* write: marker for the PS; read: the PS's MODE word */
#define Q2_DONE     0x1C
#define Q2_CMD0     0x20 /* .. 0x34: the staged command word, least significant first */
#define Q2_PUSH     0x38 /* push the staged word to a target: tone player, or readout (q2_build.h) */
#define Q2_PUSHED   0x3C
/* streams (images with [conductor] stream = true, Q2_STREAM in q2_build.h; hdl/q2_stream.sv) */
#define Q2_STR_BASE    0x200
#define Q2_STR_LEN     0x204
#define Q2_STR_ADDR    0x208
#define Q2_STR_OPEN    0x20C
#define Q2_STR_DATA    0x210
#define Q2_STR_DATA_HI 0x214
#define Q2_STR_STAT    0x218
#define Q2_STR_READY   0x21C

/* player command operations (player_drv.OP_*) */
#define Q2_OP_START    1
#define Q2_OP_START_AT 2
#define Q2_OP_SLOT     3
#define Q2_OP_SLOT_AT  4
#define Q2_OP_FRAME    5
#define Q2_OP_BITS     6
#define Q2_OP_PREPARE  7      /* [player] frames = true */

static inline uint64_t q2_time(void) {
  uint32_t lo = Q2_REG(Q2_TIME);
  return ((uint64_t)Q2_REG(Q2_TIME_HI) << 32) | lo;
}
static inline uint32_t q2_wait_result(void) { return Q2_REG(Q2_RES_WAIT); }
/* bits 31:16 of the latest result (builds with more than 16 readouts, Q2_RES_BITS 32); read after
   q2_wait_result and before q2_ack */
static inline uint32_t q2_result_hi(void) { return Q2_REG(Q2_RES_HI); }
static inline void q2_ack(void) { Q2_REG(Q2_RES_ACK) = 0; }
static inline void q2_mark(uint32_t m) { Q2_REG(Q2_MARK) = m; }
static inline uint32_t q2_mode(void) { return Q2_REG(Q2_MARK); }

/* word = data[31:0] | T[47:0] << 32 | idx[11:0] << 152 | op << 164 | 1 << 167 */
static inline void q2_push(uint32_t tone, uint32_t op, uint32_t idx, uint32_t data, uint64_t T) {
  Q2_REG(Q2_CMD0 + 0x00) = data;
  Q2_REG(Q2_CMD0 + 0x04) = (uint32_t)T;
  Q2_REG(Q2_CMD0 + 0x08) = (uint32_t)(T >> 32) & 0xffffu;
  Q2_REG(Q2_CMD0 + 0x0C) = 0;
  Q2_REG(Q2_CMD0 + 0x10) = (idx & 0xffu) << 24;
  Q2_REG(Q2_CMD0 + 0x14) = ((idx >> 8) & 0xfu) | ((op & 7u) << 4) | 0x80u;
  Q2_REG(Q2_PUSH) = tone;
}
/* readout window (target = Q2_RO_<name> of q2_build.h): template tpl, first ADC sample
   n0 = 4 T + sub (T: system time, G cycles; sub 0..3). The tag says where the window's bit goes:
     tag[15] = 1 (Q2_TAG_LAST): into bit tag[3:0] (tag[4:0] with Q2_RES_BITS 32) of the result word, and the word is complete
                                (the conductor's RES_WAIT returns it);
     tag[15:14] = 01 (Q2_TAG_BIT): into bit tag[3:0]; more windows follow for this word;
     tag[15:14] = 00: nowhere (an averaged window: tag[14:0] is its row p for the averager,
                                q2_avg; it may sit between the feedback windows of one word).
   (Before 2026-12-04 a window with tag[15:14] = 00 also wrote its bit: a non-final feedback
   window now needs Q2_TAG_BIT.) */
#define Q2_RO_WINDOW 1
#define Q2_TAG_LAST 0x8000u
#define Q2_TAG_BIT  0x4000u
/* [player] bits, with q2_bits CTRL[31] set: a feedback window's second bit (I >= THR2) goes to bit b */
#define Q2_TAG_BIT2(b) (0x2000u | ((b) & 15u) << 9)
static inline void q2_window(uint32_t ro, uint32_t tpl, uint64_t T, uint32_t sub, uint32_t tag) {
  q2_push(ro, Q2_RO_WINDOW, tpl, (tag << 16) | (sub & 3u), T);
}
/* an averaged window: the averager (q2_avg) adds its trace to row p (0 .. NROWS - 1); its
   template must have trace on. Start every averaged window at the same phase of its shot
   (same T offset from the pulse, same sub, even T) so that the bins line up across shots. */
static inline void q2_avg_window(uint32_t ro, uint32_t tpl, uint64_t T, uint32_t sub, uint32_t p) {
  q2_window(ro, tpl, T, sub, p & 0x3fffu);
}
/* Parameter block: 64 words the PS writes through the loader before a run (RAM end - 2 KB,
   below the stack's 1 KB; link.ld keeps the program below it). Q2_RAM_BYTES: q2_build.h. */
#define Q2_PARAMS_OFFSET 2048u
#define Q2_PARAMS(ram_bytes) ((volatile int32_t *)(0x80000000u + (ram_bytes) - Q2_PARAMS_OFFSET))
/* start a block at a player time (player time = system time + the build's offset) */
static inline void q2_start_at(uint32_t tone, uint32_t block, uint64_t T) {
  q2_push(tone, Q2_OP_START_AT, block, 0, T);
}
static inline void q2_slot(uint32_t tone, uint32_t slot, int32_t v) {
  q2_push(tone, Q2_OP_SLOT, slot, (uint32_t)v, 0);
}
/* phase frames, 2^-32 turns. q2_frame: frame k = v at once (every image: frames 0, 1; [player] frames = true:
   those of the tone's channel, Q2_FRAME_COUNTS in q2_build.h). q2_frame_prepare ([player] frames): the value frame k gets at the tone's next pulse with the load
   flag; k = Q2_RATE(j): the rate of frame j, in 2^-32 turns per G cycle, from that pulse on. */
#define Q2_RATE(j) (8u + (j))
static inline void (q2_frame)(uint32_t tone, uint32_t k, uint32_t v) { q2_push(tone, Q2_OP_FRAME, k, v, 0); }
static inline void (q2_frame_prepare)(uint32_t tone, uint32_t k, uint32_t v) { q2_push(tone, Q2_OP_PREPARE, k, v, 0); }
/* Sequence streaming from the conductor. q2_stream_set: stream idx (0..15) of a client (a tone, or
   Q2_STREAM for the conductor's own streams) is words 8-byte words at base_kb KB of the PL memory. It
   returns when the entry is in the table: a block started afterwards opens the new stream. Do not
   change an entry while a block that opens it is starting. */
static inline void q2_stream_set(uint32_t client, uint32_t idx, uint32_t base_kb, uint32_t words) {
  Q2_REG(Q2_STR_BASE) = base_kb;
  Q2_REG(Q2_STR_LEN) = words;
  Q2_REG(Q2_STR_ADDR) = client << 4 | idx;
}
/* the conductor's own stream: open it at its first word, then read word after word (the first comes
   after about 1 us; a read past the end waits for ever: count) */
static inline void q2_stream_open(uint32_t idx) { Q2_REG(Q2_STR_OPEN) = idx; }
static inline uint64_t q2_stream_word(void) {
  uint32_t lo = Q2_REG(Q2_STR_DATA);
  return (uint64_t)Q2_REG(Q2_STR_DATA_HI) << 32 | lo;
}
/* bit k: tone k's open stream can be started without an underrun */
static inline uint32_t q2_stream_ready(void) { return Q2_REG(Q2_STR_READY); }
#endif
