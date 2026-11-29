// QICK II generator, candidate B datapath: one full-speed channel, feasibility sketch only.
//
// Not a design: no host interface, no flags, no slots, no interpolation, no flat-top hold.
// It exists to measure resources and timing at 599.04 MHz and to check the arithmetic
// against numerics.py (cand_rtl_*), bit for bit.
//
// Per cycle the player may issue one command (cmd_valid, cmd_idx). The pulse-table entry
// becomes the active pulse for len cycles, replacing whatever was playing: a pulse can
// start on every clock. Lane j of the word decided at cycle n has absolute sample time
// 16*n + j; its phase is pinc*(16*n + j) + phase (mod 2^32), computed afresh each cycle,
// so there is no phase accumulator and no history.
//
// Datapath: cand_gen_core.sv (product path only here). Envelope in UltraRAM.
// Latency: a command presented in cycle 0 gives its first output word in cycle 28 (46.7 ns).
`timescale 1ns/1ps
module cand_gen #(
   parameter L   = 16,   // lanes (samples per clock)
   parameter NE  = 12,   // envelope words: 2^NE, each L complex samples
   parameter NT  = 9     // pulse-table entries: 2^NT
)(
   input  wire               clk,
   input  wire               rst,
   // player command: start pulse cmd_idx now
   input  wire               cmd_valid,
   input  wire [NT-1:0]      cmd_idx,
   // table load port (host, same clock here)
   input  wire               tab_we,
   input  wire [NT-1:0]      tab_addr,
   input  wire [127:0]       tab_din,     // {dc16, len16, addr16, gain16, phase32, pinc32}
   input  wire               env_we,
   input  wire [NE-1:0]      env_waddr,
   input  wire [L*32-1:0]    env_din,     // lane j: {Q16, I16} at [32j +: 32]
   // output
   output wire [L*16-1:0]    dout
);

// ------------------------------------------------------------------ command input
reg            cv_r;  reg [NT-1:0] ci_r;
always @(posedge clk) begin cv_r <= cmd_valid & ~rst; ci_r <= cmd_idx; end

// pulse table (BRAM, 2-cycle read)
(* ram_style = "block" *) reg [127:0] tab [0:(1<<NT)-1];
reg [127:0] tab_q1, tab_q2;
reg cv_1, cv_2;
always @(posedge clk) begin
   if (tab_we) tab[tab_addr] <= tab_din;
   tab_q1 <= tab[ci_r];   tab_q2 <= tab_q1;
   cv_1 <= cv_r;          cv_2 <= cv_1;
end

// ------------------------------------------------------------------ pulse state (1 cycle)
reg [31:0] tcnt;                    // absolute sample time of lane 0 at this stage
reg        act;
reg [15:0] left;
reg [NE-1:0] eaddr;
reg [31:0] pinc_a, phase_a;
reg [15:0] gain_a, dc_a;
always @(posedge clk) begin
   if (rst) begin
      tcnt <= 0; act <= 0; left <= 0;
   end else begin
      tcnt <= tcnt + L;
      if (cv_2) begin
         act <= (tab_q2[111:96] != 0);
         left <= tab_q2[111:96] - 1;
         eaddr <= tab_q2[80 +: NE];
         pinc_a <= tab_q2[31:0];  phase_a <= tab_q2[63:32];
         gain_a <= tab_q2[79:64]; dc_a <= tab_q2[127:112];
      end else if (act) begin
         act <= (left != 0);
         left <= left - 1;
         eaddr <= eaddr + 1;
      end
   end
end

// ------------------------------------------------------------------ envelope (URAM, 3 cycles)
wire [NE-1:0] env_raddr;
(* ram_style = "ultra" *) reg [L*32-1:0] env [0:(1<<NE)-1];
reg [L*32-1:0] env_q1, env_q2, env_q3;
always @(posedge clk) begin
   if (env_we) env[env_waddr] <= env_din;
   env_q1 <= env[env_raddr];  env_q2 <= env_q1;  env_q3 <= env_q2;
end

cand_gen_core #(.L(L), .NE(NE), .ENV_LAT(3), .COMPAT_HALF(0)) core (
   .clk(clk), .act(act), .tcnt(tcnt), .eaddr(eaddr), .pinc(pinc_a), .phase(phase_a),
   .gain(gain_a), .dc(dc_a), .outsel(2'd0), .stdy_last(1'b0),
   .env_raddr(env_raddr), .env_rdata(env_q3), .dout(dout), .dvalid());

endmodule
