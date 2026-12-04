"""Check that the replay catches bugs: one-line mutants of qick2_player.sv, each replayed
on the given cases; every mutant must fail some case.

    python mutants.py WORKDIR CASES.json [CASES.json ...]
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
SRC = os.path.join(REPO, "firmware", "ip", "qick2_player_v1", "src", "qick2_player.sv")

MUTANTS = [
    ("lookup bits written in the entry cycle not counted",
     "ws_e = ent_r ? i2.bwe : (ws_r | i2.bwe);", "ws_e = ent_r ? '0 : (ws_r | i2.bwe);"),
    ("no queued comparator (late command flagged only when it starts)",
     "qz_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);", "qz_r[i] <= 1'b0;"),
    ("an arrival due now not recorded as queued",
     "arr_q  = arr_ok && i1.dle[1] && !i1.dle[0];", "arr_q  = 1'b0;"),
    ("slot writes applied a cycle late",
     "if (i1.swe[i]) sbase_r[i] <= i1.swd[i*SW +: SW];",
     "if (i2.swe[i]) sbase_r[i] <= i2.swd[i*SW +: SW];"),
    ("timed slot write one cycle late not flagged (silent shift to the next pass)",
     "assign tl_arr = i1.v && i1.tv && (i1.xs < 0 || th_v[i1.ti]);",
     "assign tl_arr = i1.v && i1.tv && (i1.xs < -1 || th_v[i1.ti]);"),
    ("timed slot write over a held one not flagged",
     "assign tl_arr = i1.v && i1.tv && (i1.xs < 0 || th_v[i1.ti]);",
     "assign tl_arr = i1.v && i1.tv && (i1.xs < 0);"),
    ("held timed slot write applied a cycle late",
     "th_z[i] <= i1.xs == 1;", "th_z[i] <= i1.xs == 0;"),
    ("toFrameStart treated as toFrame",
     "PW'(qm[MP-2] >> RF) - (rp[2*MP-2].ramp_end[0] ? pm[MP-2] : '0);",
     "PW'(qm[MP-2] >> RF) - pm[MP-2];"),
    ("ramp end uses n^2/2 instead of n(n-1)/2",
     "ddq <= ddp[MP-2] - (EPW+1)'(rp[MP-2].dur);", "ddq <= ddp[MP-2];"),
    ("toFrame continues the starting frequency (the old rule)",
     "PW'(qm[MP-2] >> RF) - (rp[2*MP-2].ramp_end[0] ? pm[MP-2] : '0);",
     "PW'(qm[MP-2] >> RF);"),
    ("frame write applied after the cycle's pulse",
     "f0 = pr.fwv ? pr.fwd : frm_r[pr.fi];", "f0 = frm_r[pr.fi];"),
    ("late compare on 8 bits of time",
     "pr.late <= r.S != r.t;", "pr.late <= r.S[7:0] != r.t[7:0];"),
    ("loop test off by one", "condL_r[j] <= ({1'b0, cnt_r[j]} + 1'b1) < {1'b0, cd_r.l_count};", "condL_r[j] <= ({1'b0, cnt_r[j]} + 1'b1) <= {1'b0, cd_r.l_count};"),
    ("loop test without the block's own level clear", "condO_r[j] <= (cd_r.l_lvl % NL) == j;", "condO_r[j] <= (cd_r.lvl % NL) == j;"),
    ("lookup decided one cycle late",
     "rA_le(DK - 1);", "rA_le(DK - 2);"),
    ("boundary does not wait for the target word",
     "gAn = !last_r || (isLook ? (dec_e && !dF_r && dcge_r) :", "gAn = !last_r || (isLook ? dec_e :"),   # (retargeted, pass N)
    ("minimum block length not waited for",
     "(isFetch ? fwn_r : 1'b1));", "(isFetch ? 1'b1 : 1'b1));"),   # (retargeted, pass N)
    ("time offset left out of the start time", "n.S = e4.S + TW'(e4.tof);", "n.S = e4.S;"),
    ("iteration entered one cycle early",
     "rAle1_r <= rAh_r[RW-RL-1] || (rAhz_r && rAl2_r);", "rAle1_r <= rA_le(3);"),   # (retargeted 2026-12-02, and in pass N)
    ("command started one cycle early",
     "(cq_hz[i] && cq_lo[i] <= 3);", "(cq_hz[i] && cq_lo[i] <= 4);"),   # (retargeted 2026-12-02, and in pass N to cq_due3)
    ("command block word not waited for",
     "cq_dr[i] <= cq_due3[i] && ((cq_age[i] == 4'hf) ? 5'd16 : 5'(cq_age[i]) + 5'd2) >= CR;", "cq_dr[i] <= cq_due3[i];"),   # (retargeted, pass N)
    ("command start in the cycle after a boundary",
     "bFn = !aF_r && !bF_r && roomn && hdH", "bFn = roomn && hdH"),   # (retargeted, pass N)
    ("iterations outstanding not limited",
     "roomn = (nseen_r - fin1_r) < DQ;", "roomn = 1'b1;"),
    ("a finish seen one cycle early",
     "nseen_r <= nseen_r + hand - fin1_r;", "nseen_r <= nseen_r + hand - efin;"),
    ("FIFO credit off by one",
     "lt[m] = int'(cnt_f_r) < FIFO + 2 - m;", "lt[m] = int'(cnt_f_r) <= FIFO + 2 - m;"),
    ("dropped record keeps its credit",
     "n = {1'b0, cnt_f_r} + emit - start_p - drop_p;", "n = {1'b0, cnt_f_r} + emit - start_p;"),
    ("order check ignores the previous record",
     "bad  = good && ((lstSv_r && e5.S <= lstS_r) || e5.dend <= e5.S);", "bad  = good && (e5.dend <= e5.S);"),
    ("no gap check",
     "gap = !Rv[0] && !Av && hz[PIPE-2].v && hz[PIPE-2].le;", "gap = 1'b0;"),
    ("horizon compare one cycle early",
     "hz[1].le <= hz[0].v && hz[0].H <= tHz_r;", "hz[1].le <= hz[0].v && hz[0].H < tHz_r;"),
    ("horizon ignores the iteration just handed over",
     "else if (push_r)      begin hz[0].v <= hzv_r; hz[0].H <= base_r; hz[0].b <= cb_r; end\n", ""),
    ("an arrival's due flag for the next cycle taken from this cycle",
     "if (k < 3) le_r[k] <= at[k] ? A.le1 :", "if (k < 3) le_r[k] <= at[k] ? A.le :"),
    ("front flags not shifted with a pop",
     "(popR ? le1_r[k+1] : le1_r[k]);", "le1_r[k];"),
    ("late decision not flagged",
     "d.late = dF_r && dlate_r;", "d.late = 1'b0;"),
    ("re-entered lookup block keeps the old decision",
     "dec_e = ent_r ? 1'b0 : dec_r;", "dec_e = dec_r;"),
    ("missing pulse not detected",
     "e4.mP <= !e3b.mE && ({1'b0, e.pulse} >= np_r);", "e4.mP <= 1'b0;"),
    ("late boundary not flagged",
     "la = aF && !zA_r;", "la = 1'b0;"),
    ("start command does not clear the loop counters",
     "if (bFa_r[0]) cnt_r[j] <= '0;\n      else if", "if (1'b0) cnt_r[j] <= '0;\n      else if"),
    # --- split rA counter (step 2 of the in-design margin plan, 2026-12-02)
    ("rA: low-part zero flag one count early",
     "rAlz_r <= rAl_r == RL'(1);", "rAlz_r <= rAl_r == RL'(2);"),
    ("rA: high part not decremented at the low part's wrap",
     "if (rAlz_r) begin rAh_r <= rAhd_r;", "if (rAlz_r) begin rAh_r <= rAh_r;"),
    ("rA: high-part zero flag not updated at the wrap",
     "rAhz_r <= rAhd_r == 0; end", "rAhz_r <= rAhz_r; end"),
    ("rA: high part - 1 not stepped at the wrap",
     "rAhd_r <= rAhd_r - 1'b1;", "rAhd_r <= rAhd_r;"),
    # Not caught by the replay (its runs are far shorter than the 2^(RW-2) cycles to reach
    # the saturation); caught by tb_split.sv at LENW = 14, where the player idles for more
    # than 2^16 cycles and the exact-countdown self-check (rA_xref) stops it at cycle 65541.
    ("rA: saturation does not hold",
     "if (!(rAh_r[RW-RL-1] && !rAh_r[RW-RL-2])) begin", "if (1'b1) begin"),
    ("rA: load sets high part - 1 to the high part",
     "rAhd_r <= c[RW-1:RL] - 1'b1;", "rAhd_r <= c[RW-1:RL];"),
    ("rA: load never sets the low-part zero flag",
     "rAlz_r <= c[RL-1:0] == 0;", "rAlz_r <= 1'b0;"),
    ("rA: load never sets the high-part zero flag",
     "rAhz_r <= c[RW-1:RL] == 0;", "rAhz_r <= 1'b0;"),
    ("rA <= k ignores a negative high part",
     "return rAh_r[RW-RL-1] || (rAhz_r && rAl_r <= RL'(k));", "return rAhz_r && rAl_r <= RL'(k);"),
    ("rA = k ignores the high part",
     "return rAhz_r && rAl_r == RL'(k);", "return rAl_r == RL'(k);"),
    # --- replicated registers: each copy stale or stuck (the copy-equality self-check is
    #     removed for every mutant run, so these are caught by the replay's records)
    ("head-word index copy not advanced", "chW_r <= chW_r + bF;", "chW_r <= chW_r;"),
    ("head-x index copy not advanced", "chX_r <= chX_r + bF;", "chX_r <= chX_r;"),
    ("successor select copy (D, base) stale", "lkD_r <= lk_n;", "lkD_r <= lkD_r;"),
    ("successor select copy (rA, rem, last) stale", "lkA_r <= lk_n;", "lkA_r <= lkA_r;"),
    ("horizon's run copy stale", "runH_r <= bEnt || (runH_r && !(aLast && !aSucc));", "runH_r <= runH_r;"),
    ("queued-flag copy for qb cleared",
     "qzb_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);", "qzb_r[i] <= 1'b0;"),
    ("queued-flag copy for qT cleared",
     "qzT_r[i] <= i1.v && cq_v[i] && cq_z[i] && !(bF && QIW'(i) == ch_r);", "qzT_r[i] <= 1'b0;"),
    ("command-decision copies never set (slot accumulators not cleared)",
     "bFa_r  <= {NS{bFn}};", "bFa_r  <= '0;"),
    ("start copy of the front flag stale",
     "if (k == 0) le0p_r <= at[0] ? A.le1 : (popR ? le1_r[1] : le1_r[0]);", "if (k == 0) le0p_r <= le0p_r;"),
    ("first-fault valid copy stuck at 0", "ltf_v <= s.v;", "ltf_v <= 1'b0;"),
    # --- step 3A: command-queue counter, arrival slot, registered head (their equality
    #     self-checks are removed for mutant runs too). The replay's commands are never 2^16
    #     cycles ahead and never overflow the queue: 57, 59, 60, 61 and 64 are caught by
    #     tb_split (the exact-countdown self-check cq_xref, or its dropped ninth command).
    #     62 (hi - 1 < -XHB) needs a command left in the queue 2^16 (LENW 14) cycles past its
    #     time; no bench reaches it: only the removed equality self-check would see it.
    ("queue counter: hi - 2 not recomputed", "cq_hm[i] <= cq_hd[i] - 1'b1;", "cq_hm[i] <= cq_hm[i];"),
    ("queue counter: arrival loads hi - 1 as hi - 2",
     "cq_hm[i] <= i1.xm[XTW-1:XLW];", "cq_hm[i] <= i1.xh[XTW-1:XLW];"),
    ("queue counter: hi - 1 = 0 not recomputed", "cq_dz[i] <= cq_hd[i] == 0;", "cq_dz[i] <= cq_dz[i];"),
    ("queue counter: arrival never sets hi - 1 = 0",
     "cq_dz[i] <= i1.xh[XTW-1:XLW] == 0;", "cq_dz[i] <= 1'b0;"),
    ("queue counter: hi - 1 > XHB off by one", "cq_dgt[i] <= cq_hd[i] > XHB;", "cq_dgt[i] <= cq_hd[i] >= XHB;"),
    ("queue counter: hi - 1 < -XHB never set", "cq_dlt[i] <= cq_hd[i] < -XHB;", "cq_dlt[i] <= 1'b0;"),
    ("arrival slot one-hot not advanced",
     "ctl_oh_r <= arr_ok ? {ctl_oh_r[CMDQ-2:0], ctl_oh_r[CMDQ-1]} : ctl_oh_r;", "ctl_oh_r <= ctl_oh_r;"),
    ("queue room allows one too many", "cq_room_r <= qn1 < CMDQ;", "cq_room_r <= qn1 <= CMDQ;"),
    ("registered head: arrival not bypassed", "an = i1.v && i1.cv && cq_roomH_r && (bF ? ctl_r == chT1_r : ctl_r == chT_r);", "an = 1'b0;"),
    ("registered head: pop not followed", "chT_r <= chT_r + bF;", "chT_r <= chT_r;"),
    # --- step 3B: ring write registered, snapshot rows read a stage ahead
    #     68 makes the record's sources X (a ring row not yet written); the replay stops on them
    ("time-offset row read a cycle earlier (ring written a cycle later)",
     "trow_r[i] <= ring_r[sidT_r[i]][i];", "trow_r[i] <= ring_r[e2.sid][i];"),
    ("source row read a cycle earlier", "rrow_r[i] <= ring_r[sidR_r[i]][i];", "rrow_r[i] <= ring_r[e3b.sid][i];"),
    ("ring sum without the level steps", "ss_r[i] <= sa_r[i] + sb_r[i];", "ss_r[i] <= sa_r[i];"),
    ("ring written a cycle early", "sp3_v <= sp2_v;  sp3_id <= sp2_id;", "sp3_v <= sp1_v;  sp3_id <= sp1_id;"),
    ("time offset from slot 0", "e4.tof <= e.toff_en ? trow_r[e.toff % NS] : '0;", "e4.tof <= e.toff_en ? trow_r[0] : '0;"),
    ("frequency source from the wrong slot", "PW'(rrow_r[p.freq[SIW-1:0] % NS])", "PW'(rrow_r[(p.freq[SIW-1:0] + 1) % NS])"),
    # --- step 3C: timed slot write's flags formed in the input register
    ("timed write due flag is xs < 0", "tslot_time}) - $signed({2'b0, t_now}) - (KE + 1) < 0,",
     "tslot_time}) - $signed({2'b0, t_now}) - KE < 0,"),
    ("timed write one-hot ignores valid", "tio: tslot_valid ? NS'(1) << (tslot_idx % NS) : '0,",
     "tio: NS'(1) << (tslot_idx % NS),"),
    ("timed write held when due now", "th_v[i] <= !i1.xsle;", "th_v[i] <= i1.xs >= 0;"),
    ("timed write applied now only when late", "if (i1.xsle) sbase_r[i] <= i1.td;", "if (i1.xs < 0) sbase_r[i] <= i1.td;"),
    # --- step 4D: no reset on the accumulators; the block entry's clear is their only start
    ("accumulators not cleared at a block entry (no reset either)", "if (bFa_r[i]) acc_r[i][j] <= '0;",
     "if (1'b0) acc_r[i][j] <= '0;"),
    ("accumulators of level 1 and up not cleared at a block entry", "if (bFa_r[i]) acc_r[i][j] <= '0;",
     "if (bFa_r[i] && j == 0) acc_r[i][j] <= '0;"),
    # --- step 4E: queued block without the count; frame write selected a stage ahead
    #     79: a command due now and still queued in the cycle another arrives due now (two
    #     commands for one time): ex_same_time_busy (examples.py)
    ("arrival due now taken as the queued block over a queued command",
     "if (!(|qzb_r)) qb = qab_r;", "qb = qab_r;"),
    ("arrival due now (alone) queued with its block inverted", "if (!(|qzb_r)) qb = qab_r;", "if (!(|qzb_r)) qb = ~qab_r;"),
    # --- step 5: the first queued command due now in queue order (ex_same_time_*)
    ("queued block: the lowest slot (the old rule)",
     "qst = qzb_r & ~{qzb_r[CMDQ-2:0], qzb_r[CMDQ-1]};", "qst = qzb_r & -qzb_r;"),
    ("queued block: run start without the wrap from the last slot",
     "qst = qzb_r & ~{qzb_r[CMDQ-2:0], qzb_r[CMDQ-1]};", "qst = qzb_r & ~{qzb_r[CMDQ-2:0], 1'b0};"),
    ("queued block: full queue's head not taken", "if (&qzb_r) qb = hdB_r;", "if (1'b0) qb = hdB_r;"),
    # the accumulator-consumption assertion (kept for every mutant): a run out of reset
    # without a block entry steps and snapshots uncleared accumulators
    ("running out of reset", "run_r <= 1'b0;  runH_r <= 1'b0;", "run_r <= 1'b1;  runH_r <= 1'b1;"),
    # --- margin pass H, copies of control registers (their equality check removed).
    #     85, 86 are not observable: when the head's block is missing no entry happens
    #     (run_r stays 0), and base/D, cb/cd loaded anyway are read only while running and
    #     reloaded at the next entry. The copies keep the original rule exactly.
    ("block-missing copy for base/D never set", "hmD_r <= cq_m[chW_r];", "hmD_r <= 1'b0;"),
    ("block-missing copy for cb/cd never set", "hmC_r <= cq_m[chW_r];", "hmC_r <= 1'b0;"),
    ("block-missing copy for the rA group always set", "hmA_r <= cq_m[chW_r];", "hmA_r <= 1'b1;"),
    ("descriptor head copy for the emit reads not advanced", "dhpE_r <= dhpE_r + 1'b1;", "dhpE_r <= dhpE_r;"),
    ("descriptor head copy for the horizon not advanced", "dhpH_r <= dhpH_r + 1'b1;", "dhpH_r <= dhpH_r;"),
    ("RAM-not-empty copy for R[3] stuck at 0", "fmnzR_r <= toM || (fmnz_r && !(fromM && fmn_r == 1));", "fmnzR_r <= 1'b0;"),
    ("payload read pointer copy (low half) not advanced", "prpL_r <= prpL_r + start_p;", "prpL_r <= prpL_r;"),
    ("payload read pointer copy (high half) not advanced", "prpH_r <= prpH_r + start_p;", "prpH_r <= prpH_r;"),
    # --- margin pass H, command queue (copies' equality check removed)
    ("arrival valid copy of slot 0 stuck at 0", "always_ff @(posedge clk) cvA_r <= {CMDQ{!rst && cmd_valid}};",
     "always_ff @(posedge clk) cvA_r <= {{(CMDQ-1){!rst && cmd_valid}}, 1'b0};"),
    ("room copies always set", "roomA_r <= {CMDQ{qn1 < CMDQ}};", "roomA_r <= '1;"),
    ("registered head: arrival bypass ignores the pop",
     "an = i1.v && i1.cv && cq_roomH_r && (bF ? ctl_r == chT1_r : ctl_r == chT_r);", "an = i1.v && i1.cv && cq_roomH_r && ctl_r == chT_r;"),
    ("registered head: head + 1 copy not advanced", "chT1_r <= chT1_r + bF;", "chT1_r <= chT1_r;"),
    # (with the low part 0 and the high part XHB, x is RMAX itself: "lo != 0" there only
    #  keeps the formula exact; dropping it is equivalent)
    ("satx: high part above XHB not saturated",
     "(cq_hgt[i] || (cq_heq[i] && !cq_lz[i])) ? RMAX", "(cq_heq[i] && !cq_lz[i]) ? RMAX"),
    # --- margin pass H, command flags formed in the input register
    ("command flag dx <= KE is dx <= KE + 1",
     "$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 1) < 0,",
     "$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 2) < 0,"),
    ("command flag dx <= KE + 2 is dx <= KE + 3",
     "$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 3) < 0,",
     "$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (KE + 4) < 0,"),
    ("short notice is dx < CNOTICE - 1",
     "$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - CNOTICE < 0,",
     "$signed({2'b0, cmd_time}) - $signed({2'b0, t_now}) - (CNOTICE - 1) < 0,"),
    ("arrival's on-time flag is dx <= KE + 1", "cq_z[i] <= i1.dle[2] && !i1.dle[1];", "cq_z[i] <= i1.dle[2];"),
    # --- margin pass H, the arrival's block word read with the input register
    ("arrival's block word read a cycle late (from i1.cb)", "bq0 <= bmemC[cmd_blk];", "bq0 <= bmemC[i1.cb];"),
    ("arrival's block word without the output register", "bq0 <= bmemC[cmd_blk];  bqC <= bq0;",
     "bq0 <= bmemC[cmd_blk];  bqC <= bmemC[cmd_blk];"),
    ("end of pulse formed early without the duration", "rp[0].endp <= BUW'(rs.tabs) + BUW'(rs.dur);",
     "rp[0].endp <= BUW'(rs.tabs);"),
    # --- margin pass H, a register between the schedule RAM and the pulse RAM (stage from ep)
    ("pulse RAM addressed from the schedule RAM's output register", "e = entry_t'(s_q3);", "e = entry_t'(s_q2);"),
    ("arrival compare offset not moved with the stage", "tA_r  <= t_now + TW'(PIPE - 7 - EX);", "tA_r  <= t_now + TW'(PIPE - 6 - EX);"),
    ("emitter faults a cycle early in the first-fault pipe", "for (int k = 10 + EX; k <= FSD; k++) fc_q[k] <= fc_q[k-1];", "fc_q[10 + EX] <= c; for (int k = 11 + EX; k <= FSD; k++) fc_q[k] <= fc_q[k-1];"),
    # --- build J's last two paths: two-stage loop condition, early target address, the
    # same-edge table-write bypass of the arrival's word (108-115; 114, 115: tb_tblrace)
    ("loop condition: level select fixed at level 0", "condO_r[j] <= (cd_r.l_lvl % NL) == j;", "condO_r[j] <= j == 0;"),
    ("loop condition: lvl_en at the loop's level ignored", "condC_r  <= condZ_r ? cond1_r : |(condO_r & condL_r);",
     "condC_r  <= |(condO_r & condL_r);"),
    ("loop condition: per-level compare without the + 1", "condL_r[j] <= ({1'b0, cnt_r[j]} + 1'b1) < {1'b0, cd_r.l_count};",
     "condL_r[j] <= {1'b0, cnt_r[j]} < {1'b0, cd_r.l_count};"),
    ("loop condition: zero-counter case is 0 < l_count", "cond1_r  <= cd_r.l_count > 1;", "cond1_r  <= cd_r.l_count > 0;"),
    ("loop condition: one stage less (from the per-level registers a cycle late)", "condC_r  <= condZ_r ? cond1_r : |(condO_r & condL_r);",
     "condC_r  <= condC_r;"),
    ("target address without the table base", "tad_r <= TAWX'(cd_r.tbase + didx);", "tad_r <= TAWX'(didx);"),
    ("same-edge table write not bypassed", "wq = block_t'(bwy2 ? bwd2 : bqC);", "wq = block_t'(bqC);"),
    ("same-edge bypass on a write of any block", "bwy1 <= bt_we && bt_addr == cmd_blk;", "bwy1 <= bt_we;"),
    # --- successor end in two parts (116-118)
    ("successor end: carry into the high part ignored", "D_succ_r <= {sl[LENW] ? DhP_r : D_r[TW-1:LENW], sl[LENW-1:0]};",
     "D_succ_r <= {D_r[TW-1:LENW], sl[LENW-1:0]};"),
    ("successor end: high part not incremented", "DhP_r <= D_r[TW-1:LENW] + 1'b1;", "DhP_r <= D_r[TW-1:LENW];"),
    ("successor end: length copy not loaded", "Slen_r <= bq_w.len;  SlenD_r <= bq_w.len;", "Slen_r <= bq_w.len;"),
    # --- build M's paths (119-124; 119, 124: tb_tblrace; 122: examples.py's ex_full_drop_*,
    # a dropped ninth command in the cycle the eight queued commands are due)
    ("block word bypass not in wq_r (late word store)", "wq_r <= wq;  cw2_v <= cw_v;", "wq_r <= block_t'(bqC);  cw2_v <= cw_v;"),
    ("c_cmd from len without the - 4", "wlq_r <= $signed({2'b0, wq_r.len}) - 4;", "wlq_r <= $signed({2'b0, wq_r.len});"),   # (retargeted, pass N: WLM3)
    ("c_kind's fault-pipe copy never set", "c_kindF <= !e5.v ? 2'd0 : e5.mE ? 2'd1 : e5.mP ? 2'd2 : bad ? 2'd3 : 2'd0;", "c_kindF <= 2'd0;"),
    ("room copy for the head select always set", "cq_room_r <= qn1 < CMDQ;  cq_roomH_r <= qn1 < CMDQ;", "cq_room_r <= qn1 < CMDQ;  cq_roomH_r <= 1'b1;"),
    ("missing-block flag of the input never set", "cm: {1'b0, cmd_blk} >= nb_r,", "cm: 1'b0,"),
    ("word store written early without the bypass (CR = 4)", "if (!WLATE && cw_v) begin wst[cw_slot] <= wq;", "if (!WLATE && cw_v) begin wst[cw_slot] <= block_t'(bqC);"),
    # --- the PIPE = 13 option (125-127; caught only on the pipe-13 export)
    ("PIPE 13: arrival compare without the added stage", "tA_r  <= t_now + TW'(PIPE - 7 - EX);", "tA_r  <= t_now + TW'(PIPE - 7);"),
    ("PIPE 13: pulse word not delayed with the token", "p = pulse_t'(EX > 0 ? pq3 : pq2);", "p = pulse_t'(pq2);"),
    ("PIPE 13: source row read for the token a cycle early", "sidR_r[i] <= (EX > 0) ? e4.sid : e3b.sid;", "sidR_r[i] <= e3b.sid;"),
    # --- the ring-row reads (128-129), the frame write selected ahead (130-131)
    ("ring index copy for the time-offset row a cycle early", "sidT_r[i] <= e2.sid;", "sidT_r[i] <= e1.sid;"),
    ("ring index copy for the source row a cycle early", "sidR_r[i] <= (EX > 0) ? e4.sid : e3b.sid;", "sidR_r[i] <= (EX > 0) ? e4b.sid : e3.sid;"),
    ("frame write selected ahead from frame 0", "pr.fwd <= fwd_d[FSD-1][r.fi*PW +: PW];", "pr.fwd <= fwd_d[FSD-1][0 +: PW];"),
    ("frame write selected ahead never valid", "pr.fwv <= fwe_d[FSD-1][r.fi];", "pr.fwv <= 1'b0;"),
    # --- pass N (build 14's player groups). A: target index and address after the decision (TD = 2
    # at DK >= 8: r1, r4 and the examples; r2, r3 have DK = 6 and keep the one-cycle form)
    ("TD 2: target address without the table base", "if (dF2_r) tad_r <= TAWX'(cd_r.tbase + didx_r);",
     "if (dF2_r) tad_r <= TAWX'(didx_r);"),
    ("TD 2: index bits not masked by their validity", "wbv_r <= ws_e & bv_e;", "wbv_r <= bv_e;"),
    ("TD 2: index taken in the decision cycle (bits a cycle old)", "if (dF_r) didx_r <= didxB;", "if (dF) didx_r <= didxB;"),
    ("TD 2: index bits beyond the count not zero", "if (j < cd_r.nbits) didxB[j] = wbv_r[cd_r.bits[j*BIW +: BIW]];",
     "didxB[j] = wbv_r[cd_r.bits[j*BIW +: BIW]];"),
    ("TD 2: target word taken a cycle early", "lk2_r <= (TD == 0) ? dF_r : dF3_r;", "lk2_r <= (TD == 0) ? dF_r : dF2_r;"),
    # B: the start decisions from registered readiness
    ("A waits for the target: without the cycle after the decision", "(dec_e && !dF_r && dcge_r)", "(dec_e && dcge_r)"),
    ("decision count compare one early", "dcge_r <= ((dn == 5'h1f) ? dn : dn + 1'b1) >= DK;", "dcge_r <= ((dn == 5'h1f) ? dn : dn + 1'b1) >= DK - 1;"),
    ("minimum length flag a cycle early", "fwn_r  <= ((wc_r >= 3'd6) ? 3'd7 : wc_r + 3'd2) >= L_MIN;",
     "fwn_r  <= ((wc_r >= 3'd6) ? 3'd7 : wc_r + 3'd2) >= L_MIN - 1;"),
    ("minimum length flag set at an entry", "fwn_r <= 2 >= L_MIN;", "fwn_r <= 1'b1;"),
    ("head-ready select copy not advanced", "chB_r <= chB_r + bF;", "chB_r <= chB_r;"),
    ("an arrival leaves its slot ready", "cq_due3[i] <= i1.dle[3];  cq_dr[i] <= 1'b0;", "cq_due3[i] <= i1.dle[3];  cq_dr[i] <= 1'b1;"),
    ("head ready without its valid", "hdH = hdV_r && cq_dr[chB_r];", "hdH = cq_dr[chB_r];"),
    # C: the sequencer's fault word formed a cycle later from registered conditions
    ("missing target's fault block from the successor index", "else if (fr_mt)   begin s.fk = 2'd3; s.fb = fr_cb; end",
     "else if (fr_mt)   begin s.fk = 2'd3; s.fb = fr_si; end"),
    ("missing block at a command start not a fault", "fr_bm <= bF && hm_r;", "fr_bm <= 1'b0;"),
    # (146 is not observable: a late command start is always preceded by its queued or
    #  short record in an earlier cycle, so its fault word is never the first fault)
    ("late command start's block from the running block", "else if (fr_lb)   begin s.fk = 2'd0; s.fb = fr_hb; end",
     "else if (fr_lb)   begin s.fk = 2'd0; s.fb = fr_cb; end"),
    # D: len - 4 written from a register a cycle after the word store
    ("WLM3: len - 4 written a cycle early (the previous word's)", "if (WLM3 && cw3_v) wlm_r[cw3_slot] <= wlq_r;",
     "if (WLM3 && cw2_v) wlm_r[cw2_slot] <= wlq_r;"),
    # E: rA <= 1 from a registered low-part flag; the hand-over's "entries" flag of a repeat registered
    ("rA low part <= 2 flag: window one too wide", "rAl2_r <= rAl_r >= RL'(1) && rAl_r <= RL'(3);", "rAl2_r <= rAl_r <= RL'(3);"),
    ("rA low part <= 2 flag: load compare <= 1", "rAl2_r <= c[RL-1:0] <= RL'(2);", "rAl2_r <= c[RL-1:0] <= RL'(1);"),
    ("rA <= 1 without the negative high part", "rAle1_r <= rAh_r[RW-RL-1] || (rAhz_r && rAl2_r);", "rAle1_r <= rAhz_r && rAl2_r;"),
    ("repeat's entries flag not loaded at a successor", "cd_r <= S_r;  nzC_r <= nzS_r; end", "cd_r <= S_r; end"),
    ("repeat's entries flag not loaded at a command", "cd_r <= hW_r; nzC_r <= nzH_r; end", "cd_r <= hW_r; end"),
]

# the copy-equality self-check of the RTL (simulation only) would stop every run of a mutated
# copy at once; mutants are judged on the replay's records, so it is removed for them
COPY_CHECK = """      if (chW_r != ch_r || chX_r != ch_r || lkD_r != lk_r || lkA_r != lk_r || runH_r != run_r
          || qzb_r != qz_r || qzT_r != qz_r || bFa_r != {NS{bF_r}} || le0p_r != le_r[0] || ltf_v != lt_v)
         $fatal(1, "qick2_player: a replicated register differs from its original (t=%0d)", tm_r);
