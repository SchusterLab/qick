// qick2_bias_player: timed player for the slow precision bias DACs (QICK II, lab only).
//
// Design, rules and register map: slab/notes/qick2-bias-realtime.md (section 7, "as built").
// Reference model: qick_lib/qick/qick2/bias_emu.py.  Simulation: slab/sim/bias_player/.
// Simulated only (xsim 2024.1); never synthesised or run on a board.
//
// Today's QICK box (ZCU216 RF board): eight DAC11001A on ONE SPI bus, an 8:1 bus switch
// selected by S0-S2, LDAC grounded.  Defaults below are for that board.  A board with one
// bus per DAC is N_BUS = N_DAC (then SEL_W is 1 and the select output is unused) and,
// without SDO, RB_EN = 0.
//
// Grid (defaults, clk = tProc timing clock 430.08 MHz):
//   T     = CLK_DIV clocks = 16 clocks = 37.2 ns (SCLK 26.88 MHz)
//   slot  = SLOT_T T       = 36 T = 576 clocks = 1.339 us, one 32-bit frame
//   cycle = DPB DAC slots + one readback slot of 2 frames at SCLK/RB_DIV
//         = 8 x 576 + 2 x 36 x 32 = 6912 clocks = 16.07 us  (62.2 kHz per DAC)
//   With RB_EN = 0: 8 x 576 = 4608 clocks = 10.71 us (93.3 kHz per DAC).
//
// One clock domain.  Plain register ports (no AXI-Lite: see the note).
`timescale 1ns/1ps
`default_nettype none

