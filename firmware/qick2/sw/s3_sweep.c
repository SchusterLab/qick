/* Swept experiments, averaged per row: resonator and qubit spectroscopy, Rabi (gain or length),
   T1 and Ramsey, and a readout trace against a parameter, from one program whose every number
   comes from the PS (firmware/qick2/sim/run_core.py, case "sweep"; host side qick.qick2.sweep;
   board test q2t06_sweep).

   Each shot: the drive block on the drive tone at the shot's time T (one pulse; two for Ramsey;
   none when the drive gain is 0), then the readout block on the readout tone at T + D, then an
   averaged window (q2_avg_window, tag = row p) WOFF after the readout's start; the averager
   (q2_avg) adds the window's trace to row p. LEN = the drive length in G cycles, rounded up.
   What a row changes (KIND), V[p] its value:
     0 gain          drive gain V[p];                      D = LEN + GAP           (Rabi)
     1 length        drive length V[p] DAC samples;        D = ceil(V[p]/16) + GAP (Rabi)
     2 delay         the readout waits V[p] G more;        D = LEN + GAP + V[p]    (T1)
     3 ramsey        two pulses, the second V[p] G cycles after the first ends, its phase
                     advanced by DPH x (LEN + V[p]) (DPH: turns / 2^32 per G cycle: the
                     artificial detuning);                 D = 2 LEN + V[p] + GAP
     4 drive_freq    drive frequency word V[p];            D = LEN + GAP           (qubit spectroscopy)
     5 readout_freq  readout frequency word V[p], window template 1 + p (the PS writes each
                     row's template with the matching demodulation word); D = LEN + GAP
                     (resonator spectroscopy; DGAIN 0 for no drive)
     with RGAIN_ROW = 1 (any KIND but 5) V[p] is instead the readout gain (readout trace
     against amplitude), the drive keeps DGAIN and DLEN.
   D is made even so that every window starts on an R edge.

   Order: REPS repetitions (round robin, so slow drifts spread evenly over the rows); in each,
   rows 0..NROWS-1; in each row, SHOTS shots back to back. Shot k (counted over the whole run)
   is at T0 + k PERIOD, T0 = the time read at the start + LEAD, made even. MARK carries T0
   first, then the number of shots when the run is over.

   Slot rule: a slot write (q2_slot) is seen by the iterations a player enters from then on, and
   a player enters an iteration shortly before it plays: shot k's values are written only once
   shot k - 1's last start time (its readout's) has passed (else a conductor running ahead would
   give queued shots the last value written). The same wait keeps at most two windows and two
   starts per player pending, within every queue (qick.qick2.top.queue_limits). PERIOD must
   leave the conductor time for a shot's pushes after that.

   Blocks (qick.qick2.sweep builds them): the drive block's pulses take gain from slot 0, length
   (DAC samples) from slot 1, phase (Ramsey's second pulse) or frequency (KIND 4) from slot 2,
   the Ramsey second pulse's extra start offset from slot 3; the readout block's pulse gain from
   slot 0 and, for KIND 5, frequency from slot 1.

   MODE (from the PS): [7:0] block of the drive tone, [15:8] block of the readout tone.
   Parameter block (Q2_PARAMS, int32):
     P[0] KIND   P[1] NROWS (1..48)   P[2] SHOTS   P[3] REPS   P[4] PERIOD (G, even)
     P[5] WOFF (G, even)   P[6] GAP (G)   P[7] DGAIN   P[8] DLEN (DAC samples)   P[9] RGAIN
     P[10] LEAD (G)   P[11] drive tone   P[12] readout tone   P[13] readout target
     P[14] RGAIN_ROW   P[15] DPH (Ramsey)   P[16 + p] V[p]. */
#include "qick2.h"
#include "q2_build.h"

#define NHDR 16
#define MAXROWS 48

int main(void) {
  uint32_t mode = q2_mode();
  uint32_t bd = mode & 0xff, br = (mode >> 8) & 0xff;
  volatile int32_t *P = Q2_PARAMS(Q2_RAM_BYTES);
  uint32_t kind = (uint32_t)P[0], nrows = (uint32_t)P[1], shots = (uint32_t)P[2], reps = (uint32_t)P[3];
  uint64_t period = (uint32_t)P[4], woff = (uint32_t)P[5], gap = (uint32_t)P[6];
  int32_t dgain = P[7], dlen = P[8], rgain = P[9];
  uint64_t lead = (uint32_t)P[10];
  uint32_t tdrv = (uint32_t)P[11], tro = (uint32_t)P[12], ro = (uint32_t)P[13];
  uint32_t rgain_row = (uint32_t)P[14], dph = (uint32_t)P[15];
  if (nrows > MAXROWS) nrows = MAXROWS;
  uint64_t T0 = (q2_time() + lead) & ~1ull;
  q2_mark((uint32_t)T0);
  q2_slot(tro, 0, rgain);              /* before any shot: no iteration of the readout is queued */
  uint64_t k = 0, prev = 0;
  for (uint32_t r = 0; r < reps; r++) {
    for (uint32_t p = 0; p < nrows; p++) {
      int32_t v = P[NHDR + p];
      int32_t g = dgain, len = dlen, s2 = 0, s3 = 0;
      uint32_t tpl = 1;
      uint64_t lenG, D;
      if (rgain_row) {
      } else if (kind == 0) {
        g = v;
      } else if (kind == 1) {
        len = v;
      } else if (kind == 4) {
        s2 = v;
      }
      lenG = ((uint32_t)len + 15) >> 4;
      D = lenG + gap;
      if (!rgain_row) {
        if (kind == 2) {
          D += (uint32_t)v;
        } else if (kind == 3) {
          s3 = v;
          s2 = (int32_t)(dph * (uint32_t)(lenG + (uint32_t)v));
          D += lenG + (uint32_t)v;
        } else if (kind == 5) {
          tpl = 1 + p;
        }
      }
      D = (D + 1) & ~1ull;
      for (uint32_t s = 0; s < shots; s++) {
        uint64_t T = T0 + k * period;
        while (q2_time() < prev) {
        }
        q2_slot(tdrv, 0, g);
        q2_slot(tdrv, 1, len);
        if (kind == 3 || kind == 4) q2_slot(tdrv, 2, s2);
        if (kind == 3) q2_slot(tdrv, 3, s3);
        if (rgain_row) q2_slot(tro, 0, v);
        else if (kind == 5) q2_slot(tro, 1, v);
        if (g != 0) q2_start_at(tdrv, bd, T + Q2_PLAYER_OFFSET);
        q2_start_at(tro, br, T + D + Q2_PLAYER_OFFSET);
        q2_avg_window(ro, tpl, T + D + woff, 0, p);
        prev = T + D;
        k++;
      }
    }
  }
  q2_mark((uint32_t)k);
  return 0;
}