"""
SPLIT_CHECK = """      if (rAlz_r != (rAl_r == 0) || rAhz_r != (rAh_r == 0) || rAhd_r != rAh_r - 1)
         $fatal(1, "qick2_player: split rA counter flags differ (t=%0d)", tm_r);
"""
STEP3_CHECKS = ["""      if (gAn != (!last_r || (isLook ? (dec_e && lrn) : (isFetch ? (((wc_r == 3'd7) ? 3'd7 : wc_r + 1'b1) >= L_MIN) : 1'b1)))
          || hdH != (vHn && dueHn && rdHn) || chB_r != ch_r)
         $fatal(1, "qick2_player: start decision's registered readiness differs (t=%0d)", tm_r);
      if (rAl2_r != (rAl_r <= 2) || (run_r && nzC_r != (cd_r.n != 0)))
         $fatal(1, "qick2_player: registered rA low part <= 2 or entry count flag differs (t=%0d)", tm_r);
      if (bEnt && c_cmd_r !== c_cmdX_r) $fatal(1, "qick2_player: command entry's end count not from its word's length (t=%0d)", tm_r);
""", """      if (c_kindF != c_kind || cq_roomH_r != cq_room_r) $fatal(1, "qick2_player: a pass-M copy differs (t=%0d)", tm_r);
      if (i1.v && i1.cm != ({1'b0, i1.cb} >= nb_r)) $fatal(1, "qick2_player: missing-block flag of the input differs (t=%0d)", tm_r);
""", """      for (int i = 0; i < NS; i++)
         if (sidT_r[i] != e3.sid || sidR_r[i] != (EX > 0 ? e4b.sid : e4.sid)) $fatal(1, "qick2_player: ring index copy differs (t=%0d)", tm_r);
""", """      if (SlenD_r != Slen_r || (run_r && wc_r >= 3 && D_succ_r != DsP_r))
         $fatal(1, "qick2_player: successor end in two parts differs (t=%0d)", tm_r);
""", """      if ((TD == 0 ? dF_r : dF3_r) && (didx_r != didxO_r || tad_r != TAWX'(cd_r.tbase + didxO_r)))
         $fatal(1, "qick2_player: target index or address differs from the decision's (t=%0d)", tm_r);
      if (run_r && wc_r >= 3 && condC_r != condP_r) $fatal(1, "qick2_player: two-stage loop condition differs (t=%0d)", tm_r);
""", """      if (rp[2*MP-1].v && rp[2*MP-1].endp != BUW'(rp[2*MP-1].tabs) + BUW'(rp[2*MP-1].dur))
         $fatal(1, "qick2_player: end of pulse formed early differs (t=%0d)", tm_r);
""", """      for (int k = 0; k < 4; k++)
         if (i1.v && i1.dle[k] != (i1.dx <= KE - 1 + k)) $fatal(1, "qick2_player: command flag dx <= KE - 1 + %0d differs (t=%0d)", k, tm_r);
      if (i1.v && i1.dlc != (i1.dx < CNOTICE)) $fatal(1, "qick2_player: command flag dx < CNOTICE differs (t=%0d)", tm_r);
""", """      if (cvA_r != {CMDQ{i1.v && i1.cv}} || roomA_r != {CMDQ{cq_room_r}} || chT_r != ch_r || chT1_r != ch_r + 1'b1)
         $fatal(1, "qick2_player: a queue-control copy differs from its original (t=%0d)", tm_r);
""", """      if (hmD_r != hm_r || hmC_r != hm_r || hmA_r != hm_r || dhpE_r != dhp_r || dhpH_r != dhp_r
          || fmnzR_r != fmnz_r || prpL_r != prp_r || prpH_r != prp_r)
         $fatal(1, "qick2_player: a control-register copy differs from its original (t=%0d)", tm_r);
""", """      if (|qzb_r && !(&qzb_r) && $countones(qst) != 1)
         $fatal(1, "qick2_player: queued commands due now are not one run of slots (t=%0d)", tm_r);
""", """      if (pr.v && (pr.fwv != fwe_d[FSD][pr.fi] || (pr.fwv && pr.fwd != fwd_d[FSD][pr.fi*PW +: PW])))
         $fatal(1, "qick2_player: frame write selected ahead differs (t=%0d)", tm_r);
""", """      if (accx_on && acc_x[i][j] !== acc_r[i][j])
         $fatal(1, "qick2_player: accumulator %0d/%0d differs from the reset one (t=%0d)", i, j, tm_r);
""", """      if (i1.v && i1.xsle != (i1.xs <= 0)) $fatal(1, "qick2_player: slot-write flag xs <= 0 differs (t=%0d)", tm_r);
      if (i1.tio != (i1.tv ? NS'(1) << i1.ti : '0)) $fatal(1, "qick2_player: slot-write one-hot differs (t=%0d)", tm_r);
""", """      for (int i = 0; i < NS; i++)
         if ((e3b.v && trow_r[i] != ring_r[e3b.sid][i]) || (e5.v && rrow_r[i] != ring_r[e5.sid][i]))
            $fatal(1, "qick2_player: snapshot row read ahead differs from the ring (t=%0d)", tm_r);
""", """      for (int i = 0; i < CMDQ; i++)
         if (cq_v[i] && cq_lz[i] && (cq_hm[i] != cq_hd[i] - 1 || cq_dz[i] != (cq_hd[i] == 0) || cq_deq[i] != (cq_hd[i] == XHB)
                                     || cq_dgt[i] != (cq_hd[i] > XHB) || cq_dlt[i] != (cq_hd[i] < -XHB)))
            $fatal(1, "qick2_player: command counter %0d steps with stale hi - 2 or flags (t=%0d)", i, tm_r);
      if (ctl_oh_r != CMDQ'(1) << ctl_r || cq_room_r != (cqn_r < CMDQ))
         $fatal(1, "qick2_player: registered arrival slot or room differs (t=%0d)", tm_r);
      if (hdV_r != cq_v[ch_r] || (hdV_r && (hdT_r != cq_T[ch_r] || hdB_r != cq_b[ch_r])))
         $fatal(1, "qick2_player: registered queue head differs (t=%0d)", tm_r);
"""]

def main():
    work = os.path.abspath(sys.argv[1])
    os.makedirs(work, exist_ok=True)
    src = open(SRC).read()
    for chk in [COPY_CHECK, SPLIT_CHECK] + STEP3_CHECKS:
        if src.count(chk) != 1:
            raise SystemExit("self-check block not found once")
        src = src.replace(chk, "")
    only = os.environ.get("MUTANTS")        # e.g. MUTANTS=6 to rerun one
    caught = ran = 0
    for k, (name, old, new) in enumerate(MUTANTS):
        if only is not None and str(k) not in only.split(","):
            continue
        if src.count(old) != 1:
            raise SystemExit(f"mutant {k}: pattern found {src.count(old)} times")
        path = os.path.join(work, f"mut{k}.sv")
        ran += 1
        open(path, "w").write(src.replace(old, new))
        env = dict(os.environ, QICK2_PLAYER_RTL=path)
        r = subprocess.run([sys.executable, os.path.join(HERE, "replay.py"), os.path.join(work, f"m{k}")]
                           + sys.argv[2:], env=env, capture_output=True, text=True)
        last = [l for l in r.stdout.splitlines() if l.startswith("total")]
        failed = r.returncode != 0
        caught += failed
        print(f"mutant {k} ({name}): {'caught' if failed else 'NOT CAUGHT'}; {last[-1] if last else r.stderr[-300:]}")
    print(f"{caught} of {ran} mutants caught")
    return 0 if caught == ran else 1


if __name__ == "__main__":
    sys.exit(main())
