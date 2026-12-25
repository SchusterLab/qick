// Bench of the QICK II streaming hardware: N players (qick2_player STREAM = 1) with their channels
// (q2_stream_ch), the shared reader (q2_stream_rd), one more client that takes plain words (the
// conductor's) and a memory with random stalls. bench.py writes the vector file and compares every
// record with the emulator. The cycles at which each header and each record became visible to the
// player are printed too: the emulator is run with them, so late data is compared cycle for cycle.
//   +VEC= +OUT= +STALL=0|1|2 (none, as measured, worse) +SEED= +STOP=ns +STOPFOR=ns (memory stands still)
`timescale 1ps/1ps
module tb_stream;
parameter int N = 1;
parameter int OUTST = 4;
parameter bit FRM = 0;             // players with the frame ledger
parameter bit [63:0] NFS = {16{4'd8}};      // FRM: frames of channel g in bits 4g+3:4g (bench.py --frames=3,8,1)
parameter int RBW = 4;
localparam int TW = 48, PAW = 8, SAW = 12, BAW = 8, TAW = 8, NC = N + 1, CW = $clog2(NC);
localparam int MB = 18;                          // memory: 2^18 beats of 32 B
logic gclk = 0, mclk = 0;
always #930 gclk = ~gclk;
initial begin #417; forever #1500 mclk = ~mclk; end
string vec, out;  int fd, fo, r, stall_mode = 1, seed = 1;  longint stop_at = 0, stop_for = 0;
int rs;                                          // random state of the memory

// ------------------------------------------------------------------ memory
logic [255:0] mem [1 << MB];
logic mrst = 1;
logic [31:0] araddr;  logic arvalid, arready = 0;  logic [255:0] rdata;  logic rlast = 0, rvalid = 0, rerr;
logic [31:0] aq [$];  longint tq [$];
longint tfree = 0, nref, nhog, maxwait = 0, nburst = 0;
function automatic int rnd(int n); rnd = $urandom(rs) % n; rs = rs * 1103515245 + 12345; endfunction
always @(posedge mclk) begin
   if (arvalid && arready) begin aq.push_back(araddr);  tq.push_back($time); end
   arready <= #1 (aq.size() < 10) && (stall_mode == 0 || rnd(4) != 0);
end
initial begin
   longint t;  logic [31:0] a;  int gap;
   nref = 3000000;  nhog = 20000000;
   forever begin
      @(posedge mclk);
      if (aq.size() != 0) begin
         a = aq.pop_front();  t = tq.pop_front();
         // latency without load 70 ns and up; a burst every 148 ns; refresh 400 ns every 7.8 us; another
         // master 2.7 us about every 50 us (worse: 1 us latency, 4 us every 25 us)
         if (stall_mode != 0) begin
            gap = 13 + rnd(4);
            if ($time > nref) begin gap += 133;  nref = nref + 7800000; if (nref < $time) nref = $time + 7800000; end
            if ($time > nhog) begin gap += stall_mode == 2 ? 1333 : 900;  nhog = $time + 1000 * ((stall_mode == 2) ? 15000 + rnd(20000) : 30000 + rnd(40000)); end
            repeat (gap) @(posedge mclk);
         end
         while ($time < t + (stall_mode == 2 ? 1000000 : 70000)) @(posedge mclk);
         while (stop_for != 0 && $time > stop_at && $time < stop_at + stop_for) @(posedge mclk);
         if (a[9:0] != 0 || a[31:MB+5] != (32'h4A000000 >> (MB + 5))) $fatal(1, "bad address %h", a);
         for (int i = 0; i < 32; i++) begin
            if (stall_mode != 0) while (rnd(40) == 0) begin rvalid <= #1 0;  @(posedge mclk); end
            rvalid <= #1 1;  rdata <= #1 mem[a[MB+4:5] + i];  rlast <= #1 i == 31;
            @(posedge mclk);
         end
         rvalid <= #1 0;  rlast <= #1 0;
         if ($time - t > maxwait) maxwait = $time - t;
         nburst++;
      end
   end
end

// ------------------------------------------------------------------ shared reader
logic t_we = 0;  logic [CW+3:0] t_addr;  logic [21:0] t_base;  logic [28:0] t_len;
wire [NC-1:0] c_oseq, c_seq, c_eos, c_we;  wire [NC*4-1:0] c_oidx;  wire [NC*6-1:0] c_rdb, c_start;
wire [NC*13-1:0] c_vis;  wire [RBW+4:0] c_waddr;  wire [255:0] c_wdata;
q2_stream_rd #(.N(NC), .RBW(RBW), .OUT(OUTST)) rd (.clk(mclk), .rst(mrst), .t_we(t_we), .t_addr(t_addr), .t_base(t_base), .t_len(t_len),
   .c_oseq(c_oseq), .c_oidx(c_oidx), .c_rdb(c_rdb), .c_seq(c_seq), .c_start(c_start), .c_vis(c_vis), .c_eos(c_eos),
   .c_we(c_we), .c_waddr(c_waddr), .c_wdata(c_wdata), .araddr(araddr), .arvalid(arvalid), .arready(arready),
   .rdata(rdata), .rresp(2'b00), .rlast(rlast), .rvalid(rvalid), .rerr(rerr));

// ------------------------------------------------------------------ players and channels
logic rst = 1;  logic [TW-1:0] t_now = '0;
logic [N-1:0] sel = '0;
logic pt_we = 0, st_we = 0, bt_we = 0, tt_we = 0, sp_we = 0, dp_we = 0, prep = 0;
logic [15:0] wa;  logic [1023:0] wd;  int a1, a2, a3, a4, a5;
typedef struct { int t; int k; longint a, b, c; } ev_t;
ev_t evq [N][$];
int ncyc;
logic run = 0;
wire [N-1:0] fin;
string csname;
generate for (genvar g = 0; g < N; g++) begin : G
   localparam int NF = FRM ? int'(NFS[4*g +: 4]) : 2;
   logic cmd_valid = 0;  logic [BAW-1:0] cmd_blk;  logic [TW-1:0] cmd_time;
   logic [3:0] slot_we = '0;  logic [127:0] slot_wdata;
   logic tslot_valid = 0;  logic [2:0] tslot_idx;  logic [31:0] tslot_data;  logic [TW-1:0] tslot_time;
   logic [NF-1:0] frame_we = '0;  logic [32*NF-1:0] frame_wdata;  logic fp_we = 0;  logic [3:0] fp_idx;  logic [31:0] fp_data;  logic [15:0] bus_we = '0, bus_wdata;
   wire so_valid, sh_we, sh_room, sr_we, sr_room, su_valid, su_hdr, rdy, ferr;  wire [3:0] so_idx;
   wire [39:0] sh_dat;  wire [61:0] sr_dat;  wire [TW-1:0] su_t;  wire [SAW:0] su_lo;  wire [31:0] su_rec;
   wire ps_valid;  wire [TW-1:0] ps_t, ps_sched;  wire [3:0] ps_sub;  wire [51:0] ps_tabs;  wire [52:0] ps_prev_end;
   wire [31:0] ps_freq, ps_phase, ps_frame, ps_ph0, ps_gain, ps_dur;  wire [15:0] ps_env;
   wire [BAW-1:0] ps_blk;  wire [SAW+1:0] ps_addr;  wire [PAW-1:0] ps_pulse;
   wire fl_valid, fl_late, fl_overlap, fl_stale, fl_underrun, ff_valid, ff_addr_valid;  wire [TW-1:0] fl_t, ff_t;
   wire [1:0] ff_kind;  wire [BAW-1:0] ff_blk;  wire [SAW+1:0] ff_addr;
   wire tr_s_valid, tr_l_valid, tr_a_valid, tr_b_valid, tr_bm_valid, tr_d_valid, tr_d_ok, tr_g_valid, tr_y_valid, tr_u_valid;
   wire [BAW-1:0] tr_s_blk, tr_a_blk, tr_am_idx, tr_b_blk, tr_d_blk, tr_c_blk, tr_g_blk, tr_y_blk, tr_u_blk, tr_q_blk;
   wire [2:0] tr_l_slot;  wire [3:0] tr_q_n;  wire [SAW:0] tr_u_a;  wire [SAW+1:0] tr_c_idx;
   wire [TW-1:0] tr_s_sched, tr_seq_t, tr_a_sched, tr_b_sched, tr_d_t, tr_d_sched, tr_c_t, tr_c_S, tr_g_t, tr_g_sched, tr_u_t, tr_q_t, tr_q_sched;
   wire [1:0] tr_am_kind, tr_c_kind;
   qick2_player #(.CHIRP(1'b0), .SLIM(1'b1), .STREAM(1'b1), .FRM(FRM), .NF(NF), .FIW(FRM ? 4 : 2)) p (
      .fp_we(fp_we || (prep && sel[g])), .fp_idx(prep ? wa[3:0] : fp_idx), .fp_data(prep ? wd[31:0] : fp_data), .frm_q(), .ps_upd(),
      .clk(gclk), .rst(rst), .t_now(t_now),
      .pt_we(pt_we && sel[g]), .pt_addr(wa[PAW-1:0]), .pt_data(wd), .st_we(st_we && sel[g]), .st_addr(wa[SAW-1:0]), .st_data(wd),
      .bt_we(bt_we && sel[g]), .bt_addr(wa[BAW-1:0]), .bt_data(wd), .tt_we(tt_we && sel[g]), .tt_addr(wa[TAW-1:0]), .tt_data(wd),
      .sp_we(sp_we && sel[g]), .sp_slot(wa[4:2]), .sp_lvl(wa[1:0]), .sp_data(wd[31:0]),
      .dp_we(dp_we && sel[g]), .dp_np(wd[PAW:0]), .dp_ns(wd[32 +: SAW+1]), .dp_nb(wd[64 +: BAW+1]),
      .cmd_valid(cmd_valid), .cmd_blk(cmd_blk), .cmd_time(cmd_time), .slot_we(slot_we), .slot_wdata(slot_wdata),
      .tslot_valid(tslot_valid), .tslot_idx(tslot_idx), .tslot_data(tslot_data), .tslot_time(tslot_time),
      .frame_we(frame_we), .frame_wdata(frame_wdata), .bus_we(bus_we), .bus_wdata(bus_wdata),
      .so_valid(so_valid), .so_idx(so_idx), .sh_we(sh_we), .sh_dat(sh_dat), .sh_room(sh_room), .sr_we(sr_we), .sr_dat(sr_dat), .sr_room(sr_room),
      .su_valid(su_valid), .su_hdr(su_hdr), .su_t(su_t), .su_lo(su_lo), .su_rec(su_rec),
      .tr_y_valid(tr_y_valid), .tr_y_blk(tr_y_blk), .tr_u_valid(tr_u_valid), .tr_u_t(tr_u_t), .tr_u_blk(tr_u_blk), .tr_u_a(tr_u_a),
      .ps_valid(ps_valid), .ps_t(ps_t), .ps_sub(ps_sub), .ps_tabs(ps_tabs), .ps_freq(ps_freq), .ps_phase(ps_phase), .ps_frame(ps_frame),
      .ps_ph0(ps_ph0), .ps_gain(ps_gain), .ps_env(ps_env), .ps_dur(ps_dur), .ps_frate(), .ps_grate(), .ps_q(), .ps_sched(ps_sched),
      .ps_blk(ps_blk), .ps_addr(ps_addr), .ps_pulse(ps_pulse), .ps_prev_end(ps_prev_end),
      .fl_valid(fl_valid), .fl_t(fl_t), .fl_late(fl_late), .fl_overlap(fl_overlap), .fl_stale(fl_stale), .fl_underrun(fl_underrun),
      .fl_cmd_lost(), .fl_slot_late(), .ff_valid(ff_valid), .ff_kind(ff_kind), .ff_t(ff_t), .ff_blk(ff_blk), .ff_addr_valid(ff_addr_valid),
      .ff_slot(), .ff_addr(ff_addr), .st_run(), .st_blk(), .st_pending(),
      .tr_l_valid(tr_l_valid), .tr_l_slot(tr_l_slot), .tr_s_valid(tr_s_valid), .tr_s_blk(tr_s_blk), .tr_s_sched(tr_s_sched), .tr_seq_t(tr_seq_t),
      .tr_a_valid(tr_a_valid), .tr_a_blk(tr_a_blk), .tr_a_sched(tr_a_sched), .tr_am_kind(tr_am_kind), .tr_am_idx(tr_am_idx),
      .tr_b_valid(tr_b_valid), .tr_b_blk(tr_b_blk), .tr_b_sched(tr_b_sched), .tr_bm_valid(tr_bm_valid),
      .tr_q_n(tr_q_n), .tr_q_blk(tr_q_blk), .tr_q_sched(tr_q_sched), .tr_q_t(tr_q_t),
      .tr_d_valid(tr_d_valid), .tr_d_t(tr_d_t), .tr_d_blk(tr_d_blk), .tr_d_sched(tr_d_sched), .tr_d_ok(tr_d_ok),
      .tr_c_kind(tr_c_kind), .tr_c_t(tr_c_t), .tr_c_blk(tr_c_blk), .tr_c_idx(tr_c_idx), .tr_c_S(tr_c_S),
      .tr_g_valid(tr_g_valid), .tr_g_t(tr_g_t), .tr_g_blk(tr_g_blk), .tr_g_sched(tr_g_sched));
   q2_stream_ch #(.RBW(RBW)) ch (.mclk(mclk), .m_we(c_we[g]), .m_waddr(c_waddr), .m_wdata(c_wdata), .m_oseq(c_oseq[g]), .m_oidx(c_oidx[4*g +: 4]),
      .m_rdb(c_rdb[6*g +: 6]), .m_seq(c_seq[g]), .m_start(c_start[6*g +: 6]), .m_vis(c_vis[13*g +: 13]), .m_eos(c_eos[g]),
      .gclk(gclk), .grst(rst), .so_valid(so_valid), .so_idx(so_idx), .sh_we(sh_we), .sh_dat(sh_dat), .sh_room(sh_room),
      .sr_we(sr_we), .sr_dat(sr_dat), .sr_room(sr_room), .w_valid(), .w_data(), .w_ready(1'b0), .rdy(rdy), .ferr(ferr), .lvl());
   assign fin[g] = fl_valid && fl_t == TW'(ncyc - 1);
   // inputs of cycle t_now + 1, set just after the clock edge
   int nop = 0, npo = 0, lh = -1, lr = -1, lhp = -1, lrp = -1, lowl = 99999, trdy = -1;  bit rdyseen = 0;
   int tn;
   always @(posedge gclk) begin
      #120;
      cmd_valid = 0;  slot_we = '0;  tslot_valid = 0;  frame_we = '0;  bus_we = '0;  fp_we = 0;
      tn = t_now[31:0];                     // (xsim: comparing the queue's head with a cast of t_now fails)
      while (run && evq[g].size() != 0) begin
         ev_t e;
         if (evq[g][0].t != tn) break;
         e = evq[g].pop_front();
         case (e.k)
            "c": begin cmd_valid = 1;  cmd_blk = e.a;  cmd_time = e.b; end
            "w": begin slot_we[e.a] = 1;  slot_wdata[32*e.a +: 32] = e.b; end
            "W": begin tslot_valid = 1;  tslot_idx = e.a;  tslot_data = e.b;  tslot_time = e.c; end
            "f": begin frame_we[e.a] = 1;  frame_wdata[32*e.a +: 32] = e.b; end
            "q": begin fp_we = 1;  fp_idx = e.a;  fp_data = e.b; end
            "r": begin bus_we[e.a] = 1;  bus_wdata[e.a] = e.b; end
         endcase
      end
   end
   always @(posedge gclk) if (!run) begin nop = 0; npo = 0; lh = -1; lr = -1; rdyseen = 0; lowl = 99999; end
   else begin
      // what the player can see: header (used by the decision of this model cycle), record (of the cycle before)
      if (p.hrdy_r && (nop != lhp || npo != lh)) begin $fdisplay(fo, "%0d H %0d %0d %0d", g, nop, npo, t_now);  lhp = nop;  lh = npo; end
      if (p.rec_v && (nop != lrp || int'(p.er_r) != lr)) begin $fdisplay(fo, "%0d R %0d %0d %0d", g, nop, p.er_r, t_now - 1);  lrp = nop;  lr = p.er_r; end
      if (p.popH) npo++;
      if (so_valid) begin nop++;  rdyseen = 0; end
      if (rdy && !rdyseen) begin rdyseen = 1;  $fdisplay(fo, "%0d Y %0d %0d", g, nop, t_now); end
      if (rdyseen && !ch.g_eos && ch.act && $signed(ch.lvl) < lowl) lowl = $signed(ch.lvl);
      if (tr_s_valid) $fdisplay(fo, "%0d 0 0 %0d short %0d %0d", g, tr_seq_t, tr_s_blk, tr_s_sched);
      if (tr_l_valid) $fdisplay(fo, "%0d 0 1 %0d slotLate %0d", g, tr_seq_t, tr_l_slot);
      if (tr_y_valid) $fdisplay(fo, "%0d 1 0 %0d missh %0d", g, tr_seq_t, tr_y_blk);
      if (tr_a_valid) $fdisplay(fo, "%0d 1 0 %0d bound %0d %0d", g, tr_seq_t, tr_a_blk, tr_a_sched);
      if (tr_am_kind != 0) $fdisplay(fo, "%0d 1 1 %0d miss%0d %0d", g, tr_seq_t, tr_am_kind, tr_am_idx);
      if (tr_b_valid) $fdisplay(fo, "%0d 2 0 %0d cmd %0d %0d", g, tr_seq_t, tr_b_blk, tr_b_sched);
      if (tr_bm_valid) $fdisplay(fo, "%0d 2 1 %0d miss1 %0d", g, tr_seq_t, tr_b_blk);
      if (tr_q_n != 0) $fdisplay(fo, "%0d 2 2 %0d queued %0d %0d", g, tr_q_t, tr_q_blk, tr_q_sched);
      if (tr_d_valid) $fdisplay(fo, "%0d 3 0 %0d decide %0d %0d %0d", g, tr_d_t, tr_d_blk, tr_d_sched, tr_d_ok);
      if (tr_u_valid) $fdisplay(fo, "%0d 4 0 %0d missr %0d %0d", g, tr_u_t, tr_u_a, tr_u_blk);
      if (tr_c_kind == 1) $fdisplay(fo, "%0d 4 1 %0d misse %0d %0d", g, tr_c_t, tr_c_idx, tr_c_blk);
      if (tr_c_kind == 2) $fdisplay(fo, "%0d 4 1 %0d missp %0d %0d", g, tr_c_t, tr_c_idx, tr_c_blk);
      if (tr_c_kind == 3) $fdisplay(fo, "%0d 4 1 %0d order %0d %0d %0d", g, tr_c_t, tr_c_blk, tr_c_idx, tr_c_S);
      if (tr_g_valid) $fdisplay(fo, "%0d 5 0 %0d gap %0d %0d", g, tr_g_t, tr_g_blk, tr_g_sched);
      if (ps_valid) $fdisplay(fo, "%0d 5 0 %0d p %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d", g, ps_t, ps_sched, ps_sub, ps_blk, ps_addr, ps_pulse,
                              ps_freq, ps_phase, ps_gain, ps_env, ps_dur, ps_frame, ps_ph0, ps_prev_end);
   end
   task automatic summary();
      $fdisplay(fo, "%0d F %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d", g, fl_late, fl_overlap, fl_stale, fl_underrun, ff_valid, ff_kind, ff_t, ff_blk, ff_addr_valid, ff_addr);
      $fdisplay(fo, "%0d U %0d %0d %0d %0d %0d %0d %0d", g, su_valid, su_hdr, su_t, su_lo, su_rec, ferr, lowl * 8);
   endtask
end endgenerate

// ---- the plain-word client
logic wo_valid = 0;  logic [3:0] wo_idx;  wire w_valid;  wire [63:0] w_data;  logic w_ready = 0;  logic wchk = 0;  int wn = 0, wbad = 0, wbase = 0, wlen = 0;
q2_stream_ch #(.RBW(RBW), .RAW(1'b1)) cc (.mclk(mclk), .m_we(c_we[N]), .m_waddr(c_waddr), .m_wdata(c_wdata), .m_oseq(c_oseq[N]), .m_oidx(c_oidx[4*N +: 4]),
      .m_rdb(c_rdb[6*N +: 6]), .m_seq(c_seq[N]), .m_start(c_start[6*N +: 6]), .m_vis(c_vis[13*N +: 13]), .m_eos(c_eos[N]),
      .gclk(gclk), .grst(1'b0), .so_valid(wo_valid), .so_idx(wo_idx), .sh_we(), .sh_dat(), .sh_room(1'b1),
      .sr_we(), .sr_dat(), .sr_room(1'b1), .w_valid(w_valid), .w_data(w_data), .w_ready(w_ready), .rdy(), .ferr(), .lvl());
always @(posedge gclk) begin
   if (w_valid && w_ready && !wo_valid) begin
      if (w_data !== mem[wbase * 32 + wn / 4][64 * (wn % 4) +: 64] || wn >= wlen) wbad++;
      wn++;
   end
   w_ready <= #1 $urandom_range(3) != 0;
end

task automatic gtick(); @(posedge gclk); #100; endtask
generate for (genvar g = 0; g < N; g++) begin : S
   initial forever begin @(negedge run);  G[g].summary(); end
end endgenerate
string tok;  longint unsigned v64;  ev_t e;  int nrun;
initial begin
   if (!$value$plusargs("VEC=%s", vec)) vec = "vec.txt";
   if (!$value$plusargs("OUT=%s", out)) out = "out.txt";
   void'($value$plusargs("STALL=%d", stall_mode));  void'($value$plusargs("SEED=%d", seed));
   rs = seed * 7919 + 3;
   fd = $fopen(vec, "r");  fo = $fopen(out, "w");
   if (fd == 0) $fatal(1, "cannot open %s", vec);
   repeat (20) @(posedge mclk);  #1 mrst = 0;
   repeat (4) gtick();
   while ($fscanf(fd, "%s", tok) == 1) begin
      case (tok)
         "case": begin r = $fscanf(fd, "%s %d", csname, ncyc);  $fdisplay(fo, "case %s", csname); for (int i = 0; i < N; i++) evq[i].delete(); end
         "mem":  begin string mf; r = $fscanf(fd, "%s", mf);  $readmemh(mf, mem); end
         "stop": begin r = $fscanf(fd, "%d %d", a1, a2);  stop_at = a1;  stop_for = a2; end   // cycles from the case's start
         "ch":   begin r = $fscanf(fd, "%d", a1);  sel = '0;  sel[a1] = 1; a5 = a1; end
         "p": begin r = $fscanf(fd, "%d %h", a1, wd);  wa = a1;  pt_we = 1;  gtick();  pt_we = 0; end
         "s": begin r = $fscanf(fd, "%d %h", a1, wd);  wa = a1;  st_we = 1;  gtick();  st_we = 0; end
         "b": begin r = $fscanf(fd, "%d %h", a1, wd);  wa = a1;  bt_we = 1;  gtick();  bt_we = 0; end
         "g": begin r = $fscanf(fd, "%d %h", a1, wd);  wa = a1;  tt_we = 1;  gtick();  tt_we = 0; end
         "P": begin r = $fscanf(fd, "%d %d", a1, v64);  wa = a1;  wd = v64;  prep = 1;  gtick();  prep = 0; end
         "k": begin r = $fscanf(fd, "%d %d %d", a1, a2, v64);  wa = a1 * 4 + a2;  wd = v64;  sp_we = 1;  gtick();  sp_we = 0; end
         "d": begin r = $fscanf(fd, "%d %d %d", a1, a2, a3);  wd = '0;  wd[31:0] = a1;  wd[63:32] = a2;  wd[95:64] = a3;  dp_we = 1;  gtick();  dp_we = 0; end
         "T": begin r = $fscanf(fd, "%d %d %d %d", a1, a2, a3, a4);  @(posedge mclk);  #1 t_we = 1;  t_addr = {CW'(a1), 4'(a2)};  t_base = a3 + (32'h4A000000 >> 10);  t_len = a4;
                    @(posedge mclk);  #1 t_we = 0;  if (a1 == N) begin wbase = a3;  wlen = a4; end gtick(); end
         "raw": begin r = $fscanf(fd, "%d", a1);  wn = 0;  wo_idx = a1;  wo_valid = 1;  gtick();  wo_valid = 0; end
         "c", "f", "w", "W", "r", "q": begin
            e.k = tok[0];  e.c = 0;
            r = $fscanf(fd, "%d %d %d", e.t, e.a, e.b);  if (tok == "W") r = $fscanf(fd, "%d", e.c);
            evq[a5].push_back(e);
         end
         "run": begin
            stop_at = $time + (stop_at + 8) * 1860;  stop_for = stop_for * 1860;
            rst = 1;  t_now = -TW'(8);  run = 0;  repeat (8) begin gtick();  t_now = t_now + 1; end
            run = 1;  rst = 0;  nrun = 0;
            // (t_now changes after the edge at #100, the inputs of that cycle at #120)
            while (!(&fin) && nrun < ncyc + 300) begin gtick();  t_now = t_now + 1;  nrun++; end
            if (!(&fin)) $fdisplay(fo, "NO_END");
            run = 0;  #10;
            rst = 1;  stop_at = 0;  stop_for = 0;
            $fdisplay(fo, "end %0d", nrun);
         end
         "rawend": begin repeat (4000) gtick();  $fdisplay(fo, "raw %0d %0d %0d", wn, wbad, wlen); end
         default: $fatal(1, "bad token %s", tok);
      endcase
   end
   $fdisplay(fo, "mem %0d bursts, longest wait %0d ns, rerr %0d", nburst, maxwait / 1000, rerr);
   $fclose(fo);  $finish;
end
endmodule