module qick2_bias_player #(
    parameter int N_DAC   = 8,
    parameter int N_BUS   = 1,
    parameter int CLK_DIV = 16,    // clocks per SCLK period (even)
    parameter int SLOT_T  = 36,    // SCLK periods per DAC slot (>= 36)
    parameter int RB_EN   = 1,     // readback slot present
    parameter int RB_DIV  = 2,     // readback SCLK = SCLK / RB_DIV (DAC11001A FSDO = 0: <= 15 MHz)
    parameter int LEAD    = 24,    // clocks between a slot's update computation and its start
    parameter int TW      = 48,    // width of absolute time
    parameter int SAW     = 8,     // schedule memory address width
    parameter int SEL_W   = (N_DAC / N_BUS > 1) ? $clog2(N_DAC / N_BUS) : 1
) (
    input  wire               clk,
    input  wire               rst,           // synchronous; sends nothing, gives the bus to Linux
    input  wire  [TW-1:0]     t_now,         // absolute time, +1 per clock

    // user port (Linux / tProc register file)
    input  wire               u_we,
    input  wire  [11:0]       u_addr,
    input  wire  [31:0]       u_wdata,
    input  wire  [11:0]       u_raddr,
    output logic [31:0]       u_rdata,

    // supervisor port (Linux only: clip window, slew limit, declared start values)
    input  wire               s_we,
    input  wire  [7:0]        s_addr,
    input  wire  [31:0]       s_wdata,

    // timed commands (tProc), trigger and stop
    input  wire               cmd_valid,
    input  wire  [1:0]        cmd_op,        // 1 start at cmd_time, 2 stop
    input  wire  [TW-1:0]     cmd_time,
    input  wire               trig,
    input  wire               stop_in,

    // stock AXI Quad SPI (Linux): ss[2:0] = S0-S2, ss[3] = SYNCn
    input  wire               lx_sclk,
    input  wire               lx_mosi,
    input  wire  [3:0]        lx_ss,
    output logic              lx_miso,

    // DAC bus pins
    output logic [N_BUS-1:0]       bus_sclk,
    output logic [N_BUS-1:0]       bus_sdin,
    output logic [N_BUS-1:0]       bus_syncn,
    output logic [N_BUS*SEL_W-1:0] bus_sel,
    input  wire  [N_BUS-1:0]       bus_sdo,

    output logic              owner_player,
    output logic              running_o
);

    // Reset: applied at the end of a frame in flight, so that a reset never cuts a frame.
    logic rst_i, rst_pend = 1'b0;

    // ------------------------------------------------------------------ constants
    localparam int DPB      = N_DAC / N_BUS;
    localparam int DW       = (N_DAC > 1) ? $clog2(N_DAC) : 1;
    localparam int SLOT_CLK = SLOT_T * CLK_DIV;
    localparam int TRB      = CLK_DIV * RB_DIV;
    localparam int RB_CLK   = RB_EN ? 2 * SLOT_T * TRB : 0;
    localparam int NSL      = DPB + (RB_EN ? 1 : 0);
    localparam int CYCLE    = DPB * SLOT_CLK + RB_CLK;
    localparam int CPD      = 6;                 // engine clocks per DAC update
    localparam int VW       = 44;                // value: 20 integer + 24 fraction bits
    localparam int FB       = 24;
    localparam logic [1:0] M_HOLD = 2'd0, M_SET = 2'd1, M_RAMP = 2'd2;
    localparam logic [2:0] K_LATE = 3'd1, K_CLIP = 3'd2, K_SLEW = 3'd3, K_BUS = 3'd4,
                           K_REFUSED = 3'd5, K_RB = 3'd6;
    localparam logic [3:0] CH_CMD = 4'hF;

    initial begin
        if (N_DAC % N_BUS != 0) $fatal(1, "N_DAC must be a multiple of N_BUS");
        if (CLK_DIV % 2 != 0) $fatal(1, "CLK_DIV must be even");
        if (SLOT_T < 36) $fatal(1, "SLOT_T must be >= 36");
        if (LEAD < N_BUS * CPD + 2 || LEAD > SLOT_CLK - 2) $fatal(1, "LEAD out of range");
        // a readback must land before the next slot-0 update is computed
        if (RB_EN && (70 * TRB + TRB + 4 > RB_CLK - LEAD)) $fatal(1, "readback slot too short");
    end

    // ------------------------------------------------------------------ registers (program, user)
    logic              owner_q, owner_want;
    logic              running;
    logic [TW-1:0]     T0, t0_reg;
    logic [31:0]       trig_delay, len_r;
    logic              trig_en, trig_q;
    logic [15:0]       n0_r, n1_r;
    logic [4:0]        rb_phase;
    logic [7:0]        l_first [N_DAC];
    logic [7:0]        l_count [N_DAC];
    logic signed [31:0] s_base  [N_DAC][2];
    logic signed [31:0] s_step0 [N_DAC][2];
    logic signed [31:0] s_step1 [N_DAC][2];
    // schedule memory: four 32-bit lanes
    logic [31:0]       sm0 [2**SAW];
    logic [31:0]       sm1 [2**SAW];
    logic [31:0]       sm2 [2**SAW];
    logic [31:0]       sm3 [2**SAW];

    // supervisor
    logic [19:0]       v_min  [N_DAC];
    logic [19:0]       v_max  [N_DAC];
    logic [VW-1:0]     v_slew [N_DAC];

    // per-DAC state
    logic [N_DAC-1:0]  valid;
    logic [VW-1:0]     d_value  [N_DAC];
    logic signed [32:0] d_target [N_DAC];
    logic [VW-1:0]     d_rate   [N_DAC];
    logic [1:0]        d_mode   [N_DAC];
    logic [19:0]       d_last   [N_DAC];
    logic [7:0]        d_ptr    [N_DAC];
    logic [TW-1:0]     d_base   [N_DAC];
    logic [15:0]       d_c0     [N_DAC];
    logic [15:0]       d_c1     [N_DAC];
    logic signed [31:0] d_a0    [N_DAC][2];
    logic signed [31:0] d_a1    [N_DAC][2];
    logic [N_DAC-1:0]  d_done;
    logic [19:0]       rb_code  [N_DAC];

    // requests consumed by a DAC's next update (set wins over clear)
    logic [N_DAC-1:0]  init_req, hold_req, load_req, dset_req;
    logic [19:0]       load_code [N_DAC];
    logic [19:0]       dset_code [N_DAC];
    logic [N_DAC-1:0]  rb_req, rb_adopt;

    // flags
    logic [N_DAC-1:0]  f_late, f_clip, f_slew, f_rb;
    logic              f_late_cmd, f_bus, f_refused;
    logic              ff_valid;
    logic [2:0]        ff_kind;
    logic [3:0]        ff_chan;
    logic [TW-1:0]     ff_time;
    logic [TW-1:0]     grid_t;

    // ------------------------------------------------------------------ grid
    logic [15:0] slot_t;
    logic [7:0]  slot_k;
    wire         is_rb     = (RB_EN != 0) && (slot_k == DPB);
    wire [15:0]  slot_len  = is_rb ? 16'(RB_CLK) : 16'(SLOT_CLK);
    wire         slot_last = (slot_t == slot_len - 1);
    wire [7:0]   k_next    = (slot_k == NSL - 1) ? 8'd0 : slot_k + 8'd1;
    wire         bnd       = (slot_t == 0);
    wire         eng_trig  = (k_next < DPB) && (slot_t == slot_len - LEAD - 1);

    always_ff @(posedge clk) begin
        if (rst_i) begin
            slot_t <= '0; slot_k <= '0;
        end else if (slot_last) begin
            slot_t <= '0; slot_k <= k_next;
        end else
            slot_t <= slot_t + 16'd1;
    end

    // ------------------------------------------------------------------ Linux side: sync, idle, conflict
    logic [1:0] lx_ss3_s, lx_sclk_s;
    logic [2:0] lx_sel_s1, lx_sel_s2;
    logic       lx_ss3_p, lx_sclk_p;
    always_ff @(posedge clk) begin
        lx_ss3_s  <= {lx_ss3_s[0], lx_ss[3]};
        lx_sclk_s <= {lx_sclk_s[0], lx_sclk};
        lx_sel_s1 <= lx_ss[2:0];
        lx_sel_s2 <= lx_sel_s1;
        lx_ss3_p  <= lx_ss3_s[1];
        lx_sclk_p <= lx_sclk_s[1];
    end
    wire lx_idle  = lx_ss3_s[1] && !lx_sclk_s[1];
    wire lx_touch = (!lx_ss3_s[1] && lx_ss3_p) || (lx_sclk_s[1] && !lx_sclk_p);
    // ownership changes only at a slot boundary with both sides idle
    wire sw_now   = bnd && (owner_want != owner_q) && lx_idle;

    // ------------------------------------------------------------------ fault reporting
    // up to four sources per clock, in priority order: engine, command, bus, readback
    logic          ee_v;                       // engine
    logic [2:0]    ee_k;
    logic [3:0]    ee_c;
    logic [TW-1:0] ee_t;
    logic          fe_v [1:3];                 // command, bus, readback
    logic [2:0]    fe_k [1:3];
    logic [3:0]    fe_c [1:3];
    logic [TW-1:0] fe_t [1:3];
    logic          sv_v [4];
    logic [2:0]    sv_k [4];
    logic [3:0]    sv_c [4];
    logic [TW-1:0] sv_t [4];
    always_comb begin
        sv_v[0] = ee_v; sv_k[0] = ee_k; sv_c[0] = ee_c; sv_t[0] = ee_t;
        for (int i = 1; i < 4; i++) begin sv_v[i] = fe_v[i]; sv_k[i] = fe_k[i]; sv_c[i] = fe_c[i]; sv_t[i] = fe_t[i]; end
    end
    logic          w_slew_ev;

    // ------------------------------------------------------------------ engine (one DAC update per CPD clocks)
    logic           e_act;
    logic [2:0]     e_s;
    logic [7:0]     e_b, e_k;
    logic [TW-1:0]  e_S;
    wire  [DW-1:0]  ed = DW'(e_b * DPB + e_k);

    // working copy
    logic           w_valid, w_run, w_done, w_due;
    logic [VW-1:0]  w_value, w_rate, w_slew;
    logic signed [32:0] w_target;
    logic [1:0]     w_mode;
    logic [19:0]    w_last, w_min, w_max;
    logic [7:0]     w_ptr, w_first, w_cnt;
    logic [TW-1:0]  w_base, w_te, w_nbase;
    logic [31:0]    w_len;
    logic [15:0]    w_c0, w_c1, w_n0, w_n1;
    logic signed [31:0] w_a0 [2], w_a1 [2], w_sb [2], w_st0 [2], w_st1 [2];
    logic           w_nexists;
    logic [31:0]    e_w0, e_w1, e_w2, e_w3;      // entry being applied
    logic [31:0]    n_w0;                        // next entry (dt only)
    logic [19:0]    w_tc;
    logic [VW-1:0]  w_pv;
    logic           w_clip_ev;

    // schedule memory read port
    logic [SAW-1:0] ram_ra;
    logic [31:0]    ram_q0, ram_q1, ram_q2, ram_q3;
    always_ff @(posedge clk) begin
        ram_q0 <= sm0[ram_ra]; ram_q1 <= sm1[ram_ra]; ram_q2 <= sm2[ram_ra]; ram_q3 <= sm3[ram_ra];
    end

    // E0 combinational: state after the pending requests
    logic            c_init;
    logic [7:0]      c_ptr;
    always_comb begin
        c_init = init_req[ed];
        c_ptr  = c_init ? 8'd0 : d_ptr[ed];
        ram_ra = SAW'(l_first[ed] + c_ptr);
        if (e_act && e_s == 3'd1)
            ram_ra = (w_ptr + 8'd1 < w_cnt) ? SAW'(w_first + w_ptr + 8'd1) : SAW'(w_first);
    end

    // entry fields
    wire [31:0]  ent_dt    = e_w0;
    wire [19:0]  ent_imm   = e_w1[19:0];
    wire         ent_src   = e_w1[20];
    wire         ent_slot  = e_w1[21];
    wire         ent_ramp  = e_w1[24];
    wire [VW-1:0] ent_rate = {e_w3[11:0], e_w2};

    function automatic logic [19:0] clamp20(input logic signed [32:0] v, input logic [19:0] lo, hi);
        if (v < $signed({13'd0, lo})) return lo;
        if (v > $signed({13'd0, hi})) return hi;
        return v[19:0];
    endfunction

    // engine sequential
    logic [N_BUS-1:0] frame_req;
    logic [31:0]      frame_word [N_BUS];
    logic [N_BUS-1:0] frame_set;
    logic [31:0]      frame_set_word;

    always_ff @(posedge clk) begin
        frame_set <= '0;
        ee_v <= 1'b0;
        if (rst_i) begin
            e_act <= 1'b0;
            d_done <= '1;
            for (int d = 0; d < N_DAC; d++) begin d_mode[d] <= M_HOLD; d_last[d] <= '0; end
        end else begin
            if (!e_act) begin
                if (eng_trig) begin
                    e_act <= 1'b1; e_s <= 3'd0; e_b <= 8'd0; e_k <= k_next;
                end
            end else begin
                case (e_s)
                3'd0: begin
                    if (e_b == 0) e_S <= t_now + TW'(LEAD);
                    // snapshot (requests visible here were written in earlier clocks)
                    w_run   <= running;
                    w_len   <= len_r; w_n0 <= (n0_r == 0) ? 16'd1 : n0_r; w_n1 <= (n1_r == 0) ? 16'd1 : n1_r;
                    w_first <= l_first[ed]; w_cnt <= l_count[ed];
                    w_min <= v_min[ed]; w_max <= v_max[ed]; w_slew <= v_slew[ed];
                    for (int s = 0; s < 2; s++) begin
                        w_sb[s] <= s_base[ed][s]; w_st0[s] <= s_step0[ed][s]; w_st1[s] <= s_step1[ed][s];
                        w_a0[s] <= c_init ? 32'sd0 : d_a0[ed][s];
                        w_a1[s] <= c_init ? 32'sd0 : d_a1[ed][s];
                    end
                    w_ptr  <= c_ptr;
                    w_base <= c_init ? T0 : d_base[ed];
                    w_c0   <= c_init ? 16'd0 : d_c0[ed];
                    w_c1   <= c_init ? 16'd0 : d_c1[ed];
                    w_done <= c_init ? (l_count[ed] == 0) : d_done[ed];
                    // value state: hold, then declared/adopted load, then direct set
                    w_valid  <= valid[ed] | load_req[ed];
                    w_value  <= load_req[ed] ? {load_code[ed], 24'd0} : d_value[ed];
                    w_last   <= load_req[ed] ? load_code[ed] : d_last[ed];
                    w_rate   <= d_rate[ed];
                    // a direct set clears an older hold request when it is written
                    if (load_req[ed]) begin
                        w_mode <= M_HOLD; w_target <= $signed({13'd0, load_code[ed]});
                    end else if (hold_req[ed]) begin
                        w_mode <= M_HOLD; w_target <= d_target[ed];
                    end else if (dset_req[ed]) begin
                        w_mode <= M_SET; w_target <= $signed({13'd0, dset_code[ed]});
                    end else begin
                        w_mode <= d_mode[ed]; w_target <= d_target[ed];
                    end
                    e_s <= 3'd1;
                end
                3'd1: begin
                    // entry at w_ptr is on the RAM output; read the next one
                    e_w0 <= ram_q0; e_w1 <= ram_q1; e_w2 <= ram_q2; e_w3 <= ram_q3;
                    w_te <= w_base + TW'(ram_q0);
                    if (w_ptr + 8'd1 < w_cnt) begin
                        w_nbase <= w_base; w_nexists <= 1'b1;
                    end else begin
                        w_nbase <= w_base + TW'(w_len);
                        w_nexists <= !((w_c0 + 16'd1 >= w_n0) && (w_c1 + 16'd1 >= w_n1));
                    end
                    e_s <= 3'd2;
                end
                3'd2: begin
                    n_w0 <= ram_q0;
                    w_due <= 1'b0;
                    if (w_valid && w_run && !w_done && (w_ptr < w_cnt) && (w_te <= e_S)) begin
                        w_due <= 1'b1;
                        // apply
                        if (ent_src) w_target <= 33'(w_sb[ent_slot]) + 33'(w_a0[ent_slot]) + 33'(w_a1[ent_slot]);
                        else         w_target <= $signed({13'd0, ent_imm});
                        if (ent_ramp && ent_rate != 0) begin
                            w_mode <= M_RAMP; w_rate <= ent_rate;
                        end else
                            w_mode <= M_SET;
                        // advance
                        if (w_ptr + 8'd1 < w_cnt)
                            w_ptr <= w_ptr + 8'd1;
                        else begin
                            w_ptr  <= 8'd0;
                            w_base <= w_nbase;
                            if (w_c0 + 16'd1 < w_n0) begin
                                w_c0 <= w_c0 + 16'd1;
                                for (int s = 0; s < 2; s++) w_a0[s] <= w_a0[s] + w_st0[s];
                            end else begin
                                w_c0 <= 16'd0;
                                for (int s = 0; s < 2; s++) w_a0[s] <= 32'sd0;
                                if (w_c1 + 16'd1 < w_n1) begin
                                    w_c1 <= w_c1 + 16'd1;
                                    for (int s = 0; s < 2; s++) w_a1[s] <= w_a1[s] + w_st1[s];
                                end else
                                    w_done <= 1'b1;
                            end
                        end
                        // applied after its own slot: late
                        if (w_te + TW'(CYCLE) <= e_S) begin
                            ee_v <= 1'b1; ee_k <= K_LATE; ee_c <= 4'(ed); ee_t <= e_S;
                        end
                    end
                    e_s <= 3'd3;
                end
                3'd3: begin
                    // the next entry is due in this same slot: late, flagged at this deadline
                    if (w_due && w_nexists && (w_nbase + TW'(n_w0) <= e_S)) begin
                        ee_v <= 1'b1; ee_k <= K_LATE; ee_c <= 4'(ed); ee_t <= e_S;
                    end
                    w_tc <= clamp20(w_target, w_min, w_max);
                    w_clip_ev <= (w_mode != M_HOLD) && (w_target < $signed({13'd0, w_min})
                                                        || w_target > $signed({13'd0, w_max}));
                    e_s <= 3'd4;
                end
                3'd4: begin
                    // clip (reported now if no late was reported in E3), then movement and slew
                    logic [VW-1:0] tv, pv;
                    logic [VW:0]   up;
                    tv = {w_tc, 24'd0};
                    pv = w_value;
                    case (w_mode)
                    M_SET:  pv = tv;
                    M_RAMP: begin
                        if (w_value < tv) begin
                            up = {1'b0, w_value} + {1'b0, w_rate};
                            pv = (up >= {1'b0, tv}) ? tv : up[VW-1:0];
                        end else if (w_value > tv) begin
                            pv = (w_rate >= w_value - tv) ? tv : w_value - w_rate;
                        end else pv = tv;
                    end
                    default: pv = w_value;
                    endcase
                    if (pv > w_value && pv - w_value > w_slew) begin
                        pv = w_value + w_slew; w_slew_ev <= 1'b1;
                    end else if (pv < w_value && w_value - pv > w_slew) begin
                        pv = w_value - w_slew; w_slew_ev <= 1'b1;
                    end else w_slew_ev <= 1'b0;
                    w_pv <= pv;
                    if (w_clip_ev) begin
                        ee_v <= 1'b1; ee_k <= K_CLIP; ee_c <= 4'(ed); ee_t <= e_S;
                    end
                    e_s <= 3'd5;
                end
                3'd5: begin
                    if (w_slew_ev) begin
                        ee_v <= 1'b1; ee_k <= K_SLEW; ee_c <= 4'(ed); ee_t <= e_S;
                    end
                    // write back
                    if (w_valid) begin
                        d_value[ed]  <= w_pv;
                        d_target[ed] <= w_target;
                        d_rate[ed]   <= w_rate;
                        d_mode[ed]   <= (w_mode != M_HOLD && w_pv == {w_tc, 24'd0}) ? M_HOLD : w_mode;
                        d_last[ed]   <= w_pv[VW-1:FB];
                        if (w_pv[VW-1:FB] != w_last && owner_q) begin
                            frame_set[e_b] <= 1'b1;
                        end
                        frame_set_word <= {8'h01, w_pv[VW-1:FB], 4'h0};
                    end else
                        d_mode[ed] <= M_HOLD;
                    d_ptr[ed] <= w_ptr; d_base[ed] <= w_base; d_c0[ed] <= w_c0; d_c1[ed] <= w_c1;
                    d_done[ed] <= w_done;
                    for (int s = 0; s < 2; s++) begin d_a0[ed][s] <= w_a0[s]; d_a1[ed][s] <= w_a1[s]; end
                    if (e_b + 1 < N_BUS) begin
                        e_b <= e_b + 8'd1; e_s <= 3'd0;
                    end else
                        e_act <= 1'b0;
                end
                default: e_act <= 1'b0;
                endcase
            end
        end
    end
    // Engine faults: late at E2 (applied after its slot) or E3 (next entry due in the same
    // slot), clip at E4, slew at E5; one per clock, so their order is the clock order.

    // frame requests: set one clock after E5; cleared at every DAC slot start
    always_ff @(posedge clk) begin
        if (rst_i) frame_req <= '0;
        else begin
            for (int b = 0; b < N_BUS; b++) begin
                if (bnd && slot_k < DPB) frame_req[b] <= 1'b0;
                if (frame_set[b]) begin frame_req[b] <= 1'b1; frame_word[b] <= frame_set_word; end
            end
        end
    end

    // ------------------------------------------------------------------ SPI engine, one per bus
    logic [N_BUS-1:0] f_act = '0;                 // power-up value (FPGA register init)
    logic [N_BUS-1:0] f_two, f_fr;
    logic [7:0]       f_n   [N_BUS];
    logic [7:0]       f_sub [N_BUS];
    logic [7:0]       f_tc  [N_BUS];
    logic [31:0]      f_word[N_BUS];
    logic [SEL_W-1:0] f_sel [N_BUS];
    logic [N_BUS-1:0] p_sclk, p_sdin, p_syncn;
    logic [SEL_W-1:0] p_sel [N_BUS];
    logic [N_BUS-1:0] sdo_q;

    always_comb rst_i = (rst || rst_pend) && (f_act == 0);
    always_ff @(posedge clk) rst_pend <= rst_i ? 1'b0 : (rst_pend | rst);

    // readback control
    logic             rb_act, rb_adopt_j, rb_done;
    logic [DW-1:0]    rb_j;
    logic [31:0]      rb_cap;
    logic [DW-1:0]    rb_pick;
    always_comb begin
        rb_pick = '0;
        for (int i = N_DAC - 1; i >= 0; i--) if (rb_req[i]) rb_pick = DW'(i);
    end
    wire rb_start = is_rb && bnd && owner_q && !sw_now && (rb_req != 0) && !rb_act && !rst && !rst_pend;

    always_ff @(posedge clk) begin
        sdo_q <= bus_sdo;
        rb_done <= 1'b0;
        if (rst_i) begin
            f_act <= '0; p_sclk <= '0; p_sdin <= '0; p_syncn <= '1; rb_act <= 1'b0;
            for (int b = 0; b < N_BUS; b++) begin p_sel[b] <= '1; f_sel[b] <= '1; end   // idle select as the stock SSR = 0xff
        end else begin
            for (int b = 0; b < N_BUS; b++) begin
                // start of a frame
                if (bnd && slot_k < DPB && frame_req[b] && owner_q && !sw_now && !rst && !rst_pend) begin
                    f_act[b] <= 1'b1; f_two[b] <= 1'b0; f_fr[b] <= 1'b0;
                    f_n[b] <= 8'd0; f_sub[b] <= 8'd0; f_tc[b] <= 8'(CLK_DIV);
                    f_word[b] <= frame_word[b]; f_sel[b] <= SEL_W'(slot_k);
                end else if (rb_start && (rb_pick / DPB) == b) begin
                    f_act[b] <= 1'b1; f_two[b] <= 1'b1; f_fr[b] <= 1'b0;
                    f_n[b] <= 8'd0; f_sub[b] <= 8'd0; f_tc[b] <= 8'(TRB);
                    f_word[b] <= 32'h8100_0000;                 // read DAC-DATA
                    f_sel[b] <= SEL_W'(rb_pick % DPB);
                end else if (f_act[b]) begin
                    if (f_sub[b] == f_tc[b] - 1) begin
                        f_sub[b] <= 8'd0;
                        if (f_n[b] == 8'd35) begin
                            f_n[b] <= 8'd0;
                            if (f_two[b] && !f_fr[b]) begin
                                f_fr[b] <= 1'b1; f_word[b] <= 32'h0000_0000;   // NOP clocks the data out
                            end else
                                f_act[b] <= 1'b0;
                        end else
                            f_n[b] <= f_n[b] + 8'd1;
                    end else
                        f_sub[b] <= f_sub[b] + 8'd1;
                end
                // pins (registered)
                p_syncn[b] <= !(f_act[b] && f_n[b] >= 2 && f_n[b] < 35);
                p_sclk[b]  <= f_act[b] && f_n[b] >= 3 && f_n[b] < 35 && (f_sub[b] < f_tc[b] / 2);
                p_sdin[b]  <= (f_act[b] && f_n[b] >= 3 && f_n[b] < 35) ? f_word[b][34 - f_n[b]] : 1'b0;
                p_sel[b]   <= f_sel[b];
            end
            // readback
            if (rb_start) begin
                rb_act <= 1'b1; rb_j <= rb_pick; rb_adopt_j <= rb_adopt[rb_pick];
            end else if (rb_act) begin
                for (int b = 0; b < N_BUS; b++) if (b == rb_j / DPB) begin
                    if (f_fr[b] && f_n[b] >= 3 && f_n[b] < 35 && f_sub[b] == 8'(rb_phase))
                        rb_cap <= {rb_cap[30:0], sdo_q[b]};
                    if (f_fr[b] && f_n[b] == 34 && f_sub[b] == 8'(rb_phase)) begin
                        rb_act <= 1'b0; rb_done <= 1'b1;
                    end
                end
            end
        end
    end

    // pin multiplexer (bus 0 is shared with the stock AXI SPI)
    always_comb begin
        for (int b = 0; b < N_BUS; b++) begin
            bus_sclk[b]  = p_sclk[b];
            bus_sdin[b]  = p_sdin[b];
            bus_syncn[b] = p_syncn[b];
            bus_sel[b*SEL_W +: SEL_W] = p_sel[b];
        end
        if (!owner_q) begin
            bus_sclk[0]  = lx_sclk;
            bus_sdin[0]  = lx_mosi;
            bus_syncn[0] = lx_ss[3];
            bus_sel[0 +: SEL_W] = SEL_W'(lx_ss[2:0]);
        end
        lx_miso = owner_q ? 1'b0 : bus_sdo[0];
    end
    assign owner_player = owner_q;
    assign running_o    = running;

    // ------------------------------------------------------------------ commands, ownership, requests, flags
    wire u_cmd     = u_we && u_addr == 12'h001;
    wire start_cmd = cmd_valid && cmd_op == 2'd1;
    wire start_reg = u_cmd && u_wdata[0];
    wire trig_rise = trig && !trig_q && trig_en;
    wire do_start  = start_cmd || start_reg || trig_rise;
    wire [TW-1:0] t0_new = start_cmd ? cmd_time : start_reg ? t0_reg : t_now + TW'(trig_delay);
    logic [N_DAC-1:0] count_nz;
    always_comb for (int d = 0; d < N_DAC; d++) count_nz[d] = (l_count[d] != 0);
    wire start_ok  = !running && owner_q && owner_want && ((count_nz & ~valid) == 0);
    wire own_lx    = u_we && u_addr == 12'h000 && !u_wdata[0];
    wire do_stop   = (cmd_valid && cmd_op == 2'd2) || (u_cmd && u_wdata[1]) || stop_in || own_lx;
    wire do_clear  = u_cmd && u_wdata[2];
    wire alldone   = &((d_done & ~init_req) | ~count_nz);
    wire dset_w    = u_we && u_addr == 12'h00B;
    wire [DW-1:0] dset_d = DW'(u_wdata[27:24]);
    wire dset_ok   = !running && owner_q && valid[dset_d];
    wire load_w    = s_we && s_addr[7:4] == 4'h4;
    wire [DW-1:0] load_d = DW'(s_addr[3:0]);
    wire load_ok   = !running && owner_q;

    always_ff @(posedge clk) begin
        trig_q  <= trig;
        fe_v[1] <= 1'b0; fe_v[2] <= 1'b0; fe_v[3] <= 1'b0;
        if (rst_i) begin
            owner_q <= 1'b0; owner_want <= 1'b0; running <= 1'b0;
            valid <= '0; init_req <= '0; hold_req <= '0; load_req <= '0; dset_req <= '0;
            rb_req <= '0; rb_adopt <= '0; trig_en <= 1'b0; rb_phase <= 5'd20;
            len_r <= 32'd0; n0_r <= 16'd1; n1_r <= 16'd1; trig_delay <= '0; t0_reg <= '0;
            for (int d = 0; d < N_DAC; d++) begin
                l_first[d] <= '0; l_count[d] <= '0;
                v_min[d] <= 20'd0; v_max[d] <= 20'hFFFFF; v_slew[d] <= '1;
                rb_code[d] <= '0;
            end
        end else begin
            // requests are consumed by the engine's E0 (a request written in the same clock
            // is assigned later in this block and so survives for the next update)
            if (e_act && e_s == 3'd0) begin
                init_req[ed] <= 1'b0; hold_req[ed] <= 1'b0; load_req[ed] <= 1'b0; dset_req[ed] <= 1'b0;
            end
            // a DAC becomes valid when its update has consumed a load
            if (e_act && e_s == 3'd5 && w_valid) valid[ed] <= 1'b1;

            // ---- user register writes
            if (u_we) begin
                case (u_addr)
                12'h000: owner_want <= u_wdata[0];
                12'h002: t0_reg[31:0] <= u_wdata;
                12'h003: t0_reg[TW-1:32] <= u_wdata[TW-33:0];
                12'h004: trig_delay <= u_wdata;
                12'h005: trig_en <= u_wdata[0];
                12'h006: len_r <= u_wdata;
                12'h007: n0_r <= u_wdata[15:0];
                12'h008: n1_r <= u_wdata[15:0];
                12'h009: begin rb_req <= rb_req | u_wdata[N_DAC-1:0]; rb_adopt <= rb_adopt | u_wdata[N_DAC-1:0]; end
                12'h00A: rb_req <= rb_req | u_wdata[N_DAC-1:0];
                12'h00C: rb_phase <= u_wdata[4:0];
                default: ;
                endcase
                if (u_addr[11:4] == 8'h01 && u_addr[3:0] < N_DAC) begin
                    l_first[u_addr[3:0]] <= u_wdata[7:0]; l_count[u_addr[3:0]] <= u_wdata[15:8];
                end
                if (u_addr >= 12'h020 && u_addr < 12'h020 + 8 * N_DAC) begin
                    case (u_addr[1:0])
                    2'd0: s_base [(u_addr - 12'h020) >> 3][u_addr[2]] <= u_wdata;
                    2'd1: s_step0[(u_addr - 12'h020) >> 3][u_addr[2]] <= u_wdata;
                    2'd2: s_step1[(u_addr - 12'h020) >> 3][u_addr[2]] <= u_wdata;
                    default: ;
                    endcase
                end
            end
            if (dset_w) begin
                if (dset_ok) begin dset_req[dset_d] <= 1'b1; dset_code[dset_d] <= u_wdata[19:0]; hold_req[dset_d] <= 1'b0; end
                else begin fe_v[1] <= 1'b1; fe_k[1] <= K_REFUSED; fe_c[1] <= 4'(dset_d); fe_t[1] <= t_now; end
            end

            // ---- supervisor writes
            if (s_we) begin
                case (s_addr[7:4])
                4'h0: v_min[s_addr[3:0]] <= s_wdata[19:0];
                4'h1: v_max[s_addr[3:0]] <= s_wdata[19:0];
                4'h2: v_slew[s_addr[3:0]][31:0] <= s_wdata;
                4'h3: v_slew[s_addr[3:0]][VW-1:32] <= s_wdata[VW-33:0];
                default: ;
                endcase
            end
            if (load_w) begin
                if (load_ok) begin load_req[load_d] <= 1'b1; load_code[load_d] <= s_wdata[19:0]; end
                else begin fe_v[1] <= 1'b1; fe_k[1] <= K_REFUSED; fe_c[1] <= 4'(load_d); fe_t[1] <= t_now; end
            end

            // ---- start, stop, end
            if (running && alldone) running <= 1'b0;
            if (do_start) begin
                if (start_ok) begin
                    running <= 1'b1; T0 <= t0_new; init_req <= '1;
                    if (t0_new <= t_now + TW'(LEAD)) begin
                        fe_v[1] <= 1'b1; fe_k[1] <= K_LATE; fe_c[1] <= CH_CMD; fe_t[1] <= t_now;
                    end
                end else begin
                    fe_v[1] <= 1'b1; fe_k[1] <= K_REFUSED; fe_c[1] <= CH_CMD; fe_t[1] <= t_now;
                end
            end
            if (do_stop) begin
                running <= 1'b0; hold_req <= '1;
            end

            // ---- ownership
            if (sw_now) begin
                owner_q <= owner_want;
                if (!owner_want) begin
                    valid <= '0; load_req <= '0; dset_req <= '0; rb_req <= '0; rb_adopt <= '0;
                end
            end

            // ---- readback
            if (rb_start) begin
                rb_req[rb_pick] <= 1'b0; rb_adopt[rb_pick] <= 1'b0;
            end
            if (rb_done) begin
                rb_code[rb_j] <= rb_cap[23:4];
                if (rb_adopt_j) begin
                    load_req[rb_j] <= 1'b1; load_code[rb_j] <= rb_cap[23:4];
                end else if (valid[rb_j] && rb_cap[23:4] != d_last[rb_j]) begin
                    fe_v[3] <= 1'b1; fe_k[3] <= K_RB; fe_c[3] <= 4'(rb_j); fe_t[3] <= t_now;
                end
            end

            // ---- Linux touched the bus while the player owns it
            if (owner_q && lx_touch) begin
                fe_v[2] <= 1'b1; fe_k[2] <= K_BUS; fe_c[2] <= {1'b0, lx_sel_s2}; fe_t[2] <= t_now;
            end

            if (bnd && slot_k == 0) grid_t <= t_now;
        end
    end

    // schedule memory writes
    always_ff @(posedge clk) begin
        if (u_we && u_addr[11:10] == 2'b01) begin
            case (u_addr[1:0])
            2'd0: sm0[u_addr[SAW+1:2]] <= u_wdata;
            2'd1: sm1[u_addr[SAW+1:2]] <= u_wdata;
            2'd2: sm2[u_addr[SAW+1:2]] <= u_wdata;
            2'd3: sm3[u_addr[SAW+1:2]] <= u_wdata;
            endcase
        end
    end

    // sticky flags and the first fault (one clock after the event)
    always_ff @(posedge clk) begin
        if (rst_i || do_clear) begin
            f_late <= '0; f_clip <= '0; f_slew <= '0; f_rb <= '0;
            f_late_cmd <= 1'b0; f_bus <= 1'b0; f_refused <= 1'b0; ff_valid <= 1'b0;
            ff_kind <= '0; ff_chan <= '0; ff_time <= '0;
        end else begin
            logic taken;
            taken = ff_valid;
            for (int i = 0; i < 4; i++) if (sv_v[i]) begin
                case (sv_k[i])
                K_LATE:    if (sv_c[i] == CH_CMD) f_late_cmd <= 1'b1; else f_late[sv_c[i]] <= 1'b1;
                K_CLIP:    f_clip[sv_c[i]] <= 1'b1;
                K_SLEW:    f_slew[sv_c[i]] <= 1'b1;
                K_RB:      f_rb[sv_c[i]] <= 1'b1;
                K_BUS:     f_bus <= 1'b1;
                K_REFUSED: f_refused <= 1'b1;
                default: ;
                endcase
                if (!taken) begin
                    taken = 1'b1;
                    ff_valid <= 1'b1; ff_kind <= sv_k[i]; ff_chan <= sv_c[i]; ff_time <= sv_t[i];
                end
            end
        end
    end

    // ------------------------------------------------------------------ register read
    always_comb begin
        u_rdata = 32'd0;
        case (u_raddr)
        12'h000: u_rdata = {30'd0, owner_want, owner_q};
        12'h080: u_rdata = {8'd0, 8'(load_req), 8'(valid), 4'd0, (rb_req != 0) || rb_act, owner_want, owner_q, running};
        12'h081: u_rdata = {16'd0, f_late_cmd, 7'd0, 8'(f_late)};
        12'h082: u_rdata = 32'(f_clip);
        12'h083: u_rdata = 32'(f_slew);
        12'h084: u_rdata = 32'(f_rb);
        12'h085: u_rdata = {30'd0, f_refused, f_bus};
        12'h086: u_rdata = {ff_valid, 23'd0, ff_chan, 1'b0, ff_kind};
        12'h087: u_rdata = ff_time[31:0];
        12'h088: u_rdata = 32'(ff_time[TW-1:32]);
        12'h089: u_rdata = grid_t[31:0];
        12'h08A: u_rdata = 32'(grid_t[TW-1:32]);
        12'h08B: u_rdata = CYCLE;
        12'h08C: u_rdata = SLOT_CLK;
        default: begin
            if (u_raddr[11:4] == 8'h09 && u_raddr[3:0] < N_DAC) u_rdata = 32'(d_last[u_raddr[3:0]]);
            if (u_raddr[11:4] == 8'h0A && u_raddr[3:0] < N_DAC) u_rdata = 32'(rb_code[u_raddr[3:0]]);
            if (u_raddr[11:4] == 8'h0B && u_raddr[3:0] < N_DAC) u_rdata = 32'(v_min[u_raddr[3:0]]);
            if (u_raddr[11:4] == 8'h0C && u_raddr[3:0] < N_DAC) u_rdata = 32'(v_max[u_raddr[3:0]]);
            if (u_raddr[11:4] == 8'h0D && u_raddr[3:0] < N_DAC) u_rdata = v_slew[u_raddr[3:0]][31:0];
            if (u_raddr[11:4] == 8'h0E && u_raddr[3:0] < N_DAC) u_rdata = {30'd0, d_mode[u_raddr[3:0]]};
        end
        endcase
    end

endmodule

`default_nettype wire
